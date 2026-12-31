# PyInstaller 設定：把後端、建置好的前端和 Python 打包成一個資料夾
from pathlib import Path

ROOT = Path(SPECPATH).parent

analysis = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "frontend" / "dist"), "frontend/dist")],
    excludes=["tkinter"],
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
