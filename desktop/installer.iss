; GoldSeeker Windows installer (Inno Setup 6). Built by desktop/build.py on Windows.
; Per-user install: no administrator rights needed, nothing outside the user's profile.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\GoldSeeker"
#endif
; How long to wait for an antivirus that reads the new program, in seconds.
#ifndef AntivirusWait
  #define AntivirusWait "300"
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
; Windows would close whichever program has an old file open, an antivirus too. GoldSeeker itself: CloseOld.
CloseApplications=no
RestartApplications=no

[Languages]
; Inno Setup has no Greek of its own: the texts that the owner meets are below.
Name: "greek"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupAppTitle=Εγκατάσταση
SetupWindowTitle=Εγκατάσταση - %1
ButtonBack=< &Πίσω
ButtonNext=&Επόμενο >
ButtonInstall=&Εγκατάσταση
ButtonCancel=Άκυρο
ButtonFinish=&Τέλος
ButtonYes=&Ναι
ButtonNo=Ό&χι
ExitSetupTitle=Έξοδος από την εγκατάσταση
ExitSetupMessage=Η εγκατάσταση δεν ολοκληρώθηκε. Αν βγεις τώρα, δεν θα εγκατασταθεί η νέα έκδοση.%n%nΘέλεις να βγεις;
WizardSelectTasks=Επιλογές
SelectTasksDesc=Τι άλλο να γίνει;
SelectTasksLabel2=Διάλεξε τι θέλεις και πάτα Επόμενο.
WizardReady=Έτοιμο για εγκατάσταση
ReadyLabel1=Το [name] είναι έτοιμο να εγκατασταθεί στον υπολογιστή σου.
ReadyLabel2a=Πάτα Εγκατάσταση για να συνεχίσεις. Τα δεδομένα σου μένουν όπως είναι.
ReadyLabel2b=Πάτα Εγκατάσταση για να συνεχίσεις. Τα δεδομένα σου μένουν όπως είναι.
WizardPreparing=Προετοιμασία
PreparingDesc=Κλείνει η προηγούμενη έκδοση, αν είναι ανοιχτή.
CannotContinue=Η εγκατάσταση δεν μπορεί να συνεχίσει. Πάτα Άκυρο για έξοδο.
WizardInstalling=Εγκατάσταση
InstallingLabel=Περίμενε όσο εγκαθίσταται το [name].
FinishedHeadingLabel=Το [name] είναι έτοιμο
FinishedLabelNoIcons=Η εγκατάσταση του [name] ολοκληρώθηκε.
FinishedLabel=Η εγκατάσταση του [name] ολοκληρώθηκε. Το ανοίγεις από το εικονίδιό του.
ClickFinish=Πάτα Τέλος για να κλείσει αυτό το παράθυρο.
StatusClosingApplications=Κλείνει η προηγούμενη έκδοση...
StatusExtractFiles=Αντιγράφονται τα αρχεία...
StatusCreateIcons=Φτιάχνονται τα εικονίδια...
StatusRunProgram=Τελειώνει η εγκατάσταση...
UninstallAppTitle=Απεγκατάσταση
UninstallAppFullTitle=Απεγκατάσταση του %1
ConfirmUninstall=Να αφαιρεθεί το %1; Τα δεδομένα σου μένουν στον υπολογιστή.
UninstallStatusLabel=Περίμενε όσο αφαιρείται το %1.
WizardUninstalling=Απεγκατάσταση
StatusUninstalling=Αφαιρείται το %1...
UninstalledAll=Το %1 αφαιρέθηκε. Τα δεδομένα σου έμειναν.

; An antivirus that has never seen this version keeps its files closed while it reads them.
LdrCannotExecTemp=Το antivirus δεν αφήνει ακόμα να ανοίξει η εγκατάσταση, γιατί ελέγχει το αρχείο. Δεν άλλαξε τίποτα.%n%nΠερίμενε να τελειώσει ο έλεγχος και άνοιξε ξανά αυτό το αρχείο.
ErrorExecutingProgram=Δεν άνοιξε ακόμα:%n%1%n%nΑν το antivirus το ελέγχει, περίμενε να τελειώσει και άνοιξέ το από το εικονίδιό του.

