#define MyAppName "CornerNote"
#define MyAppVersion "2.1.0-rc1"
#define MyAppPublisher "ChecksMc"
#define MyAppURL "https://github.com/ChecksMc/Cornernote-for-KDE-Plasma"

[Setup]
AppId={{CF5C5FBB-389D-4CAC-A5AA-01883620743D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
LicenseFile=..\..\LICENSE
DefaultDirName={localappdata}\Programs\CornerNote
DefaultGroupName=CornerNote
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist\windows
OutputBaseFilename=CornerNote-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
CloseApplications=no
RestartApplications=no
ArchitecturesAllowed=x64compatible
MinVersion=10.0
UninstallDisplayName={#MyAppName}
UninstallFilesDir={app}\uninstall
VersionInfoVersion=2.1.0.0
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} per-user installer
VersionInfoCompany={#MyAppPublisher}
VersionInfoCopyright=Copyright (C) 2026 {#MyAppPublisher}
UsePreviousAppDir=yes
UsePreviousLanguage=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "..\..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\RELEASE_NOTES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\config.example.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\corner-note"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\install-windows.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\uninstall-windows.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\packaging\windows\install.ps1"; DestDir: "{app}\packaging\windows"; Flags: ignoreversion
Source: "..\..\packaging\windows\uninstall.ps1"; DestDir: "{app}\packaging\windows"; Flags: ignoreversion
Source: "..\..\src\*"; DestDir: "{app}\src"; Excludes: "__pycache__,*.pyc,*.pyo"; \
    Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; \
    Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\uninstall-windows.ps1"""; \
    Flags: runhidden waituntilterminated; RunOnceId: "CornerNoteLaunchers"

[Run]
Filename: "{code:GetPythonwPath}"; \
    Parameters: """{localappdata}\CornerNote\bin\cornernote-bootstrap.pyw"" launch"; \
    Description: "Launch CornerNote"; Flags: nowait postinstall skipifsilent unchecked

[Code]
var
  Msys2Page: TInputDirWizardPage;
  StartupPage: TInputOptionWizardPage;
  RequestedStartup: String;

function RuntimeIsValid(Root: String): Boolean;
begin
  Result := FileExists(AddBackslash(Root) + 'ucrt64\bin\python.exe') and
    FileExists(AddBackslash(Root) + 'ucrt64\bin\pythonw.exe');
end;

function DetectMsys2Root(): String;
var
  Candidate: String;
begin
  { An explicit command-line root must never fall back to another runtime. }
  Candidate := ExpandConstant('{param:MSYS2ROOT|}');
  if Candidate <> '' then
  begin
    Result := Candidate;
    Exit;
  end;

  Candidate := GetPreviousData('Msys2Root', '');
  if RuntimeIsValid(Candidate) then
  begin
    Result := Candidate;
    Exit;
  end;

  Candidate := GetEnv('MSYS2_ROOT');
  if RuntimeIsValid(Candidate) then
  begin
    Result := Candidate;
    Exit;
  end;

  Candidate := ExpandConstant('{sd}\msys64');
  if RuntimeIsValid(Candidate) then
  begin
    Result := Candidate;
    Exit;
  end;

  Candidate := ExpandConstant('{localappdata}\msys64');
  if RuntimeIsValid(Candidate) then
  begin
    Result := Candidate;
    Exit;
  end;

  Result := ExpandConstant('{sd}\msys64');
end;

procedure InitializeWizard();
begin
  Msys2Page := CreateInputDirPage(
    wpSelectDir,
    'MSYS2 runtime',
    'Select the existing MSYS2 installation.',
    'CornerNote currently requires the UCRT64 Python, PyGObject, Cairo, and GTK 3 packages.',
    False,
    '');
  Msys2Page.Add('');
  Msys2Page.Values[0] := DetectMsys2Root();

  StartupPage := CreateInputOptionPage(
    Msys2Page.ID,
    'Start at login',
    'Choose how setup should handle login startup.',
    'Keeping the current setting preserves an earlier choice and leaves startup off on a fresh installation.',
    True,
    False);
  StartupPage.Add('Keep the current setting');
  StartupPage.Add('Enable start at login');
  StartupPage.Add('Disable start at login');
  StartupPage.SelectedValueIndex := 0;
  RequestedStartup := Lowercase(ExpandConstant('{param:AUTOSTART|keep}'));
  if RequestedStartup = 'enable' then
    StartupPage.SelectedValueIndex := 1
  else if RequestedStartup = 'disable' then
    StartupPage.SelectedValueIndex := 2;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = Msys2Page.ID) and not RuntimeIsValid(Msys2Page.Values[0]) then
  begin
    { /SUPPRESSMSGBOXES does not suppress the plain MsgBox function. }
    SuppressibleMsgBox(
      'The selected folder does not contain ucrt64\bin\python.exe and pythonw.exe.' + #13#10 +
      'Install the required UCRT64 packages in MSYS2, then select its root folder.',
      mbError,
      MB_OK,
      IDOK);
    Result := False;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if (RequestedStartup <> 'keep') and (RequestedStartup <> 'enable') and
     (RequestedStartup <> 'disable') then
  begin
    Result := 'Invalid /AUTOSTART value. Use keep, enable, or disable.';
    Exit;
  end;
  if not RuntimeIsValid(Msys2Page.Values[0]) then
    Result := 'The selected MSYS2 UCRT64 Python runtime is incomplete.';
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'Msys2Root', Msys2Page.Values[0]);
end;

function StartupArgument(): String;
begin
  case StartupPage.SelectedValueIndex of
    1: Result := ' -Autostart';
    2: Result := ' -NoAutostart';
  else
    Result := '';
  end;
end;

function GetPythonwPath(Param: String): String;
begin
  Result := AddBackslash(Msys2Page.Values[0]) + 'ucrt64\bin\pythonw.exe';
end;

var
  ConfigurationExitCode: Integer;

function GetCustomSetupExitCode(): Integer;
begin
  Result := ConfigurationExitCode;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Parameters: String;
  ResultCode: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;

  { Post-install exceptions alone can leave Setup reporting success. }
  ConfigurationExitCode := 1;
  Parameters :=
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{app}\install-windows.ps1') + '" -Msys2Root "' +
    Msys2Page.Values[0] + '"' + StartupArgument();
  if not Exec(
    ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    Parameters,
    ExpandConstant('{app}'),
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode) then
    RaiseException('Windows could not start the CornerNote installation helper.');
  if ResultCode <> 0 then
    RaiseException(
      'CornerNote configuration failed with exit code ' + IntToStr(ResultCode) +
      '. Check the MSYS2 UCRT64 packages and run setup again.');
  ConfigurationExitCode := 0;
end;
