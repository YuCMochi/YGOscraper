"""
app/paths.py - 本機資料夾位置的統一管理
=========================================
使用者資料和下載來的卡庫都放在作業系統的標準資料夾，不放在程式資料夾，
這樣更新或重裝程式時資料不會不見：
  - Windows : %LOCALAPPDATA%\\YGOscraper
  - macOS   : ~/Library/Application Support/YGOscraper
  - Linux   : ~/.local/share/YGOscraper

開發或測試時可以用環境變數 YGOSCRAPER_HOME 指定其他位置。
"""
import os
from pathlib import Path

from platformdirs import user_data_dir

APP_HOME = os.path.abspath(
    os.environ.get("YGOSCRAPER_HOME") or user_data_dir("YGOscraper", appauthor=False)
)

DATA_DIR = os.path.join(APP_HOME, "data")  # 專案與全域設定
TRASH_DIR = os.path.join(APP_HOME, "trash")  # 刪除的專案
CARD_DB_DIR = os.path.join(APP_HOME, "card_db")  # 卡庫與編號表
KONAMI_CACHE_DIR = os.path.join(APP_HOME, "konami_cache")  # 查過的卡號

# v0.4.3 以前的資料放在程式資料夾裡的 data/
LEGACY_DATA_DIR = str(Path(__file__).resolve().parents[1] / "data")
MIGRATION_RECORD = os.path.join(APP_HOME, "migrated.json")


def write_atomic(path: str, content: bytes) -> None:
    """先寫到暫存檔再換上去，中途當掉也不會留下寫到一半的檔案。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # 檔名加上程序編號，同時開兩個程式時才不會寫到同一個暫存檔
    temp_path = f"{path}.{os.getpid()}.tmp"
    with open(temp_path, "wb") as f:
        f.write(content)
    os.replace(temp_path, path)
