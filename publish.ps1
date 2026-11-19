<#
.SYNOPSIS
    Build and upload humblebundle.py to PyPI.

.DESCRIPTION
    Verifies the artifacts in .\dist with `twine check`, then uploads them.

    The API token is read with Read-Host -AsSecureString, so it is never echoed
    to the console, written to shell history, or captured in a transcript. It is
    held only in this process's environment and cleared before the script exits.

.EXAMPLE
    .\publish.ps1
    .\publish.ps1 -Test      # upload to TestPyPI instead
    .\publish.ps1 -Build     # rebuild artifacts first
#>
[CmdletBinding()]
param(
    [switch]$Test,
    [switch]$Build
)

$ErrorActionPreference = 'Stop'

# The Microsoft Store Python 3.10 interpreter has twine + wheel + setuptools.
$python = 'python'
if (-not (Test-Path $python)) {
    throw "Python interpreter not found: $python"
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

# --- token -------------------------------------------------------------------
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
    & $python -m twine check $artifacts
    if ($LASTEXITCODE -ne 0) { throw 'twine check failed.' }

    $target = if ($Test) { 'TestPyPI' } else { 'PyPI' }
    Write-Host "`nUploading to $target..." -ForegroundColor Cyan
    & $python -m twine upload @repoArgs $artifacts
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
