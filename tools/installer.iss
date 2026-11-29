; Windows setup program, compiled by tools/installer.mts. Installs for the current user,
; so it asks for no administrator password.
[Setup]
AppId={{7B0E3C1A-52D4-4F0B-9C57-0D6B7A1E4F2A}
AppName=Dupio
AppVersion={#Version}
AppPublisher=codeundefined
AppPublisherURL=https://github.com/codeundefinedhq/dupio
DefaultDirName={autopf}\Dupio
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\Dupio.exe
OutputBaseFilename=Dupio-windows-setup
Compression=lzma2
SolidCompression=yes

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[InstallDelete]
; an update must not leave the older Python's files behind
Type: filesandordirs; Name: "{app}\resources"

[Icons]
Name: "{autoprograms}\Dupio"; Filename: "{app}\Dupio.exe"
Name: "{autodesktop}\Dupio"; Filename: "{app}\Dupio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Dupio.exe"; Description: "{cm:LaunchProgram,Dupio}"; Flags: nowait postinstall skipifsilent
