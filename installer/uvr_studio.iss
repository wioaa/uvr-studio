; UVR Studio 安装包脚本（Inno Setup 6）
;
; 编译方式：python tools/build_installer.py
; 或手动：  ISCC.exe /DAppVersion=1.2.1B /DAppVersionNumeric=1.2.1.0 installer\uvr_studio.iss
;
; 几个刻意的选择：
;   * PrivilegesRequired=lowest + {autopf}：装到 %LOCALAPPDATA%\Programs。
;     程序把 models / outputs / runtime 放在自己目录下，装进 Program Files
;     普通用户就写不进去了，模型和 CUDA 运行时都会下载失败。
;   * 安装包只包含程序本体，不含 models / outputs / runtime / logs / .cache。
;     这些是用户资产（CUDA 运行时 2.9GB、模型 1GB），重装时不能删、不能覆盖。
;   * 卸载不删用户数据，只在最后提示路径。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "0.0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\UVR Studio"
#endif
#ifndef Compression
  #define Compression "lzma2/max"
#endif

#define AppName "UVR Studio"
#define AppPublisher "wioaa"
#define AppUrl "https://github.com/wioaa/uvr-studio"
#define AppExeName "UVR Studio.exe"

[Setup]
; AppId 一经发布就不能改，否则升级会变成并存安装
AppId={{94BC465E-8979-4D85-9FE6-5AC9E3A670BC}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/issues
AppUpdatesURL={#AppUrl}/releases
VersionInfoVersion={#AppVersionNumeric}
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersionNumeric}

DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=no
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline

OutputDir=..\dist\installer
OutputBaseFilename=UVR-Studio-{#AppVersion}-setup
SetupIconFile=..\uvr_gui\assets\app.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} {#AppVersion}

Compression={#Compression}
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
; 用 InfoBeforeFile 而不是 LicenseFile：
;   LicenseFile 会生成"我接受 / 我不接受"页，不接受就装不下去 —— 这是
;   「必须同意才能安装」的门槛。GPL-3.0 第 9 条明确接收副本不要求接受
;   许可，设这个门槛与该条冲突。InfoBeforeFile 是纯信息页，只有"下一步"，
;   用户能完整看到 EULA，但不需要同意。
InfoBeforeFile=EULA.zh_CN.txt

[Languages]
Name: "chinesesimp"; MessagesFile: "lang\ChineseSimplified.isl"; InfoBeforeFile: "EULA.zh_CN.txt"
Name: "english"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "EULA.en.txt"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; 程序本体。用户资产目录全部排除，靠 exclude 保住重装时的模型与 CUDA 运行时
Source: "{#SourceDir}\*"; DestDir: "{app}"; \
    Flags: ignoreversion recursesubdirs createallsubdirs; \
    Excludes: "models\*,outputs\*,runtime\*,logs\*,.cache\*,.tmp\*,__pycache__\*,*.pyc,*.pyo"
; GPL-3.0 要求随二进制提供各组件的许可证文本
Source: "licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
; EULA 与软件一起安装，卸载时不删（用户可能仍需查阅许可条款）
Source: "EULA.zh_CN.txt"; DestDir: "{app}"; DestName: "EULA.txt"; Flags: ignoreversion
Source: "EULA.en.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; \
    Flags: nowait postinstall shellexec skipifsilent

[UninstallDelete]
; 只清运行时垃圾，模型 / 输出 / CUDA 运行时一律保留
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\.cache"

[Code]
function InitializeSetup(): Boolean;
begin
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  { 静默卸载（/VERYSILENT）下绝不能弹窗，否则脚本会一直等在那里 }
  if UninstallSilent then
    Exit;

  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{app}');
    if DirExists(DataDir + '\models') or DirExists(DataDir + '\runtime') then
      MsgBox('模型、分离结果与 GPU 运行时已保留，未随程序删除：' + #13#10 + #13#10 +
             DataDir + '\models' + #13#10 +
             DataDir + '\outputs' + #13#10 +
             DataDir + '\runtime' + #13#10 + #13#10 +
             '确认不再需要后，可以手动删除整个目录。' + #13#10 +
             '保留它们可以让下次安装直接复用，省去重新下载。',
             mbInformation, MB_OK);
  end;
end;
