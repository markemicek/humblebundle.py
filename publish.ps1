<#
.SYNOPSIS
    Build and upload humblebundle.py to PyPI.

.DESCRIPTION
    Verifies the artifacts in .\dist with `twine check`, then uploads them.

    The interpreter is auto-detected: every candidate (`-Python`, $env:HB_PYTHON,
    `python` on PATH, the `py` launcher's registered installs, per-user installs and
    the Microsoft Store alias) is probed for setuptools, wheel and twine, and the
    first one that has all three is used. `python` on PATH is often a bare install
    or a venv without setuptools, which used to fail the build.

    The API token is read with Read-Host -AsSecureString, so it is never echoed
    to the console, written to shell history, or captured in a transcript. It is
    held only in this process's environment and cleared before the script exits.

    Pasting works (Ctrl+V or right-click) - nothing is echoed, which is expected.
    Pasted tokens are cleaned of stray whitespace, newlines and zero-width
    characters, checked for the `pypi-` prefix and a plausible length, and
    cross-checked against the target (a TestPyPI token cannot upload to PyPI).
    If the upload is rejected the script explains the common causes and offers
    to retry with another token instead of failing the whole release.

    Set $env:HB_PYPI_TOKEN to skip the prompt entirely (for example in CI).

.EXAMPLE
    .\publish.ps1
    .\publish.ps1 -Test         # upload to TestPyPI instead
    .\publish.ps1 -Build        # rebuild artifacts first
    .\publish.ps1 -Build -NoUpload   # build and twine check only
    $env:HB_PYPI_TOKEN = 'pypi-...'; .\publish.ps1 -Build   # no prompt
#>
[CmdletBinding()]
param(
    [switch]$Test,
    [switch]$Build,
    [switch]$NoUpload,
    [string]$Python
)

$ErrorActionPreference = 'Stop'

# --- interpreter resolution --------------------------------------------------
# The build + upload need setuptools, wheel and twine in the SAME interpreter.
# `python` on PATH is frequently a bare 3.13 install with no setuptools, so probe
# candidates and take the first one that actually works.

function Test-PythonToolchain {
    param([string]$Exe)
    if (-not $Exe -or -not (Test-Path -LiteralPath $Exe)) { return $false }
    # Single quotes only: Windows PowerShell 5.1 strips embedded double quotes
    # from arguments handed to native executables, which silently corrupted the
    # probe into `for n in (setuptools, wheel, twine)` and made every candidate
    # look broken.
    $code = "import importlib.metadata as m; [m.version(n) for n in ('setuptools','wheel','twine')]"
    try {
        & $Exe -c $code *> $null
        return ($LASTEXITCODE -eq 0)
    }
    catch {
        return $false
    }
}

function Get-PythonCandidates {
    param([string[]]$Explicit)

    $list = New-Object 'System.Collections.Generic.List[string]'
    $add = {
        param([string]$Path)
        if ($Path -and (Test-Path -LiteralPath $Path) -and -not $list.Contains($Path)) {
            $list.Add($Path)
        }
    }

    foreach ($path in $Explicit) { & $add $path }

    foreach ($name in 'python', 'python3') {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command -and $command.Source) { & $add $command.Source }
    }

    # `py -0p` prints every interpreter the launcher knows about.
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($line in @(& $launcher.Source -0p 2>$null)) {
            $match = [regex]::Match([string]$line, '([A-Za-z]:\\.*?python\.exe)\s*$')
            if ($match.Success) { & $add $match.Groups[1].Value }
        }
    }

    # Per-user installs (Python313) and the Microsoft Store alias.
    foreach ($root in "$env:LOCALAPPDATA\Programs\Python", "$env:LOCALAPPDATA\Microsoft\WindowsApps") {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        Get-ChildItem -LiteralPath $root -Filter 'python*.exe' -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -ne 'pythonw.exe' } |
            ForEach-Object { & $add $_.FullName }
    }

    return $list
}

# An explicit interpreter is used as-is: if it lacks the toolchain, say so loudly
# instead of silently switching to a different Python.
$explicit = @($Python, $env:HB_PYTHON) | Where-Object { $_ }
$python = $null
$rejected = @()

foreach ($candidate in (Get-PythonCandidates -Explicit $explicit)) {
    if (Test-PythonToolchain $candidate) {
        $python = $candidate
        break
    }
    $rejected += $candidate
}

if ($explicit) {
    if ($rejected.Count -gt 0) {
        $bad = $rejected[0]
        throw @"
Python at '$bad' is missing setuptools, wheel and/or twine.
Fix it with:
    & '$bad' -m pip install setuptools wheel twine
Or point the release at another interpreter with -Python <path> / HB_PYTHON.
"@
    }
}

