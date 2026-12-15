#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif

#define AppName "TubeDesk"
#define AppPublisher "TubeDesk"
#define AppExeName "TubeDesk.exe"
#define AppUrl "https://github.com/maroX1245/TubeDesk"

[Setup]
AppId={{9C1EE93D-9812-4E0B-BC46-8F6A58BB6D1A}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}
AppUpdatesURL={#AppUrl}/releases
DefaultDirName={autopf}\TubeDesk
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\TubeDesk.exe
OutputDir=..\dist\installer
OutputBaseFilename=TubeDesk-Setup-{#AppVersion}-win64
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
CloseApplications=yes
RestartApplications=no
Uninstallable=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "..\dist\TubeDesk\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\TubeDesk"; Filename: "{app}\TubeDesk.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\TubeDesk"; Filename: "{app}\TubeDesk.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\TubeDesk.exe"; Description: "Launch TubeDesk"; WorkingDir: "{app}"; Flags: postinstall nowait skipifsilent
