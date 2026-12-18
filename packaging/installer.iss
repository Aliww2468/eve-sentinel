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
CloseApplications=yes
RestartApplications=yes
AppMutex=EVESentinelSingleInstance

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupWindowTitle=安装 — %1
WelcomeLabel1=欢迎安装 [name]
WelcomeLabel2=本向导将在您的电脑上安装 [name/ver]（EVE Online 欧服宁静双通道战术星图与预警终端）。%n%n安装过程中您可以自由选择安装目录，个人配置保存在系统用户目录中，后续自动更新不会丢失任何设置。
ButtonNext=下一步(&N) >
ButtonBack=< 上一步(&B)
ButtonCancel=取消
ButtonInstall=开始安装(&I)
ButtonFinish=完成(&F)
ButtonBrowse=浏览(&R)...
WizardSelectDir=选择安装位置
SelectDirDesc=您想将 [name] 安装到哪个文件夹？
SelectDirLabel3=安装程序将把 [name] 安装到以下文件夹中。
SelectDirBrowseLabel=如需更改安装目录（例如安装到 D 盘），请点击“浏览”。确认无误后点击“下一步”。
DiskSpaceMBLabel=至少需要 [mb] MB 可用磁盘空间。
WizardSelectTasks=选择附加任务
SelectTasksDesc=您希望同时执行哪些附加任务？
SelectTasksLabel2=请选择在安装 [name] 时需要执行的附加任务，然后点击“下一步”：
WizardReady=准备安装
ReadyLabel1=安装程序现已准备好在您的电脑上安装 [name]。
ReadyLabel2a=点击“开始安装”继续，或点击“上一步”检查或修改安装目录。
WizardInstalling=正在安装
InstallingLabel=正在安装 [name]，请稍候...
FinishedHeadingLabel=[name] 安装完成
FinishedLabelNoIcons=安装程序已在您的电脑上完成 [name] 的安装。
FinishedLabel=安装程序已在您的电脑上完成 [name] 的安装。您可以通过桌面或开始菜单快捷方式启动程序。
ClickFinish=点击“完成”退出安装向导。
ConfirmUninstall=您确定要彻底卸载 %1 及其所有程序文件吗？（您的个人配置保留在 AppData 中不会误删）
UninstallStatusLabel=正在卸载 %1，请稍候...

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