[CustomMessages]
CreateDesktopIcon=Εικονίδιο στην &επιφάνεια εργασίας
AdditionalIcons=Εικονίδια:
LaunchProgram=Άνοιγμα του %1
UninstallProgram=Απεγκατάσταση του %1

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\GoldSeeker"; Filename: "{app}\GoldSeeker.exe"
Name: "{group}\{cm:UninstallProgram,GoldSeeker}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\GoldSeeker"; Filename: "{app}\GoldSeeker.exe"; Tasks: desktopicon
; An icon that is already there must not keep opening an older version from another folder.
Name: "{userdesktop}\GoldSeeker"; Filename: "{app}\GoldSeeker.exe"; Tasks: not desktopicon; Check: HasDesktopIcon

[Registry]
; The app itself adds this entry (start with Windows) and follows the owner's choice; here it is only removed.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "GoldSeeker"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\GoldSeeker.exe"; Description: "{cm:LaunchProgram,GoldSeeker}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\GoldSeeker.exe"; Parameters: "--quit"; RunOnceId: "StopEngine"

[Code]
var
  Changing, Opens: Boolean;
  Before: String;

function Reopen: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:REOPEN|0}') = '1');
end;

function HasDesktopIcon: Boolean;
begin
  Result := FileExists(ExpandConstant('{userdesktop}\GoldSeeker.lnk'));
end;

// Windows does not let a file change while a program uses it.
function InUse(const Name: String): Boolean;
var
  F: TFileStream;
begin
  Result := False;
  if not FileExists(Name) then
    Exit;
  try
    F := TFileStream.Create(Name, fmOpenReadWrite or fmShareExclusive);
    F.Free;
  except
    Result := True;
  end;
end;

function IsOpen(const Dir: String): Boolean;
begin
  Result := InUse(Dir + '\GoldSeeker.exe') or
    InUse(Dir + '\_internal\cryptography\hazmat\bindings\_rust.pyd');
end;

// Every program file, not only the two that a running GoldSeeker always has: one that an antivirus still reads
// is enough to stop an installation halfway.
function AnyInUse(const Dir: String): Boolean;
var
  Found: TFindRec;
  Ext: String;
