; Aera Windows installer (Inno Setup 6). Unsigned. Per-user by default, so no administrator rights
; are needed. Company files and settings are the user's own and are never removed on uninstall.
;   iscc /DSourceDir=<abs path to dist\Aera> /DOutputDir=<abs folder> /DAppVersion=<x.y.z> packaging\aera.iss
#ifndef SourceDir
  #error SourceDir must name the built dist\Aera folder
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F1C7C2E-5B7A-4E55-9E1A-0D7B8C3A9F21}
AppName=Aera
AppVersion={#AppVersion}
DefaultDirName={autopf}\Aera
DefaultGroupName=Aera
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=Aera-setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\Aera.exe

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\Aera"; Filename: "{app}\Aera.exe"
Name: "{autodesktop}\Aera"; Filename: "{app}\Aera.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\Aera.exe"; Description: "Start Aera"; Flags: nowait postinstall skipifsilent
