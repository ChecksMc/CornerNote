[CmdletBinding()]
param([switch]$PurgeConfig)

$ErrorActionPreference = 'Stop'
$Implementation = Join-Path $PSScriptRoot 'packaging\windows\uninstall.ps1'
if (-not (Test-Path -LiteralPath $Implementation -PathType Leaf)) {
    throw "CornerNote uninstaller implementation was not found: $Implementation"
}
try {
    & $Implementation @PSBoundParameters
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} catch {
    Write-Error "CornerNote removal failed: $($_.Exception.Message)"
    exit 1
}
