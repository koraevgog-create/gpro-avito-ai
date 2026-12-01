#define MyAppName "GPRO Avito AI"
#define MyAppVersion "0.3.0"
#define MyAppExeName "GPRO_Avito_AI.exe"
[Setup]
AppId={{1C09D50B-B26F-4B41-9E9B-9D2ED5CC78B6}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\GPRO Avito AI
DefaultGroupName=GPRO
OutputDir=installer
OutputBaseFilename=GPRO_Avito_AI_Setup_v0.3
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}
[Files]
Source: "dist\GPRO_Avito_AI.exe"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{autoprograms}\GPRO Avito AI"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\GPRO Avito AI"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительно:"
[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить GPRO Avito AI"; Flags: nowait postinstall skipifsilent
