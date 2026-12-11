; Inno Setup script for Jazz's Snip Poster (built by desktop/build.sh on Windows)
#define MyVersion GetEnv("SP_VERSION")

[Setup]
AppId={{3F8B2C71-9D4E-4A6B-8E1F-5C2D7A9B0E63}
AppName=Jazz's Snip Poster
AppVersion={#MyVersion}
AppVerName=Jazz's Snip Poster {#MyVersion}
AppPublisher=Jazz Calls Home
AppPublisherURL=https://github.com/jazzcallshome/snip-poster
DefaultDirName={autopf}\Jazz's Snip Poster
DefaultGroupName=Jazz's Snip Poster
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\build\out
OutputBaseFilename=SnipPoster-Windows-Setup
SetupIconFile=..\..\build\icons\icon.ico
UninstallDisplayIcon={app}\SnipPoster.exe
UninstallDisplayName=Jazz's Snip Poster
CloseApplications=yes
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Put a shortcut on the desktop"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Snip Poster (minimised) when I sign in, so it keeps posting"; GroupDescription: "Posting:"

[Files]
Source: "..\..\build\dist\SnipPoster\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\Jazz's Snip Poster"; Filename: "{app}\SnipPoster.exe"
Name: "{autodesktop}\Jazz's Snip Poster"; Filename: "{app}\SnipPoster.exe"; Tasks: desktopicon
Name: "{userstartup}\Jazz's Snip Poster"; Filename: "{app}\SnipPoster.exe"; Parameters: "--minimized"; Tasks: startup

[Run]
Filename: "{app}\SnipPoster.exe"; Description: "Open Jazz's Snip Poster"; Flags: nowait postinstall skipifsilent
