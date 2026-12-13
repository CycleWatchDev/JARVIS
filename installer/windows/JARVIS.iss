; The JARVIS installer for Windows (Inno Setup 6). Built by .github/workflows/installers.yml:
;   iscc /DAppVersion=1.12.0 /DStageDir=build\stage /DOutDir=dist installer\windows\JARVIS.iss
; build\stage comes from installer/build.py: JARVIS's files plus its own Python. Never settings.cfg.
;
; It installs for this user only (no admin prompt) into %LOCALAPPDATA%\Programs\JARVIS\<version>.
; Each version gets its own folder, so an update never overwrites the JARVIS that's running, and the
; version before stays as a way back (jarvis/installer.py). Settings and data live in %USERPROFILE%\.jarvis,
; which uninstalling leaves alone.
; Not code-signed (there's no certificate), so Windows SmartScreen asks first: docs/INSTALL.md.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef StageDir
  #define StageDir "..\..\build\stage"
#endif
#ifndef OutDir
  #define OutDir "..\..\dist"
#endif
#define VerDir "{app}\" + AppVersion

[Setup]
AppId={{DA5EE1B6-51E8-4690-B762-4DEAA8A6A106}
AppName=JARVIS
AppVersion={#AppVersion}
AppVerName=JARVIS {#AppVersion}
AppPublisher=JARVIS (open source)
AppPublisherURL=https://github.com/CycleWatchDev/JARVIS
AppSupportURL=https://github.com/CycleWatchDev/JARVIS/issues
AppUpdatesURL=https://github.com/CycleWatchDev/JARVIS/releases
DefaultDirName={localappdata}\Programs\JARVIS
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=JARVIS-Setup-{#AppVersion}
SetupIconFile=..\..\claude_page\jarvis-icon.ico
UninstallDisplayIcon={#VerDir}\claude_page\jarvis-icon.ico
UninstallDisplayName=JARVIS
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Put a JARVIS shortcut on the desktop"

[Files]
Source: "{#StageDir}\*"; DestDir: "{#VerDir}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\JARVIS"; Filename: "{#VerDir}\runtime\pythonw.exe"; Parameters: "-m jarvis voice"; WorkingDir: "{#VerDir}"; IconFilename: "{#VerDir}\claude_page\jarvis-icon.ico"; Comment: "J.A.R.V.I.S., your voice assistant"
Name: "{userdesktop}\JARVIS"; Filename: "{#VerDir}\runtime\pythonw.exe"; Parameters: "-m jarvis voice"; WorkingDir: "{#VerDir}"; IconFilename: "{#VerDir}\claude_page\jarvis-icon.ico"; Comment: "J.A.R.V.I.S., your voice assistant"; Tasks: desktopicon

[Run]
Filename: "{#VerDir}\runtime\pythonw.exe"; Parameters: "-m jarvis voice"; WorkingDir: "{#VerDir}"; Description: "Start JARVIS now"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; Every version folder (the update helper adds and removes them). ~\.jarvis is left alone.
Type: filesandordirs; Name: "{app}"
