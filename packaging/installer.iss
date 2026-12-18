; Inno Setup 6 installer script for EVE-Sentinel
; Supports custom install directory selection, desktop/start-menu shortcuts,
; clean uninstallation, and silent in-place auto-upgrades preserving user config.

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

#define MyAppName "EVE-Sentinel"
#define MyAppPublisher "Aliww2468"
#define MyAppURL "https://github.com/Aliww2468/eve-sentinel"
#define MyAppExeName "EVE-Sentinel.exe"

[Setup]
AppId={{8E5F2A91-4B73-4C19-9D24-61A0E7C3B210}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
DirExistsWarning=no
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\release
OutputBaseFilename=EVE-Sentinel-Setup-v{#MyAppVersion}
SetupIconFile=..\assets\sentinel.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}（欧服宁静双通道预警终端）
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=yes
AppMutex=EVESentinelSingleInstance

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Messages]
WelcomeLabel2=本向导将在您的电脑上安装 [name/ver]（EVE Online 欧服宁静双通道战术星图与预警终端）。%n%n安装过程中您可以自由选择安装目录，个人配置保存在系统用户目录中，后续自动更新不会丢失任何设置。

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加快捷方式："
Name: "autostart"; Description: "开机自动启动 EVE-Sentinel（可选）"; GroupDescription: "系统集成："; Flags: unchecked

[Files]
Source: "..\dist\EVE-Sentinel\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "EVE-Sentinel"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
procedure KillRunningSentinel();
var
  ResultCode: Integer;
begin
  { Force-terminate any running or invisible lingering EVE-Sentinel.exe before overwriting/removing files }
  if Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM EVE-Sentinel.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    if ResultCode = 0 then
      Sleep(450);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  KillRunningSentinel();
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  KillRunningSentinel();
  Result := True;
end;
