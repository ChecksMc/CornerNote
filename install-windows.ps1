<#
.SYNOPSIS
Install per-user CornerNote launchers using an existing MSYS2 UCRT64 runtime.
.DESCRIPTION
Install the runtime in an MSYS2 UCRT64 terminal first:
  pacman -Syu
  pacman -S --needed mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-python-cairo mingw-w64-ucrt-x86_64-gtk3
Official runtime instructions:
  https://www.gtk.org/docs/installations/windows/
  https://pygobject.gnome.org/getting_started.html#windows
The checkout remains the application source. Installation never starts or
restarts a daemon, changes machine PATH, or requires administrator access.
#>
[CmdletBinding()]
param(
    [string]$Msys2Root,
    [switch]$Autostart,
    [switch]$NoAutostart
)

$ErrorActionPreference = 'Stop'
if ($Autostart -and $NoAutostart) {
    throw 'Choose either -Autostart or -NoAutostart.'
}
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Run install-windows.ps1 from PowerShell on Windows.'
}

$ProjectDir = $PSScriptRoot
$SetupInstructions = @'
Install MSYS2 from https://www.msys2.org/ and open its UCRT64 terminal.
Run pacman -Syu (reopen the terminal and repeat if the upgrade requests it), then:
pacman -S --needed mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-python-cairo mingw-w64-ucrt-x86_64-gtk3
Run this installer again. For a custom location, pass -Msys2Root 'D:\MSYS2'.
'@

$CandidateBins = @()
if ($Msys2Root) {
    $CandidateBins += Join-Path $Msys2Root 'ucrt64\bin'
} else {
    if ($env:MSYS2_ROOT) {
        $CandidateBins += Join-Path $env:MSYS2_ROOT 'ucrt64\bin'
    }
    if ($env:SystemDrive) {
        $CandidateBins += Join-Path $env:SystemDrive 'msys64\ucrt64\bin'
    }
    if ($env:LOCALAPPDATA) {
        $CandidateBins += Join-Path $env:LOCALAPPDATA 'msys64\ucrt64\bin'
    }
    foreach ($Command in @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $Candidate = Split-Path -Parent $Command.Source
        if ($Candidate -match '[\\/]ucrt64[\\/]bin$') {
            $CandidateBins += $Candidate
        }
    }
}

$UcrtBin = $null
foreach ($Candidate in $CandidateBins) {
    if ((Test-Path -LiteralPath (Join-Path $Candidate 'python.exe') -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $Candidate 'pythonw.exe') -PathType Leaf)) {
        $UcrtBin = (Resolve-Path -LiteralPath $Candidate).ProviderPath
        break
    }
}
if (-not $UcrtBin) {
    throw "MSYS2 UCRT64 python.exe and pythonw.exe were not found.`n$SetupInstructions"
}
$PythonExe = Join-Path $UcrtBin 'python.exe'
$PythonwExe = Join-Path $UcrtBin 'pythonw.exe'
$UcrtRoot = Split-Path -Parent $UcrtBin

# Test the same DLL/typelib environment that the generated bootstrap will use.
$SavedEnvironment = @{}
foreach ($Name in @('PATH', 'PYGI_DLL_PATH', 'GI_TYPELIB_PATH', 'GSETTINGS_SCHEMA_DIR', 'GDK_BACKEND')) {
    $SavedEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
}
try {
    $env:PATH = "$UcrtBin;$env:PATH"
    $env:PYGI_DLL_PATH = $UcrtBin
    $env:GI_TYPELIB_PATH = Join-Path $UcrtRoot 'lib\girepository-1.0'
    $env:GSETTINGS_SCHEMA_DIR = Join-Path $UcrtRoot 'share\glib-2.0\schemas'
    # A launcher may inherit GDK_BACKEND=x11/wayland from an MSYS2 shell.
    # This installation always uses the native Windows display backend.
    $env:GDK_BACKEND = 'win32'
    $Probe = "import sys; assert sys.platform == 'win32'; import gi, cairo; gi.require_version('Gtk', '3.0'); gi.require_version('Gdk', '3.0'); from gi.repository import Gtk, Gdk, Gio, GLib, Pango"
    try {
        & $PythonExe -c $Probe
        if ($LASTEXITCODE -ne 0) {
            throw 'The UCRT64 Python GTK 3 dependency check failed.'
        }
    } catch {
        throw "The UCRT64 Python GTK 3 dependency check failed.`n$SetupInstructions`n$($_.Exception.Message)"
    }
} finally {
    foreach ($Name in $SavedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $SavedEnvironment[$Name], 'Process')
    }
}

