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

.EXAMPLE
    .\publish.ps1
    .\publish.ps1 -Test         # upload to TestPyPI instead
    .\publish.ps1 -Build        # rebuild artifacts first
    .\publish.ps1 -Build -NoUpload   # build and twine check only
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

$secure = Read-Host -Prompt 'PyPI API token' -AsSecureString
if ($secure.Length -eq 0) {
    throw 'No token supplied.'
}

$bstr = [IntPtr]::Zero
try {
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $env:TWINE_USERNAME = '__token__'
    $env:TWINE_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    $env:TWINE_NON_INTERACTIVE = '1'

    $repoArgs = if ($Test) { @('--repository-url', 'https://test.pypi.org/legacy/') } else { @() }

    Write-Host "`nValidating with twine check..." -ForegroundColor Cyan
    & $python -m twine check @files
    if ($LASTEXITCODE -ne 0) { throw 'twine check failed.' }

    $target = if ($Test) { 'TestPyPI' } else { 'PyPI' }
    Write-Host "`nUploading to $target..." -ForegroundColor Cyan
    & $python -m twine upload @repoArgs @files
    if ($LASTEXITCODE -ne 0) { throw 'twine upload failed.' }

    Write-Host "`nDone." -ForegroundColor Green
} finally {
    if ($bstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    Remove-Item Env:TWINE_USERNAME -ErrorAction SilentlyContinue
    Remove-Item Env:TWINE_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:TWINE_NON_INTERACTIVE -ErrorAction SilentlyContinue
}
