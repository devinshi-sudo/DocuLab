; DocuLab (史师傅厨房) — Inno Setup 6 Windows Installer Script
; Safe overwrite upgrade: NEVER touches {userdocs}\DocuLab_Data

#ifndef MyAppVersion
  #define MyAppVersion "3.7.0"
#endif

#define MyAppName "史师傅厨房 (DocuLab)"
#define MyAppShortName "史师傅厨房"
#define MyAppExeName "DocuLab.exe"
#define MyAppPublisher "Devin Shi"

[Setup]
AppId={{D0C01AB0-3700-4E8B-9F2A-7B9E2E8C3700}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\DocuLab
DefaultGroupName={#MyAppShortName}
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=DocuLab-v{#MyAppVersion}-Windows-Setup
SetupIconFile=..\assets\doculab.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut (创建桌面图标)"; GroupDescription: "Additional icons:"; Flags: checkedonce

[Files]
Source: "..\dist\DocuLab\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppShortName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppShortName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppShortName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName} (立即启动史师傅厨房)"; Flags: nowait postinstall skipifsilent
