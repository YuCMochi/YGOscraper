"""
app/services/card_db.py - 本機卡片資料庫
==========================================
卡片資料來自 salix5 的公開資源，下載後存在本機：
  - cards.cdb      (SQLite 格式，含卡名/攻守/種族/屬性)
  - cid_table.json (Konami 編號 CID → passcode 的對照表)

啟動時先用本機的檔案，再到背景檢查更新。下載失敗或檔案格式不對時，
繼續用原本的檔案，並在 status() 說明原因和資料日期。

所有路由（routers）只透過 CardDatabaseService 介面存取卡片資料。
"""
import json
import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

import requests

from app.config import CARD_IMAGE_BASE_URL, CARDS_CDB_URL, CID_TABLE_URL
from app.paths import CARD_DB_DIR, write_atomic
from app.services.site_errors import describe_request_error

logger = logging.getLogger(__name__)

CDB_FILE = "cards.cdb"
CID_FILE = "cid_table.json"
META_FILE = "meta.json"
FOUND_CIDS_FILE = "found_cids.json"

# 筆數低於這個值就當作檔案壞掉（2026-12-31 時兩個檔案都超過 13,000 筆）
MIN_ROWS = 10000
TIMEOUT = (10, 60)  # 連線、讀取的等待秒數

_CARD_COLUMNS = """
    SELECT t.id, t.name, d.type, d.atk, d.def,
           d.level, d.race, d.attribute, t.desc, d.alias
    FROM texts t
    JOIN datas d ON t.id = d.id
"""


def _parse_cdb(content: bytes) -> sqlite3.Connection:
    """把 cards.cdb 載入記憶體並確認能用。檔案有問題時拋出 ValueError。"""
    if not content.startswith(b"SQLite format 3\0"):
        raise ValueError("cards.cdb 不是 SQLite 檔案")
    # check_same_thread=False：背景更新和 API 會在不同執行緒使用這個連線
    db = sqlite3.connect(":memory:", check_same_thread=False)
    try:
        db.deserialize(content)
        rows = len(db.execute(_CARD_COLUMNS).fetchall())
    except sqlite3.Error as e:
        db.close()
        raise ValueError(f"cards.cdb 格式不對: {e}") from e
    if rows < MIN_ROWS:
        db.close()
        raise ValueError(f"cards.cdb 只有 {rows} 張卡，檔案可能不完整")
    return db


def _parse_cid_table(content: bytes) -> dict[str, str]:
    """讀取編號表，回傳 passcode → CID。檔案有問題時拋出 ValueError。"""
    try:
        table = {str(int(passcode)): str(int(cid)) for cid, passcode in json.loads(content).items()}
    except (ValueError, TypeError, AttributeError) as e:
        raise ValueError(f"cid_table.json 格式不對: {e}") from e
    if len(table) < MIN_ROWS:
        raise ValueError(f"cid_table.json 只有 {len(table)} 筆，檔案可能不完整")
    return table


_RESOURCES = {
    CDB_FILE: {"label": "卡片資料", "url": CARDS_CDB_URL, "parse": _parse_cdb},
    CID_FILE: {"label": "Konami 編號表", "url": CID_TABLE_URL, "parse": _parse_cid_table},
}


