; Inno Setup script for Activity Hub (Windows x64).
; Pass version at compile time, e.g.:
;   iscc /DMyAppVersion=0.1.0 activity-browser.iss

#ifndef MyAppVersion
  #define VersionFile FileOpen(AddBackslash(SourcePath) + "..\..\VERSION.txt")
  #define MyAppVersion Trim(FileRead(VersionFile))
  #expr FileClose(VersionFile)
#endif

#define MyAppName "Activity Hub"
#define MyAppPublisher "Activity Hub contributors"
#define MyAppURL "https://github.com/romainsacchi/activity-hub"
#define MyAppExeName "activity-browser.exe"

[Setup]
AppId={{A1B2C3D4-E5F6-4789-ABCD-ACTIVITYBROWSER}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
; Windows Apps list title (default would be "AppName version AppVersion").
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\..\LICENSE.txt
OutputDir=..\..\dist\installers
OutputBaseFilename=ActivityHub-{#MyAppVersion}-windows-x64-setup
VersionInfoDescription=Activity Hub Setup
VersionInfoTextVersion={#MyAppVersion}
SetupIconFile=activity-hub.ico
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

; PyInstaller onedir: Inno's ignoreversion copy does not remove stale files.
; Leftover activity_hub-*.dist-info from earlier stamps makes
; importlib.metadata.version() report an old build id (e.g. YYYYMMDD+sha).
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\{#MyAppExeName}"
Type: files; Name: "{app}\dependencies.txt"

[Files]
Source: "..\..\dist\activity-browser\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\dist\ActivityHub-{#MyAppVersion}-windows-x64-dependencies.txt"; DestDir: "{app}"; DestName: "dependencies.txt"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
