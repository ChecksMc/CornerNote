<#
.SYNOPSIS
Stable repository-root entry point for the Windows installer.

The implementation lives under packaging/windows so the PowerShell helper and
the Inno Setup executable can invoke the same installation logic.
#>
[CmdletBinding()]
param(
    [string]$Msys2Root,
    [switch]$Autostart,
    [switch]$NoAutostart
)

$ErrorActionPreference = 'Stop'
$Implementation = Join-Path $PSScriptRoot 'packaging\windows\install.ps1'
if (-not (Test-Path -LiteralPath $Implementation -PathType Leaf)) {
    throw "CornerNote installer implementation was not found: $Implementation"
}

try {
    & $Implementation @PSBoundParameters
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} catch {
    Write-Error "CornerNote installation failed: $($_.Exception.Message)"
    exit 1
}