class CardDatabaseService:
    """
    卡片資料庫的統一存取介面。

    使用方法：
        db = CardDatabaseService()
        db.initialize()  # 伺服器啟動時呼叫一次
        results = db.search("青眼白龍")
    """

    def __init__(self, directory: str = CARD_DB_DIR):
        self._dir = directory
        self._loaded: dict = {}  # 檔名 → 已載入的內容
        self._meta: dict = {}  # 檔名 → {"etag", "date"}
        self._found_cids: dict[str, str] = {}  # 在 Konami 查到、編號表還沒有的 CID
        self._errors: dict[str, str] = {}  # 檔名 → 最近一次更新失敗的原因
        self._update_lock = threading.Lock()

    # ============================================================
    # 載入與更新
    # ============================================================

    def initialize(self) -> None:
        """載入本機的卡庫，並在背景檢查更新（不會等下載完成）。"""
        self._meta = self._read_json(META_FILE)
        self._found_cids = self._read_json(FOUND_CIDS_FILE)
        for name, resource in _RESOURCES.items():
            try:
                with open(os.path.join(self._dir, name), "rb") as f:
                    self._loaded[name] = resource["parse"](f.read())
            except FileNotFoundError:
                pass
            except (OSError, ValueError) as e:
                logger.warning(f"本機的 {name} 無法使用，會重新下載: {e}")
        self.start_update()

    def start_update(self) -> None:
        """在背景檢查更新；已經在更新時不重複執行。"""
        if self._update_lock.acquire(blocking=False):
            threading.Thread(target=self._update, daemon=True).start()

    def _update(self) -> None:
        """逐一更新兩個檔案。呼叫前必須先取得 _update_lock。"""
        try:
            for name in _RESOURCES:
                try:
                    self._update_one(name)
                    self._errors.pop(name, None)
                except requests.RequestException as e:
                    logger.warning(f"下載 {name} 失敗: {e}")
                    self._errors[name] = describe_request_error("GitHub", e)
                except ValueError as e:
                    logger.warning(f"下載的 {name} 無法使用: {e}")
                    self._errors[name] = "下載到的檔案格式不對"
                except OSError as e:
                    logger.warning(f"儲存 {name} 失敗: {e}")
                    self._errors[name] = "無法寫入本機資料夾"
        finally:
            self._update_lock.release()

    def _update_one(self, name: str) -> None:
        resource = _RESOURCES[name]
        headers = {}
        if name in self._loaded and self._meta.get(name, {}).get("etag"):
            headers["If-None-Match"] = self._meta[name]["etag"]
        response = requests.get(resource["url"], headers=headers, timeout=TIMEOUT)
        if response.status_code == 304:
            return
        response.raise_for_status()

        parsed = resource["parse"](response.content)
        try:
            date = parsedate_to_datetime(response.headers["Last-Modified"])
        except (KeyError, ValueError):
            date = datetime.now(timezone.utc)

        # 就算存檔失敗，這次執行也能用新資料
        self._loaded[name] = parsed
        self._meta[name] = {"etag": response.headers.get("ETag"), "date": date.isoformat()}
        write_atomic(os.path.join(self._dir, name), response.content)
        self._write_json(META_FILE, self._meta)

    def _read_json(self, name: str) -> dict:
        try:
            with open(os.path.join(self._dir, name), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            logger.warning(f"讀取 {name} 失敗: {e}")
            return {}

    def _write_json(self, name: str, data: dict) -> None:
        content = json.dumps(data, ensure_ascii=False).encode("utf-8")
        write_atomic(os.path.join(self._dir, name), content)

    # ============================================================
    # 狀態
    # ============================================================

    def is_ready(self) -> bool:
        """卡片資料和編號表都載入後才能搜尋"""
        return all(name in self._loaded for name in _RESOURCES)

    def status(self) -> dict:
        """
        回傳給前端顯示的狀態。

        Returns:
            ready: 能不能搜尋
            updating: 是否正在檢查更新
            data_date: 卡片資料的日期（ISO 8601），沒有資料時是 None
            error: 更新失敗的說明，沒有失敗時是 None
        """
        errors = [
            f"{_RESOURCES[name]['label']}更新失敗（{reason}）"
            for name, reason in list(self._errors.items())
        ]
        return {
            "ready": self.is_ready(),
            "updating": self._update_lock.locked(),
            "data_date": self._meta.get(CDB_FILE, {}).get("date")
            if CDB_FILE in self._loaded
            else None,
            "error": "、".join(errors) or None,
        }

    # ============================================================
    # 查詢介面（所有路由都只透過這些方法存取卡片資料）
    # ============================================================

    def _to_card(self, row: tuple) -> dict:
        passcode, name, c_type, atk, c_def, level, race, attr, desc, alias = row
        # alias 指向的卡，卡名和效果都相同才是異圖。只看 alias 會誤判：
        # 有些 alias 只是「規則上當作同名」的另一張卡，例如「海晶少女 藍水晶之心」。
        is_alt_art = bool(alias) and bool(
            self._loaded[CDB_FILE]
            .execute("SELECT 1 FROM texts WHERE id = ? AND name = ? AND desc = ?", (alias, name, desc))
            .fetchone()
        )
        cid = self._cid_of(passcode) or (self._cid_of(alias) if is_alt_art else None)
        official_cids = [self._loaded[CID_FILE].get(str(code)) for code in (passcode, alias)]
        return {
            "passcode": str(passcode),
            # 異圖和主卡共用同一個 CID，查到新 CID 時要記在主卡上
            "main_passcode": str(alias if is_alt_art else passcode),
            "name": name,
            "cid": cid,
            # 編號表沒有，是用數值和效果文字比對出來的，可能配錯
            "cid_guessed": bool(cid) and cid not in official_cids,
            "is_alt_art": is_alt_art,
            "type": c_type,
            "atk": atk,
            "def": c_def,
            "level": level,
            "race": race,
            "attribute": attr,
            "desc": desc,
            "image_url": f"{CARD_IMAGE_BASE_URL}{passcode}.jpg",
        }

    def _cid_of(self, passcode: int) -> Optional[str]:
        key = str(passcode)
        return self._loaded[CID_FILE].get(key) or self._found_cids.get(key)

    def search(self, query: str, limit: int = 50) -> list[dict]:
        """
        以關鍵字搜尋卡片（模糊搜尋）。

        Args:
            query: 搜尋關鍵字（例如：「青眼」）
            limit: 最多回傳的結果數量
        Returns:
            卡片資料的 list，欄位見 _to_card
        """
        rows = self._loaded[CDB_FILE].execute(
            f"{_CARD_COLUMNS} WHERE t.name LIKE ? LIMIT ?", (f"%{query}%", limit)
        ).fetchall()
        return [self._to_card(row) for row in rows]

    def get_card(self, passcode: int) -> Optional[dict]:
        """用 passcode 取得一張卡，沒有這張卡時回傳 None。"""
        row = self._loaded[CDB_FILE].execute(
            f"{_CARD_COLUMNS} WHERE t.id = ?", (passcode,)
        ).fetchone()
        return self._to_card(row) if row else None

    def known_cids(self) -> set[str]:
        """
        已經確定屬於某張卡的 CID。

        編號表裡有些新卡用的是暫時的 passcode，卡庫裡找不到對應的卡，
        這些 CID 不算已知，才能重新配對到正確的卡。
        """
        passcodes = {str(r[0]) for r in self._loaded[CDB_FILE].execute("SELECT id FROM datas")}
        known = {cid for code, cid in self._loaded[CID_FILE].items() if code in passcodes}
        return known | set(self._found_cids.values())

    def save_found_cid(self, card: dict, cid: str) -> None:
        """記住在 Konami 查到的 CID，下次不用再查。"""
        self._found_cids[card["main_passcode"]] = cid
        try:
            self._write_json(FOUND_CIDS_FILE, self._found_cids)
        except OSError as e:
            logger.warning(f"儲存 {FOUND_CIDS_FILE} 失敗，下次要重新查詢: {e}")
