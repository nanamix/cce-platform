[Setup]
AppId=io.nanamix.cce.platform
AppName=CCE Platform
AppVersion={#Version}
DefaultDirName={localappdata}\Programs\CCE Platform
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\cce-platform.exe

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\CCE Platform"; Filename: "{app}\cce-platform.exe"
