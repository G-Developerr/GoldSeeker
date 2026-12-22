; GoldSeeker Windows installer (Inno Setup 6). Built by desktop/build.py on Windows.
; Per-user install: no administrator rights needed, nothing outside the user's profile.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\GoldSeeker"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{6E1B6E52-3C55-4F0B-9B1F-1F2B9C0A7D31}
AppName=GoldSeeker
AppVersion={#AppVersion}
AppPublisher=GoldSeeker (self-hosted)
DefaultDirName={localappdata}\Programs\GoldSeeker
DefaultGroupName=GoldSeeker
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=GoldSeeker-Setup-{#AppVersion}
SetupIconFile=icons\goldseeker.ico
UninstallDisplayIcon={app}\GoldSeeker.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\GoldSeeker"; Filename: "{app}\GoldSeeker.exe"
Name: "{group}\{cm:UninstallProgram,GoldSeeker}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\GoldSeeker"; Filename: "{app}\GoldSeeker.exe"; Tasks: desktopicon

[Registry]
; The app itself adds this entry (start with Windows) and follows the owner's choice; here it is only removed.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "GoldSeeker"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\GoldSeeker.exe"; Description: "{cm:LaunchProgram,GoldSeeker}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\GoldSeeker.exe"; Parameters: "--quit"; RunOnceId: "StopEngine"

[Code]
// The engine keeps running with the window closed: stop it before its files are replaced.
// control.json exists only while a version that understands --quit is running.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{localappdata}\GoldSeeker\control.json')) and
     FileExists(ExpandConstant('{app}\GoldSeeker.exe')) then
    Exec(ExpandConstant('{app}\GoldSeeker.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

// Your data (%LOCALAPPDATA%\GoldSeeker) is NOT removed on uninstall.