if (-not $python) {
    $tried = if ($rejected.Count) { $rejected -join "`n    " } else { '(no candidates found)' }
    throw @"
No Python interpreter with setuptools, wheel and twine was found.
Tried:
    $tried
Install them into one of them:
    python -m pip install setuptools wheel twine
Or point the release at a specific interpreter with -Python <path> / HB_PYTHON.
"@
}

$pathPython = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $pathPython -or $pathPython -ne $python) {
    Write-Host "Using Python: $python" -ForegroundColor DarkGray
    if ($pathPython) {
        Write-Host "  (`python` on PATH is $pathPython and lacks the build toolchain)" -ForegroundColor DarkGray
    }
    foreach ($skipped in $rejected) {
        Write-Host "  skipped:    $skipped" -ForegroundColor DarkGray
    }
}

$dist = Join-Path $PSScriptRoot 'dist'

# --- build -------------------------------------------------------------------
$artifacts = @()
if (Test-Path $dist) {
    $artifacts = @(Get-ChildItem $dist -File | Where-Object { $_.Extension -in '.whl', '.gz' })
}

if ($Build -or $artifacts.Count -eq 0) {
    Write-Host 'Building sdist + wheel...' -ForegroundColor Cyan
    Push-Location $PSScriptRoot
    try {
        # build_release.py builds with setuptools 65 (Metadata-Version 2.1) and
        # renames the artifacts to the PEP 625 normalized project name.
        & $python build_release.py
        if ($LASTEXITCODE -ne 0) { throw 'build_release.py failed.' }
    } finally {
        Pop-Location
    }
    $artifacts = @(Get-ChildItem $dist -File | Where-Object { $_.Extension -in '.whl', '.gz' })
}

if ($artifacts.Count -eq 0) {
    throw 'No artifacts in .\dist — nothing to upload.'
}

Write-Host "Artifacts:" -ForegroundColor Cyan
$artifacts | ForEach-Object { Write-Host ("  {0}  ({1:N0} bytes)" -f $_.Name, $_.Length) }

# twine is a native command: hand it full paths. Passing FileInfo objects makes
# PowerShell stringify them to bare file names, which twine cannot locate.
$files = @($artifacts | ForEach-Object { $_.FullName })

# --- token -------------------------------------------------------------------
if ($NoUpload) {
    Write-Host "`nValidating with twine check..." -ForegroundColor Cyan
    & $python -m twine check @files
    if ($LASTEXITCODE -ne 0) { throw 'twine check failed.' }
    Write-Host "`nBuilt and validated (no upload: -NoUpload)." -ForegroundColor Green
    return
}

function Read-YesNo {
    param([string]$Prompt, [bool]$DefaultYes = $true)
    $suffix = if ($DefaultYes) { '[Y/n]' } else { '[y/N]' }
    while ($true) {
        $answer = Read-Host "$Prompt $suffix"
        if ($null -eq $answer) { throw "No input available for '$Prompt' (stdin is closed)." }
        $answer = $answer.Trim()
        if ($answer -eq '') { return $DefaultYes }
        switch ($answer.ToLowerInvariant()) {
            'y' { return $true }
            'yes' { return $true }
            'n' { return $false }
            'no' { return $false }
        }
        Write-Host '    Please answer y or n.' -ForegroundColor Yellow
    }
}

