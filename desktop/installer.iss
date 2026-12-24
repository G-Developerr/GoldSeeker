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
CloseApplications=yes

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

function Reopen: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:REOPEN|0}') = '1');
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

function OldIsOpen: Boolean;
begin
  Result := InUse(ExpandConstant('{app}\GoldSeeker.exe')) or
    InUse(ExpandConstant('{app}\_internal\cryptography\hazmat\bindings\_rust.pyd'));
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

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  CloseOld;
  while OldIsOpen do begin
    if SuppressibleMsgBox(
         'Το GoldSeeker που έχεις ήδη είναι ακόμα ανοιχτό, και δεν μπορώ να βάλω τη νέα έκδοση στη θέση του.' + #13#10#13#10 +
         '1. Κάτω δεξιά, δίπλα στο ρολόι, πάτα δεξί κλικ στο εικονίδιο G και διάλεξε «Κλείσιμο εντελώς».' + #13#10 +
         '2. Αν το antivirus ελέγχει ακόμα αυτό το αρχείο, περίμενε να τελειώσει.' + #13#10 +
         '3. Πάτα Επανάληψη.',
         mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then begin
      Result := 'Το GoldSeeker είναι ακόμα ανοιχτό. Κλείσε το εντελώς και άνοιξε ξανά αυτό το αρχείο. Δεν άλλαξε τίποτα.';
      Exit;
    end;
    CloseOld;
  end;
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
  if Changing or (ExpandConstant('{param:REOPEN|0}') <> '1') then
    Exit;
  Exec(ExpandConstant('{localappdata}\Programs\GoldSeeker\GoldSeeker.exe'), '', '', SW_SHOWNORMAL, ewNoWait, Code);
end;

// Your data (%LOCALAPPDATA%\GoldSeeker) is NOT removed on uninstall.
