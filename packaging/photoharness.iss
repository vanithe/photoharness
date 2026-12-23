; SPDX-License-Identifier: MIT
; Copyright (c) 2026 Michael Foresto
; The Windows installer. Built by build-windows.ps1 with Inno Setup (https://jrsoftware.org/isinfo.php).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{44F2E087-3CFF-4F61-8A51-662A8CAA0481}
AppName=photoharness
AppVersion={#AppVersion}
AppVerName=photoharness {#AppVersion}
AppPublisher=Michael Foresto
AppPublisherURL=https://github.com/vanithe/photoharness
AppSupportURL=https://github.com/vanithe/photoharness/issues
AppCopyright=Copyright (c) 2026 Michael Foresto
; Installs for you alone, so it never asks for an administrator's password.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\photoharness
DisableProgramGroupPage=yes
DisableDirPage=auto
LicenseFile=..\LICENSE
SetupIconFile=photoharness.ico
UninstallDisplayIcon={app}\photoharness.exe
OutputDir=..\dist
OutputBaseFilename=photoharness-setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: desktopicon; Description: "Put a photoharness shortcut on the desktop"; Flags: unchecked

[Files]
Source: "..\dist\photoharness\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\build\licenses\*"; DestDir: "{app}\licenses"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\photoharness"; Filename: "{app}\photoharness.exe"; Comment: "Gather, de-duplicate and sort your photos"
Name: "{autodesktop}\photoharness"; Filename: "{app}\photoharness.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\photoharness.exe"; Description: "Open photoharness now"; Flags: nowait postinstall skipifsilent

; Uninstalling removes the app only. Your photos, and the index in %LOCALAPPDATA%\photoharness, stay.