$RoamingRoot = $env:APPDATA
if (-not $RoamingRoot) { $RoamingRoot = [Environment]::GetFolderPath('ApplicationData') }
$LocalRoot = $env:LOCALAPPDATA
if (-not $LocalRoot) { $LocalRoot = [Environment]::GetFolderPath('LocalApplicationData') }
$ConfigDir = Join-Path $RoamingRoot 'CornerNote'
$ConfigPath = Join-Path $ConfigDir 'config.json'
$BinDir = Join-Path $LocalRoot 'CornerNote\bin'
foreach ($Directory in @($ConfigDir, $BinDir)) {
    [IO.Directory]::CreateDirectory($Directory) | Out-Null
}
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    Copy-Item -LiteralPath (Join-Path $ProjectDir 'config.example.json') -Destination $ConfigPath
}

# Use the runtime's JSON support so unknown and nested settings are retained.
# This helper is also executable on other hosts for preference regression tests.
$StartupPreference = @'
import json
import os
from pathlib import Path
import sys
import tempfile

action, filename, requested = sys.argv[1:4]
path = Path(filename)
settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
if not isinstance(settings, dict):
    raise ValueError("Configuration root must be an object")
if requested not in ("true", "false", "keep"):
    raise ValueError("Unknown startup preference")
if action == "read":
    saved = settings.get("autostart")
    enabled = (requested == "true" if requested != "keep"
               else saved if isinstance(saved, bool) else sys.argv[4] == "true")
    print("true" if enabled else "false")
elif action == "write" and requested != "keep":
    settings["autostart"] = requested == "true"
    fd, temporary = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(settings, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
else:
    raise ValueError("Unknown startup preference action")
'@
$Startup = [Environment]::GetFolderPath('Startup')
$StartupShortcut = Join-Path $Startup 'CornerNote.lnk'
$RequestedAutostart = if ($Autostart) { 'true' } elseif ($NoAutostart) { 'false' } else { 'keep' }
$ExistingStartup = if (Test-Path -LiteralPath $StartupShortcut -PathType Leaf) { 'true' } else { 'false' }
# Pass source through stdin so Windows PowerShell's legacy native argument
# quoting cannot strip Python string literals from a multiline -c argument.
$AutostartValue = $StartupPreference | & $PythonExe - read $ConfigPath $RequestedAutostart $ExistingStartup
if ($LASTEXITCODE -ne 0) { throw 'Could not read the CornerNote startup preference.' }
$StartAtLogin = $AutostartValue -eq 'true'

# Base64-encoded JSON keeps spaces, quotes, Unicode, dollar signs, and CMD
# metacharacters in checkout paths out of generated Python source syntax.
$BootstrapConfig = @{ repository = $ProjectDir; ucrt_bin = $UcrtBin } | ConvertTo-Json -Compress
$BootstrapConfig64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($BootstrapConfig))
$Bootstrap = @'
"""Generated CornerNote launcher; rerun install-windows.ps1 to update it."""
import base64
import json
import os
from pathlib import Path
import runpy
import sys

settings = json.loads(base64.b64decode("__CORNERNOTE_BOOTSTRAP_CONFIG__").decode("utf-8"))
repository = Path(settings["repository"])
ucrt_bin = Path(settings["ucrt_bin"])
ucrt_root = ucrt_bin.parent
os.environ["PATH"] = str(ucrt_bin) + os.pathsep + os.environ.get("PATH", "")
os.environ["PYGI_DLL_PATH"] = str(ucrt_bin)
os.environ["GI_TYPELIB_PATH"] = str(ucrt_root / "lib" / "girepository-1.0")
os.environ["GSETTINGS_SCHEMA_DIR"] = str(ucrt_root / "share" / "glib-2.0" / "schemas")
os.environ["XDG_DATA_DIRS"] = str(ucrt_root / "share") + os.pathsep + os.environ.get("XDG_DATA_DIRS", "")
if sys.platform == "win32":
    os.environ["GDK_BACKEND"] = "win32"
