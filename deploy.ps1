<#
.SYNOPSIS
    Commit, push to GitHub, then build and publish to PyPI.

.DESCRIPTION
    One-shot release script, wired to Ctrl+Shift+B through .vscode/tasks.json.

    Steps:
      1. Verifies this directory is the git repository root.
      2. Shows the pending changes, asks for a commit message and commits
         everything (skipped when the working tree is clean).
      3. Pushes the branch to `origin`, setting the upstream if needed.
      4. Offers to build the sdist + wheel and upload them to PyPI. The token is
         read as a SecureString by publish.ps1, so it is never echoed to the
         console, stored in shell history, or captured in a transcript. Leave the
         token prompt blank to skip the upload.

    publish.ps1 auto-detects a Python interpreter that actually has setuptools,
    wheel and twine installed, so a bare `python` on PATH cannot break the build.
    Pass -Python <path> to force a specific interpreter.

    The version comes from humblebundle/__init__.py::__version__; bump it before
    releasing, otherwise PyPI rejects the upload as a duplicate.

.EXAMPLE
    .\deploy.ps1
    .\deploy.ps1 -Message "Fix store search pagination"
    .\deploy.ps1 -Test              # upload to TestPyPI instead
    .\deploy.ps1 -SkipPublish       # commit + push only
    .\deploy.ps1 -SkipPush          # commit + build + publish, no push
#>
[CmdletBinding()]
param(
    # Commit message. Prompts when omitted.
    [string]$Message,

    # Branch to push. Defaults to the checked-out branch.
    [string]$Branch,

    # Upload to TestPyPI instead of PyPI.
    [switch]$Test,

    # Commit only - do not push to GitHub.
    [switch]$SkipPush,

    # Do not build or upload to PyPI.
    [switch]$SkipPublish,

    # Interpreter used to build and upload. Resolution order:
    #   -Python <path>  ->  $env:HB_PYTHON  ->  `python` on PATH.
    [string]$Python
)

$ErrorActionPreference = 'Stop'

function Write-Step {
    param([string]$Text)
    Write-Host "`n=== $Text" -ForegroundColor Cyan
}

function Write-Note {
    param([string]$Text)
    Write-Host "    $Text" -ForegroundColor DarkGray
}

function Assert-LastExit {
    param([string]$What)
    if ($LASTEXITCODE -ne 0) {
        throw "$What failed (exit code $LASTEXITCODE)."
    }
}

function Read-YesNo {
    param(
        [string]$Prompt,
        [bool]$DefaultYes = $true
    )
    $suffix = if ($DefaultYes) { '[Y/n]' } else { '[y/N]' }
    while ($true) {
        $answer = (Read-Host "$Prompt $suffix").Trim()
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

function Get-ProjectVersion {
    $init = Join-Path $PSScriptRoot 'humblebundle\__init__.py'
    if (-not (Test-Path -LiteralPath $init)) { return $null }
    $match = Select-String -LiteralPath $init -Pattern '__version__\s*=\s*"([^"]+)"' |
        Select-Object -First 1
    if ($match) { return $match.Matches[0].Groups[1].Value }
    return $null
}

Push-Location $PSScriptRoot
try {
    Write-Host 'humblebundle.py - release' -ForegroundColor Green
    Write-Note "Directory: $PSScriptRoot"
    $version = Get-ProjectVersion
    if ($version) { Write-Note "Version:   $version" }

    # --- preflight -----------------------------------------------------------
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw 'git was not found on PATH.'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.git'))) {
        throw "No .git directory in $PSScriptRoot - is this the repository root?"
    }

    $current = (& git rev-parse --abbrev-ref HEAD).Trim()
    Assert-LastExit 'git rev-parse'
    if ($current -eq 'HEAD') {
        throw 'HEAD is detached - check out a branch before releasing.'
    }
    $target = if ($Branch) { $Branch } else { $current }
    Write-Note "Branch:    $current -> origin/$target"

    # --- commit --------------------------------------------------------------
    Write-Step 'Changes'
    $changes = @(& git status --porcelain)
    Assert-LastExit 'git status'

    if ($changes.Count -eq 0) {
        Write-Note 'Working tree is clean - nothing to commit.'
    }
    else {
        Write-Host "    $($changes.Count) pending item(s):" -ForegroundColor Yellow
        $changes | ForEach-Object { Write-Host "      $_" }

        $text = $Message
        while ([string]::IsNullOrWhiteSpace($text)) {
            $text = Read-Host 'Commit message'
            if ([string]::IsNullOrWhiteSpace($text)) {
                Write-Host '    A commit message is required to continue (Ctrl+C aborts).' -ForegroundColor Yellow
            }
        }
        $text = $text.Trim()

        & git add -A
        Assert-LastExit 'git add'
        & git diff --cached --stat
        & git commit -m $text
        Assert-LastExit 'git commit'
    }

    # --- push to GitHub ------------------------------------------------------
    if ($SkipPush) {
        Write-Step 'Push'
        Write-Note 'Skipped (-SkipPush).'
    }
    else {
        Write-Step "Push to origin/$target"
        $hasUpstream = $false
        & git config --get "branch.$current.remote" | Out-Null
        if ($LASTEXITCODE -eq 0) { $hasUpstream = $true }

        if ($hasUpstream -and $target -eq $current) {
            & git push
        }
        else {
            & git push -u origin $target
        }
        Assert-LastExit 'git push'
        Write-Note "Pushed $current to origin/$target."
    }

    # --- build + publish to PyPI --------------------------------------------
    if ($SkipPublish) {
        Write-Step 'PyPI'
        Write-Note 'Skipped (-SkipPublish).'
    }
    else {
        Write-Step 'PyPI'
        if (Read-YesNo 'Build and upload to PyPI? (token prompt is required - Ctrl+C to cancel)' $true) {
            $publishScript = Join-Path $PSScriptRoot 'publish.ps1'
            if (-not (Test-Path -LiteralPath $publishScript)) {
                throw "publish.ps1 not found at $publishScript."
            }
            $publishArgs = @{ Build = $true }
            if ($Test) { $publishArgs['Test'] = $true }
            if ($Python) { $publishArgs['Python'] = $Python }

            # publish.ps1 reports its own failures (missing toolchain, twine
            # check, upload); let them surface once instead of re-wrapping.
            & $publishScript @publishArgs
            Assert-LastExit 'publish.ps1'
        }
        else {
            Write-Note 'Skipped PyPI upload.'
        }
    }

    Write-Host "`nRelease complete." -ForegroundColor Green
    if ($version) {
        Write-Note "If $version is already on PyPI, bump it in humblebundle/__init__.py before the next run."
    }
}
finally {
    Pop-Location
}
