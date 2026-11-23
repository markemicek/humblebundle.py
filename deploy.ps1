<#
.SYNOPSIS
    Commit, push to GitHub, then build and publish to PyPI.

.DESCRIPTION
    One-shot release script, wired to Ctrl+Shift+B through .vscode/tasks.json.

    Steps:
      1. Verifies this directory is the git repository root.
      2. Shows the pending changes, asks for a commit message and commits
         everything (skipped when the working tree is clean).
      3. Asks whether to push the branch to `origin` (GitHub), then pushes and
         sets the upstream if needed. Answer `n` to keep the commit local.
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
    .\deploy.ps1 -SkipPush          # commit + build + publish, no push prompt
    .\deploy.ps1 -Push              # push without asking
#>
[CmdletBinding()]
param(
    # Commit message. Prompts when omitted.
    [string]$Message,

    # Branch to push. Defaults to the checked-out branch.
    [string]$Branch,

    # Upload to TestPyPI instead of PyPI.
    [switch]$Test,

    # Commit only - never push to GitHub, and do not ask.
    [switch]$SkipPush,

    # Push without asking. Ignored when -SkipPush is also set.
    [switch]$Push,

    # Do not build or upload to PyPI.
    [switch]$SkipPublish,

    # Interpreter used to build and upload. Resolution order:
    #   -Python <path>  ->  $env:HB_PYTHON  ->  `python` on PATH.
    [string]$Python
)

$ErrorActionPreference = 'Stop'

# Git must never page or open an editor here. Either one takes over the console
# and the script looks frozen until you press `q` or close the window, which is
# exactly what happens at `git diff --cached --stat` on a short terminal panel.
$env:GIT_PAGER = 'cat'
$env:PAGER = 'cat'
$env:GIT_OPTIONAL_LOCKS = '0'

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

    # `git branch --show-current` also works on a branch with no commits yet,
    # where `git rev-parse --abbrev-ref HEAD` fails with "ambiguous argument".
    $current = ((& git --no-pager branch --show-current 2>$null) -join '').Trim()
    if ($LASTEXITCODE -ne 0) {
        $current = ((& git --no-pager rev-parse --abbrev-ref HEAD 2>$null) -join '').Trim()
        Assert-LastExit 'git rev-parse'
    }
    if ([string]::IsNullOrWhiteSpace($current) -or $current -eq 'HEAD') {
        throw 'HEAD is detached - check out a branch before releasing.'
    }
    $target = if ($Branch) { $Branch } else { $current }
    Write-Note "Branch:    $current -> origin/$target"

    # --- commit --------------------------------------------------------------
    Write-Step 'Changes'
    $changes = @(& git --no-pager status --porcelain)
    Assert-LastExit 'git status'

    if ($changes.Count -eq 0) {
        Write-Note 'Working tree is clean - nothing to commit.'
    }
    else {
        Write-Host "    $($changes.Count) pending item(s):" -ForegroundColor Yellow
        $changes | ForEach-Object { Write-Host "      $_" }

        # `git add -A` stages every non-ignored file, and the next step pushes to
        # a public GitHub repository. The gitleaks pre-commit hook is the last
        # line of defence, but it only runs when `pre-commit install` has been
        # run in this checkout, so verify that before committing.
        $hook = Join-Path $PSScriptRoot '.git\hooks\pre-commit'
        if (-not (Test-Path -LiteralPath $hook)) {
            Write-Host '    WARNING: the secret-scanning pre-commit hook is not installed.' -ForegroundColor Yellow
            Write-Host '    This commit will not be scanned for tokens or keys before it is pushed.' -ForegroundColor Yellow
            Write-Host '    Install it once with:  python -m pre_commit install' -ForegroundColor Yellow
            if (-not (Read-YesNo '    Commit without a secret scan?' $false)) {
                throw "Aborted: run 'python -m pre_commit install' and retry."
            }
        }

        $text = $Message
        while ([string]::IsNullOrWhiteSpace($text)) {
            $text = Read-Host 'Commit message'
            if ([string]::IsNullOrWhiteSpace($text)) {
                Write-Host '    A commit message is required to continue (Ctrl+C aborts).' -ForegroundColor Yellow
            }
        }
        $text = $text.Trim()

        Write-Note "Message:   $text"
        & git --no-pager add -A
        Assert-LastExit 'git add'

        # Capture the stat and re-print it through PowerShell. Letting git write
        # straight to the console lets it hand the output to `less`, which blocks
        # the script on a short terminal instead of returning to the prompt.
        $stat = @(& git --no-pager diff --cached --stat)
        Assert-LastExit 'git diff --cached'
        if ($stat.Count -gt 0) { $stat | ForEach-Object { Write-Host "      $_" } }

        & git --no-pager commit -m $text
        Assert-LastExit 'git commit'
    }

    # --- push to GitHub ------------------------------------------------------
    Write-Step 'Push to GitHub'

    $doPush = $false
    if ($SkipPush) {
        Write-Note 'Skipped (-SkipPush).'
    }
    elseif ($Push) {
        $doPush = $true
    }
    else {
        $doPush = Read-YesNo "Push '$current' to origin/$target now?" $true
    }

    if ($doPush) {
        $hasUpstream = $false
        & git config --get "branch.$current.remote" | Out-Null
        if ($LASTEXITCODE -eq 0) { $hasUpstream = $true }

        if ($hasUpstream -and $target -eq $current) {
            & git --no-pager push
        }
        else {
            & git --no-pager push -u origin $target
        }
        Assert-LastExit 'git push'
        Write-Note "Pushed $current to origin/$target."
    }
    elseif (-not $SkipPush) {
        Write-Note 'Skipped GitHub push - the commit stays local.'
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
