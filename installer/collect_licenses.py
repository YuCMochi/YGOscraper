"""
collect_licenses.py - 收集安裝檔裡所有第三方套件的授權文字
============================================================
由 ygoscraper.spec 呼叫。只收實際打包進去的 Python 套件，所以不需要自己維護清單。
有套件找不到授權檔時會讓打包失敗，這時要把授權文字放進 licenses/<套件名稱>.txt。
"""
import os
import re
import sys
from importlib.metadata import distributions
from pathlib import Path

EXTRA_DIR = Path(__file__).parent / "licenses"
_LICENSE_NAME = re.compile(r"licen[cs]e|copying|notice|authors", re.IGNORECASE)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").strip()


def _python_license() -> str:
    # Windows 放在安裝資料夾，Linux 和標準函式庫放在一起
    for directory in (Path(sys.base_prefix), Path(os.__file__).parent):
        if (path := directory / "LICENSE.txt").exists():
            return _read(path)
    raise RuntimeError("找不到 Python 的授權檔")


def collect(bundled_files: list[str], frontend: Path) -> str:
    """
    Args:
        bundled_files: 打包進去的檔案原本的路徑
        frontend: 已經建置好的前端資料夾
    """
    bundled = {os.path.realpath(path) for path in bundled_files}
    sections = {
        "Python": _python_license(),
        "Frontend packages": _read(frontend / "dist" / ".vite" / "license.md"),
        # 只提供 CSS，所以 Vite 沒有列進去
        "tailwindcss": _read(frontend / "node_modules" / "tailwindcss" / "LICENSE"),
    }
    sections |= {path.stem: _read(path) for path in EXTRA_DIR.glob("*.txt")}

    missing = []
    for dist in distributions():
        files = [(file, Path(os.path.realpath(dist.locate_file(file)))) for file in dist.files or []]
        # PyInstaller 的啟動程式也會放進 exe，但不在 bundled_files 裡
        if dist.name != "pyinstaller" and not any(str(path) in bundled for _, path in files):
            continue
        texts = [
            f"--- {file.name}\n{_read(path)}"
            for file, path in files
            if _LICENSE_NAME.search(file.name) and file.suffix not in (".py", ".pyc")
        ]
        if texts:
            sections[f"{dist.name} {dist.version}"] = "\n\n".join(texts)
        elif dist.name not in sections:
            missing.append(dist.name)
    if missing:
        raise RuntimeError(f"這些套件沒有授權檔，請補到 {EXTRA_DIR}：{'、'.join(missing)}")

    line = "=" * 80
    return "YGOscraper 使用了以下第三方軟體。\n\n" + "\n\n".join(
        f"{line}\n{name}\n{line}\n\n{sections[name]}" for name in sorted(sections, key=str.lower)
    ) + "\n"