if hasattr(os, "add_dll_directory"):
    dll_directory = os.add_dll_directory(str(ucrt_bin))

# pythonw has no console streams. Preserve diagnostics in the user's local data.
if sys.stdout is None or sys.stderr is None:
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "CornerNote"
    local.mkdir(parents=True, exist_ok=True)
    log = (local / "cornernote.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log

arguments = sys.argv[1:]
daemon = bool(arguments and arguments[0] == "--daemon")
script = repository / "src" / "main.py" if daemon else repository / "corner-note"
sys.argv = [str(script), *(arguments[1:] if daemon else arguments)]
runpy.run_path(str(script), run_name="__main__")
'@
$Bootstrap = $Bootstrap.Replace('__CORNERNOTE_BOOTSTRAP_CONFIG__', $BootstrapConfig64)
$BootstrapPath = Join-Path $BinDir 'cornernote-bootstrap.pyw'
$Utf8 = [Text.UTF8Encoding]::new($false)
[IO.File]::WriteAllText($BootstrapPath, $Bootstrap, $Utf8)

# Percent signs are CMD expansion characters even inside quotes. Delayed
# expansion is disabled so exclamation marks in usernames remain literal.
$CmdPython = $PythonExe.Replace('%', '%%')
$CmdPythonw = $PythonwExe.Replace('%', '%%')
$CmdBootstrap = $BootstrapPath.Replace('%', '%%')
$ClientWrapper = "@echo off`r`nchcp 65001 >nul`r`nsetlocal DisableDelayedExpansion`r`n`"$CmdPython`" `"$CmdBootstrap`" %*`r`nexit /b %errorlevel%`r`n"
$DaemonWrapper = "@echo off`r`nchcp 65001 >nul`r`nsetlocal DisableDelayedExpansion`r`n`"$CmdPythonw`" `"$CmdBootstrap`" --daemon %*`r`n"
[IO.File]::WriteAllText((Join-Path $BinDir 'corner-note.cmd'), $ClientWrapper, $Utf8)
[IO.File]::WriteAllText((Join-Path $BinDir 'cornernote-daemon.cmd'), $DaemonWrapper, $Utf8)

$Shell = New-Object -ComObject WScript.Shell
$Programs = [Environment]::GetFolderPath('Programs')
[IO.Directory]::CreateDirectory($Programs) | Out-Null
$Shortcut = $Shell.CreateShortcut((Join-Path $Programs 'CornerNote.lnk'))
$Shortcut.TargetPath = $PythonwExe
$Shortcut.Arguments = '"' + $BootstrapPath + '" launch'
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = 'Open CornerNote (start it if needed)'
$Shortcut.Save()

if ($StartAtLogin) {
    [IO.Directory]::CreateDirectory($Startup) | Out-Null
    $Shortcut = $Shell.CreateShortcut($StartupShortcut)
    $Shortcut.TargetPath = $PythonwExe
    $Shortcut.Arguments = '"' + $BootstrapPath + '" --daemon'
    $Shortcut.WorkingDirectory = $ProjectDir
    $Shortcut.Description = 'Start CornerNote at login'
    $Shortcut.Save()
} elseif (Test-Path -LiteralPath $StartupShortcut) {
    if (-not (Test-Path -LiteralPath $StartupShortcut -PathType Leaf)) {
        throw "Cannot remove the startup entry because it is not a file: $StartupShortcut"
    }
    Remove-Item -LiteralPath $StartupShortcut -Force
}

# Save explicit choices only after creating/removing the startup entry succeeds.
if ($RequestedAutostart -ne 'keep') {
    $StartupPreference | & $PythonExe - write $ConfigPath $RequestedAutostart
    if ($LASTEXITCODE -ne 0) { throw 'Could not save the CornerNote startup preference.' }
}

Write-Host "Installed CornerNote for the current user using $PythonExe"
Write-Host 'Open CornerNote from the Start menu. An existing daemon was left running.'
Write-Host "Command-line client: $BinDir\corner-note.cmd"
Write-Host "Settings: $ConfigPath"
Write-Host "Start at login: $StartAtLogin"
Write-Host 'Keep this checkout in place. Uninstall with .\uninstall-windows.ps1.'
