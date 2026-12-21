#define MyAppName "Помощник в суде"
#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#define MyAppPublisher "ЧОУ ВО «ЮЖНЫЙ УНИВЕРСИТЕТ (ИУБиП)»"
#define MyAppExeName "start-portable.cmd"

[Setup]
AppId={{7C3A1F2E-6B4D-4E8A-9C1D-2F5A8B7E9C10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL=https://iubip.ru
DefaultDirName={autopf}\Помощник в суде
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=EULA.txt
OutputDir=dist
OutputBaseFilename=Pomoshnik-v-sude-{#MyAppVersion}-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
UninstallDisplayIcon={app}\runtime\{#MyAppExeName}
SetupLogging=yes
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=Помощник в суде — установщик
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "service"; Description: "Служба Windows для всех пользователей (порт 8081, сеть)"; GroupDescription: "Режим установки:"; Flags: exclusive
Name: "portable"; Description: "Портативно для текущего пользователя (только этот компьютер, порт 8080)"; GroupDescription: "Режим установки:"; Flags: exclusive unchecked
Name: "firewall"; Description: "Открыть порт 8081 в брандмауэре для локальной сети"; GroupDescription: "Сеть:"; Flags: unchecked

[Files]
Source: "stage\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; ВНИМАНИЕ: license.lic НЕ входит в установщик. Лицензия с ЭЦП и привязкой
; к HWID заказчика высылается ОТДЕЛЬНЫМ файлом после подписания договора.
; Без неё программа работает в демонстрационном режиме.

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\runtime\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: portable
Name: "{group}\{#MyAppName}"; Filename: "http://127.0.0.1:8081/app"; Tasks: service
Name: "{group}\Подключить модель"; Filename: "{app}\runtime\first-run.cmd"; WorkingDir: "{app}"
Name: "{group}\Удалить {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\runtime\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: portable

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\prepare-env.ps1"" -InstallDir ""{app}"" -DataDir ""{commonappdata}\PomoshnikVSude"""; Flags: runhidden waituntilterminated; Tasks: service
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\prepare-env.ps1"" -InstallDir ""{app}"" -DataDir ""{localappdata}\PomoshnikVSude"""; Flags: runhidden waituntilterminated; Tasks: portable
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\detect-hardware.ps1"" -InstallDir ""{app}"""; Flags: runhidden waituntilterminated
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\install-service.ps1"" -InstallDir ""{app}"""; Flags: runhidden waituntilterminated; Tasks: service
Filename: "netsh.exe"; Parameters: "advfirewall firewall add rule name=""Помощник в суде 8081"" dir=in action=allow protocol=TCP localport=8081"; Flags: runhidden waituntilterminated; Tasks: service and firewall
Filename: "{app}\runtime\first-run.cmd"; Description: "Подключить модель сейчас"; Flags: postinstall nowait skipifsilent
Filename: "{app}\runtime\{#MyAppExeName}"; Description: "Запустить «Помощник в суде»"; Flags: postinstall nowait skipifsilent unchecked; Tasks: portable

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\uninstall-service.ps1"" -InstallDir ""{app}"""; Flags: runhidden waituntilterminated; RunOnceId: "PomoshnikVSude-service"
Filename: "netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Помощник в суде 8081"""; Flags: runhidden waituntilterminated; RunOnceId: "PomoshnikVSude-firewall"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  HardwareFile: String;
begin
  if CurStep = ssPostInstall then
  begin
    HardwareFile := ExpandConstant('{app}\hardware.json');
    if FileExists(HardwareFile) then
      MsgBox('Профиль железа определён. Рекомендации записаны в hardware.json.' + #13#10 +
             'Следующий шаг: «Подключить модель».', mbInformation, MB_OK)
    else
      MsgBox('Не удалось определить железо автоматически.' + #13#10 +
             'Модель можно выбрать вручную в «Подключить модель».',
             mbError, MB_OK);
  end;
end;
