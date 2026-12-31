; Inno Setup 設定。用法見 .github/workflows/windows-installer.yml
; 需要先把這些檔案放在 build\ 底下：
;   ChineseTraditional.isl、MicrosoftEdgeWebview2Setup.exe
; THIRD_PARTY_LICENSES.txt 由 ygoscraper.spec 產生

[Setup]
; AppId 決定新版會不會蓋掉舊版，發佈後不能改
AppId={{6C5C0C0E-6C0B-4B57-9C39-5B1D1B0E8A47}
AppName=YGOscraper
AppVersion={#AppVersion}
AppPublisher=YGOscraper
; 只裝給目前的使用者，不需要系統管理員權限
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\YGOscraper
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; 程式還開著時，會請使用者先關閉再更新或移除（和 desktop.py 的 MUTEX_NAME 相同）
AppMutex=YGOscraper-running
UninstallDisplayIcon={app}\YGOscraper.exe
SourceDir=..
OutputDir=dist
OutputBaseFilename=YGOscraper-{#AppVersion}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "zh_TW"; MessagesFile: "compiler:Default.isl,build\ChineseTraditional.isl"

[Messages]
ConfirmUninstall=確定要移除 %1 嗎？%n%n你的專案和設定會保留在 %LOCALAPPDATA%\YGOscraper，不需要的話可以自己刪除。

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[InstallDelete]
; 清掉舊版的程式檔。使用者資料在 {localappdata}\YGOscraper，不在這裡
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\YGOscraper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
Source: "build\THIRD_PARTY_LICENSES.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "build\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: WebView2Missing

[Icons]
Name: "{autoprograms}\YGOscraper"; Filename: "{app}\YGOscraper.exe"
Name: "{autodesktop}\YGOscraper"; Filename: "{app}\YGOscraper.exe"; Tasks: desktopicon

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "正在安裝 Microsoft Edge WebView2..."; Check: WebView2Missing
Filename: "{app}\YGOscraper.exe"; Description: "{cm:LaunchProgram,YGOscraper}"; Flags: nowait postinstall skipifsilent

[Code]
{ 判斷方式來自 https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution }
function WebView2Missing: Boolean;
var
  Version: String;
  Key: String;
begin
  Key := 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := not (
    (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\' + Key, 'pv', Version) or
     RegQueryStringValue(HKCU, 'Software\' + Key, 'pv', Version))
    and (Version <> '') and (Version <> '0.0.0.0'));
end;
