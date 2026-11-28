<#
.SYNOPSIS
Remove CornerNote's per-user Windows launchers without stopping a running note.
.PARAMETER PurgeConfig
Also delete the default APPDATA\CornerNote settings directory. Vault notes,
local logs/runtime metadata, and the source checkout are preserved.
#>
[CmdletBinding()]
param([switch]$PurgeConfig)

$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Run uninstall-windows.ps1 from PowerShell on Windows.'
}

$RoamingRoot = $env:APPDATA
if (-not $RoamingRoot) { $RoamingRoot = [Environment]::GetFolderPath('ApplicationData') }
$LocalRoot = $env:LOCALAPPDATA
if (-not $LocalRoot) { $LocalRoot = [Environment]::GetFolderPath('LocalApplicationData') }
$ConfigDir = Join-Path $RoamingRoot 'CornerNote'
$BinDir = Join-Path $LocalRoot 'CornerNote\bin'
$Launchers = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'CornerNote.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Startup')) 'CornerNote.lnk'),
    (Join-Path $BinDir 'corner-note.cmd'),
    (Join-Path $BinDir 'cornernote-daemon.cmd'),
    (Join-Path $BinDir 'cornernote-bootstrap.pyw')
)
foreach ($Launcher in $Launchers) {
    if (Test-Path -LiteralPath $Launcher -PathType Leaf) {
        Remove-Item -LiteralPath $Launcher -Force
    }
}
if ((Test-Path -LiteralPath $BinDir -PathType Container) -and
    (@(Get-ChildItem -LiteralPath $BinDir -Force).Count -eq 0)) {
    Remove-Item -LiteralPath $BinDir
}
if ($PurgeConfig -and (Test-Path -LiteralPath $ConfigDir)) {
    Remove-Item -LiteralPath $ConfigDir -Recurse -Force
}

Write-Host 'Removed CornerNote launchers. The running daemon was left active.'
Write-Host 'Save your draft and exit CornerNote before removing its checkout or runtime.'
if (-not $PurgeConfig) { Write-Host "Kept settings in $ConfigDir" }