begin
  Result := False;
  if not FindFirst(Dir + '\*', Found) then
    Exit;
  try
    repeat
      Ext := Lowercase(ExtractFileExt(Found.Name));
      if (Found.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then begin
        if (Found.Name <> '.') and (Found.Name <> '..') then
          Result := AnyInUse(Dir + '\' + Found.Name);
      end else if (Ext = '.exe') or (Ext = '.dll') or (Ext = '.pyd') then
        Result := InUse(Dir + '\' + Found.Name);
    until Result or not FindNext(Found);
  finally
    FindClose(Found);
  end;
end;

function OldIsOpen: Boolean;
begin
  Result := IsOpen(Before);
end;

// An antivirus may still be reading a file, or the program needs a moment to end.
function WaitUntilClosed(Seconds: Integer): Boolean;
var
  I: Integer;
begin
  for I := 1 to Seconds * 2 do begin
    if not OldIsOpen then
      Break;
    Sleep(500);
  end;
  Result := not OldIsOpen;
end;

procedure CloseOld;
var
  Code: Integer;
begin
  // Politely: the engine saves what it does and stops, and its window closes with it.
  // control.json exists only while a version that understands --quit is running.
  if FileExists(ExpandConstant('{localappdata}\GoldSeeker\control.json')) and
     FileExists(ExpandConstant('{app}\GoldSeeker.exe')) then begin
    if not Exec(ExpandConstant('{app}\GoldSeeker.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code) then
      Code := -1;
    Log('Asked the running version to close: ' + IntToStr(Code));
    if WaitUntilClosed(5) then
      Exit;
  end;
  if not OldIsOpen then
    Exit;
  // It did not listen. The database is made for this: nothing half-done is kept.
  Log('Ending the running version');
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM GoldSeeker.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  WaitUntilClosed(10);
end;

// GoldSeeker, GoldSeeker-2 ... GoldSeeker-9: program files only, the owner's data are in another folder.
function ProgramFolder(I: Integer): String;
begin
  Result := ExpandConstant('{localappdata}\Programs\GoldSeeker');
  if I > 1 then
    Result := Result + '-' + IntToStr(I);
end;

procedure UseAnotherFolder;
var
  I: Integer;
begin
  for I := 1 to 9 do
    if not AnyInUse(ProgramFolder(I)) then begin
      Log('The files in ' + Before + ' cannot be replaced. Using ' + ProgramFolder(I));
      WizardForm.DirEdit.Text := ProgramFolder(I);  // {app} from the next step on
      Exit;
    end;
end;

// Whatever keeps the old files (an antivirus, a program that is stuck), the new version goes in: beside them.
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  Before := ExpandConstant('{app}');
  CloseOld;
  if AnyInUse(Before) then
    Sleep(3000);
  if AnyInUse(Before) then
    UseAnotherFolder;
end;

// Program files that an earlier update had to leave behind.
procedure RemoveLeftBehind;
var
  I: Integer;
begin
  for I := 1 to 9 do
    if (CompareText(ProgramFolder(I), ExpandConstant('{app}')) <> 0) and
       FileExists(ProgramFolder(I) + '\unins000.exe') and not AnyInUse(ProgramFolder(I)) then
      DelTree(ProgramFolder(I), True, True, True);
end;

// The first start of a new version is when an antivirus reads it, and until it has finished Windows answers
// "access denied". `--quit` with nothing running does nothing, so it is the way to find out.
function OpensNow: Boolean;
var
  I, Code: Integer;
begin
  Result := False;
  for I := 0 to {#AntivirusWait} do begin
    Result := Exec(ExpandConstant('{app}\GoldSeeker.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
    if Result then
      Exit;
    if I = 0 then
      Log('The new version does not open yet: ' + SysErrorMessage(Code));
    WizardForm.StatusLabel.Caption := 'Το antivirus ελέγχει τη νέα έκδοση. Περίμενε λίγο...';
    WizardForm.Refresh;
    Sleep(1000);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
begin
  if CurStep = ssInstall then
    Changing := True;
  if CurStep = ssPostInstall then begin
    RemoveLeftBehind;
    Opens := OpensNow;
    if not Opens then
      SuppressibleMsgBox('Η νέα έκδοση μπήκε, αλλά το antivirus την ελέγχει ακόμα.' + #13#10#13#10 +
        'Όταν τελειώσει, άνοιξε το GoldSeeker από το εικονίδιό του. Δεν χρειάζεται να ξανακάνεις εγκατάσταση.',
        mbInformation, MB_OK, IDOK)
    else if Reopen then  // the «Ενημέρωση» button of the app (services/updates.py): it was open
      Exec(ExpandConstant('{app}\GoldSeeker.exe'), '', '', SW_SHOWNORMAL, ewNoWait, Code);
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and not Opens and (WizardForm.RunList.Items.Count > 0) then
    WizardForm.RunList.Checked[0] := False;
end;

// Started by the button and stopped before any file changed: the version that was running comes back.
procedure DeinitializeSetup;
var
  Code: Integer;
begin
  if Changing or (Before = '') or (ExpandConstant('{param:REOPEN|0}') <> '1') then
    Exit;
  Exec(Before + '\GoldSeeker.exe', '', '', SW_SHOWNORMAL, ewNoWait, Code);
end;

// Your data (%LOCALAPPDATA%\GoldSeeker) is NOT removed on uninstall.
