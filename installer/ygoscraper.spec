# PyInstaller 設定：把後端、建置好的前端和 Python 打包成一個資料夾
import sys
from pathlib import Path

sys.path.insert(0, SPECPATH)
from collect_licenses import collect

ROOT = Path(SPECPATH).parent

analysis = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "frontend" / "dist"), "frontend/dist")],
    excludes=["tkinter"],
)

# pywebview 附的 Android 元件用不到
analysis.datas = [entry for entry in analysis.datas if not entry[0].endswith(".jar")]

# setup.iss 會把這個檔案放在程式資料夾
(ROOT / "build" / "THIRD_PARTY_LICENSES.txt").write_text(
    collect(
        [source for _, source, _ in analysis.pure + analysis.binaries + analysis.datas],
        ROOT / "frontend",
    ),
    encoding="utf-8",
)

exe = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    # 繁中 Windows 預設用 Big5 寫檔，遇到日文卡名會出錯，所以固定用 UTF-8
    [("X utf8_mode=1", None, "OPTION")],
    exclude_binaries=True,
    name="YGOscraper",
    console=False,
)

COLLECT(exe, analysis.binaries, analysis.datas, name="YGOscraper")
