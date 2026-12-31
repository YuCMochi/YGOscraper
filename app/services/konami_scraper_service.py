"""
app/services/konami_scraper_service.py - 查詢一張卡的所有卡號
================================================================
串起找 CID、爬 Konami 卡片頁和本機快取三個步驟，routers 只需要呼叫 get_card_numbers。
"""
import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Optional

from app.paths import KONAMI_CACHE_DIR, write_atomic
from app.services import konami_cid_finder
from app.services.card_db import CardDatabaseService
from app.services.konami_scraper import (
    KonamiError,
    KonamiScraper,
    KonamiUnreachableError,
)

logger = logging.getLogger(__name__)


class KonamiScraperService:
    """
    使用方法：
        service = KonamiScraperService()
        result = service.get_card_numbers(card, card_db)
    """

    def __init__(self, cache_dir: str = KONAMI_CACHE_DIR):
        self._scraper = KonamiScraper()
        self._cache_dir = cache_dir
        # 同時加入很多張卡時一次只查一張，避免對 Konami 送出大量請求
        self._lock = threading.Lock()
        self._unreachable: Optional[KonamiUnreachableError] = None

    def get_card_numbers(self, card: dict, card_db: CardDatabaseService) -> dict:
        """
        取得一張卡的所有版本卡號。Konami 連不上時改用上次存下的結果。

        Args:
            card: CardDatabaseService 回傳的卡片
            card_db: 用來排除已知的 CID，並記住新找到的 CID
        Returns:
            cid: Konami 編號，查不到時是 None
            cid_guessed: 編號是比對出來的，可能配錯
            card_numbers: [{"card_number", "rarity_id", "pack_name"}]
            cached_at: 用的是舊快取時，當初查詢的時間；即時查到的是 None
        Raises:
            KonamiError: Konami 有問題，也沒有快取可用
        """
        with self._lock:
            cid = card["cid"] or self._find_cid(card, card_db)
            if not cid:
                return {"cid": None, "cid_guessed": False, "card_numbers": [], "cached_at": None}
            cid_guessed = card["cid_guessed"] or not card["cid"]
            try:
                card_numbers = self._fetch_versions(cid)
            except KonamiError as e:
                cached = self._read_cache(cid)
                if cached is None:
                    raise
                logger.warning(f"CID {cid} 改用 {cached['fetched_at']} 的快取: {e}")
                return {
                    "cid": cid,
                    "cid_guessed": cid_guessed,
                    "card_numbers": cached["card_numbers"],
                    "cached_at": cached["fetched_at"],
                }

        self._write_cache(cid, card_numbers)
        return {
            "cid": cid, "cid_guessed": cid_guessed, "card_numbers": card_numbers, "cached_at": None,
        }

    def get_versions(self, cid: int | str) -> list[dict]:
        """
        取得一張卡的所有版本，有快取就不連線。

        使用者加入卡片時已經查過並存下快取，計算時不需要每張卡再查一次。
        連不上一次之後就不再連線，否則每張卡都要等到逾時。

        Raises:
            KonamiError: 沒有快取，Konami 也連不上
        """
        cached = self._read_cache(str(cid))
        if cached:
            return cached["card_numbers"]
        if self._unreachable:
            raise self._unreachable
        try:
            card_numbers = self._fetch_versions(str(cid))
        except KonamiUnreachableError as e:
            self._unreachable = e
            raise
        self._write_cache(str(cid), card_numbers)
        return card_numbers

    def _fetch_versions(self, cid: str) -> list[dict]:
        return [
            {k: v[k] for k in ("card_number", "rarity_id", "pack_name")}
            for v in self._scraper.get_versions(cid)
            if v["card_number"]
        ]

    def _find_cid(self, card: dict, card_db: CardDatabaseService) -> Optional[str]:
        html = self._scraper.search(konami_cid_finder.search_params(card))
        results = konami_cid_finder.parse_search_results(html)
        cid = konami_cid_finder.pick_cid(card, results, card_db.known_cids())
        if cid:
            logger.info(f"「{card['name']}」在 Konami 對應到 CID {cid}")
            card_db.save_found_cid(card, cid)
        return cid

    def _cache_path(self, cid: str) -> str:
        return os.path.join(self._cache_dir, f"{cid}.json")

    def _read_cache(self, cid: str) -> Optional[dict]:
        try:
            with open(self._cache_path(cid), encoding="utf-8") as f:
                cached = json.load(f)
            return {k: cached[k] for k in ("fetched_at", "card_numbers")}
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning(f"CID {cid} 的快取無法使用: {e}")
            return None

    def _write_cache(self, cid: str, card_numbers: list[dict]) -> None:
        content = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "card_numbers": card_numbers,
        }
        try:
            write_atomic(
                self._cache_path(cid), json.dumps(content, ensure_ascii=False).encode("utf-8")
            )
        except OSError as e:
            logger.warning(f"儲存 CID {cid} 的快取失敗: {e}")
