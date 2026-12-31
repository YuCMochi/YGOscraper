"""
tests/integration/test_external_resources.py - 每日檢查 salix5 的卡片資料

用 app 自己的 CardDatabaseService 下載和解析，不只看網站有沒有回應。
"""
import httpx
import pytest

from app.config import CARD_IMAGE_BASE_URL
from app.services.card_db import CardDatabaseService

BLUE_EYES = {"passcode": "89631139", "cid": "4007", "name": "青眼白龍"}


@pytest.mark.integration
class TestSalix5:
    def test_card_database_loads_and_finds_known_card(self, tmp_path):
        card_db = CardDatabaseService(str(tmp_path))
        # 直接在這裡更新完，不用等背景執行緒
        card_db._update_lock.acquire()
        card_db._update()

        assert card_db.status()["error"] is None, "salix5 的卡片資料抓不到或格式變了"
        card = next(
            (c for c in card_db.search(BLUE_EYES["name"]) if c["passcode"] == BLUE_EYES["passcode"]),
            None,
        )
        assert card, "salix5 的卡庫裡找不到青眼白龍"
        assert card["cid"] == BLUE_EYES["cid"], "salix5 的 Konami 編號表對不到青眼白龍"

    def test_card_image_accessible(self):
        response = httpx.get(
            f"{CARD_IMAGE_BASE_URL}{BLUE_EYES['passcode']}.jpg", timeout=15.0, follow_redirects=True
        )
        assert response.status_code == 200, f"salix5 卡圖回傳 {response.status_code}"
        assert "image" in response.headers.get("content-type", ""), "salix5 卡圖不是圖片"
