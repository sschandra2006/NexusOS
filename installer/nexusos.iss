; NexusOS Single-File Windows Installer (Brother-driver-style setup)
; Build with Inno Setup 6:  ISCC.exe installer\nexusos.iss
; Output: dist\NexusOS-Setup-1.0.0.exe

#define AppName "NexusOS"
#define AppVersion "1.0.0"
#define AppPublisher "NexusOS Contributors"
#define AppURL "https://github.com/nexusos/nexusos"
#define AppExeName "NexusOS.exe"

[Setup]
AppId={{8F9B3C4E-6D2A-4A5E-9B1F-2E4D6C8A0B12}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=NexusOS-Setup-{#AppVersion}
SetupIconFile=..\apps\desktop\nexus.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
DisableProgramGroupPage=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "autostart"; Description: "Start NexusOS hotkey listener (Alt+Space) with Windows"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\NexusOS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Parameters: "--background"; Tasks: autostart

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName} now"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\NexusOS');
    if DirExists(DataDir) then
    begin
      if MsgBox('Do you also want to remove your private NexusOS data and downloaded models in ' + DataDir + '?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;