function ConvertFrom-SecureStringValue {
    param([System.Security.SecureString]$Secure)
    if (-not $Secure -or $Secure.Length -eq 0) { return '' }
    $ptr = [IntPtr]::Zero
    try {
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    }
    finally {
        if ($ptr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    }
}

# Copy/paste into an -AsSecureString prompt works (Ctrl+V or right-click), but the
# characters are invisible, so a bad paste is silent. Copying from the PyPI token
# page frequently picks up a trailing newline, a leading space or a zero-width
# character, and *any* of those makes the token invalid -> 403 "Invalid or
# non-existent authentication information". Strip them and sanity-check the shape.
function Get-CleanToken {
    param([string]$Raw)
    return [regex]::Replace($Raw, '[\s\u200B-\u200F\u2028\u2029\uFEFF]', '')
}

# PyPI and TestPyPI tokens are distinguishable: the base64 payload starts with
# the server hostname ("pypi.org" => AgEIcHlwaS5vcmc, "test.pypi.org" =>
# AgENdGVzdC5weXBpLm9yZw). A mismatch is a very common cause of 403 errors.
function Get-TokenHostHint {
    param([string]$Token)
    if ($Token -match '^pypi-AgENdGVzdC5weXBpLm9yZw') { return 'test.pypi.org' }
    if ($Token -match '^pypi-AgEIcHlwaS5vcmc') { return 'pypi.org' }
    return $null
}

function Read-PyPiToken {
    param([string]$Target)

    if ($env:HB_PYPI_TOKEN) {
        Write-Host "Using the token from `$env:HB_PYPI_TOKEN." -ForegroundColor DarkGray
        return (Get-CleanToken $env:HB_PYPI_TOKEN)
    }

    while ($true) {
        Write-Host '    Paste with Ctrl+V (or right-click). Nothing is echoed - that is expected.' -ForegroundColor DarkGray
        $secure = Read-Host -Prompt "PyPI API token for $Target" -AsSecureString
        if ($null -eq $secure) {
            throw 'No input available for the token (stdin is closed). Set $env:HB_PYPI_TOKEN instead.'
        }
        $raw = ConvertFrom-SecureStringValue $secure
        if ([string]::IsNullOrWhiteSpace($raw)) {
            Write-Host '    No token entered. Ctrl+C aborts.' -ForegroundColor Yellow
            continue
        }

        $clean = Get-CleanToken $raw
        $stripped = $raw.Length - $clean.Length
        if ($stripped -gt 0) {
            Write-Host "    Removed $stripped whitespace/invisible character(s) picked up by the paste." -ForegroundColor Yellow
        }

        if (-not $clean.StartsWith('pypi-')) {
            Write-Host '    That is not a PyPI API token - they start with "pypi-".' -ForegroundColor Yellow
            Write-Host '    Tokens are shown once at https://pypi.org/manage/account/token/' -ForegroundColor Yellow
            if (-not (Read-YesNo '    Use it anyway?' $false)) { continue }
        }
        elseif ($clean.Length -lt 40) {
            Write-Host "    Token is only $($clean.Length) characters - the paste was most likely truncated." -ForegroundColor Yellow
            if (-not (Read-YesNo '    Use it anyway?' $false)) { continue }
        }

        $hint = Get-TokenHostHint $clean
        if ($hint -and $hint -ne $(if ($Target -eq 'TestPyPI') { 'test.pypi.org' } else { 'pypi.org' })) {
            Write-Host "    This token was issued by $hint but you are uploading to $Target." -ForegroundColor Red
            Write-Host '    TestPyPI and PyPI tokens are not interchangeable.' -ForegroundColor Yellow
            if (-not (Read-YesNo '    Use it anyway?' $false)) { continue }
        }

        # Only the constant `pypi-` prefix is shown. The trailing characters of
        # a token are secret material, and this line ends up in the terminal,
        # the VS Code task output and any running transcript.
        $prefix = if ($clean.Length -gt 5) { $clean.Substring(0, 5) } else { '' }
        Write-Host "    Token read: $prefix...  ($($clean.Length) characters, value hidden)" -ForegroundColor DarkGray
        return $clean
    }
}

$target = if ($Test) { 'TestPyPI' } else { 'PyPI' }
$repoArgs = if ($Test) { @('--repository-url', 'https://test.pypi.org/legacy/') } else { @() }

Write-Host "`nValidating with twine check..." -ForegroundColor Cyan
& $python -m twine check @files
if ($LASTEXITCODE -ne 0) { throw 'twine check failed.' }

try {
    while ($true) {
        $env:TWINE_USERNAME = '__token__'
        $env:TWINE_PASSWORD = Read-PyPiToken -Target $target
        $env:TWINE_NON_INTERACTIVE = '1'

        Write-Host "`nUploading to $target..." -ForegroundColor Cyan
        $output = @(& $python -m twine upload @repoArgs @files 2>&1)
        $code = $LASTEXITCODE
        $output | ForEach-Object { Write-Host $_ }

        if ($code -eq 0) {
            Write-Host "`nDone." -ForegroundColor Green
            break
        }

        $text = ($output | Out-String)
        $isAuth = $text -match '40[13]' -or
            $text -match 'Invalid or non-existent authentication' -or
            $text -match 'Unauthorized'

        if (-not $isAuth) { throw 'twine upload failed.' }

        Write-Host "`n$target rejected the token." -ForegroundColor Red
        Write-Host 'Check:' -ForegroundColor Yellow
        Write-Host '  - The whole token was pasted (no URL, quotes or label text around it).'
        Write-Host "  - The token has access to the project 'humblebundle.py'."
        Write-Host '    Project-scoped tokens only work for the exact project name.'
        Write-Host '  - A freshly created token can take a minute to become active.'
        Write-Host '  - Revoked or expired tokens need to be recreated.'

        if (-not (Read-YesNo 'Try a different token?' $true)) {
            throw "twine upload failed: $target rejected the token."
        }
    }
}
finally {
    Remove-Item Env:TWINE_USERNAME -ErrorAction SilentlyContinue
    Remove-Item Env:TWINE_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:TWINE_NON_INTERACTIVE -ErrorAction SilentlyContinue
    # Also drop the optional CI token so it is not inherited by later child
    # processes in this session. Re-set it if you want to publish again.
    Remove-Item Env:HB_PYPI_TOKEN -ErrorAction SilentlyContinue
    $env:TWINE_PASSWORD = $null
}
