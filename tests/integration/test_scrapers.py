"""
tests/integration/test_scrapers.py - 每日檢查 Konami 和露天

檢查的是 app 自己解析出來的結果。網站有回應但格式變了，app 可能只會得到空白資料，
所以不能只看狀態碼或欄位名稱。

選用搜尋結果不到 110 件（一頁）、又有好幾件複數選項商品的卡號，
一次檢查只對露天送出二十個左右的請求。
"""
import json

import pandas as pd
import pytest

from app.config import RUTEN_IMAGE_BASE_URL
from app.services.calculator_service import PurchaseOptimizer
from app.services.cleaner_service import JUDGED_FILENAME, DataCleaner
from app.services.konami_cid_finder import parse_search_results, pick_cid, search_params
from app.services.konami_scraper import KonamiScraper
from app.services.konami_scraper_service import KonamiScraperService
from app.services.ruten_photo import check_photos
from app.services.ruten_scraper import RutenScraper
from app.services.version_matcher import NO
from tests.unit.test_konami_cid_finder import CYBERSE_CODE

CARD = {"name": "三眼怪", "cid": "4054", "card_number": "SD39-JP020"}


@pytest.mark.integration
class TestKonami:
    def test_card_page_lists_all_versions(self, tmp_path):
        service = KonamiScraperService(cache_dir=str(tmp_path))
        versions = service.get_versions(CARD["cid"])

        assert CARD["card_number"] in {v["card_number"] for v in versions}, (
            f"Konami 卡片頁讀不到 {CARD['card_number']}，只讀到 {versions}"
        )
        incomplete = [v for v in versions if not (v["rarity_id"] and v["pack_name"])]
        assert not incomplete, f"Konami 卡片頁有版本缺罕貴度或卡包：{incomplete}"

    def test_search_page_finds_card_without_cid(self):
        html = KonamiScraper().search(search_params(CYBERSE_CODE))
        cid = pick_cid(CYBERSE_CODE, parse_search_results(html), set())
        assert cid == "22706", "用 Konami 搜尋頁找不到電子界代碼魔術師的編號"


@pytest.mark.integration
class TestRuten:
    async def test_cart_to_purchase_plan(self, tmp_path):
        """從購物車走到購買方案，和使用者按下計算時執行的步驟相同"""
        cart, raw, clean = (str(tmp_path / n) for n in ("cart.json", "raw.csv", "clean.csv"))
        with open(cart, "w", encoding="utf-8") as f:
            json.dump({
                "shopping_cart": [{
                    "card_name_zh": CARD["name"],
                    "required_amount": 1,
                    "target_card_numbers": [{"card_number": CARD["card_number"]}],
                    "cid": int(CARD["cid"]),
                }],
                "global_settings": {},
                "cart_settings": {},
            }, f)

        await RutenScraper().run(cart, raw)
        try:
            listings = pd.read_csv(raw, dtype=str, keep_default_na=False)
        except pd.errors.EmptyDataError:
            pytest.fail(f"露天搜尋 {CARD['card_number']} 沒有任何商品，搜尋壞了或格式變了")

        for column in ("product_id", "product_name", "seller_id", "image_url"):
            assert (listings[column] != "").mean() > 0.9, f"露天商品大多缺少 {column}"
        # 有選項和沒有選項的商品，價格和庫存來自不同欄位，要分開檢查
        has_price = listings["price"].astype(int) > 0
        in_stock = listings["stock_qty"].astype(int) > 0
        has_option = listings["option_name"] != ""
        assert has_price[~has_option].mean() > 0.9, "露天沒有選項的商品，大多讀不到價格"
        assert in_stock[~has_option].mean() > 0.5, "露天沒有選項的商品，大多讀成沒有庫存"
        assert has_option.any(), "露天商品的選項都沒有展開"
        assert has_price[has_option].mean() > 0.9, "露天商品的選項大多讀不到價格"
        assert in_stock[has_option].any(), "露天商品的選項全部讀成沒有庫存"

        DataCleaner().clean(raw, clean, cart)
        judged = pd.read_csv(tmp_path / JUDGED_FILENAME, dtype=str, keep_default_na=False)
        # 查不到詳情時 app 會改用預設運費，不會報錯，所以要另外檢查。
        # 剛下架的商品本來就查不到，因此容許少數；確定不符的商品不會查運費，不列入
        usable = judged[judged["verdict"] != NO]
        assert (usable["shipping_methods"] != "").mean() > 0.9, "露天商品大多讀不到運費"

        plan = PurchaseOptimizer().optimize(cart, clean)
        assert plan["missing_cards"] == [], f"{len(listings)} 件商品裡沒有一件判斷為可買"
        assert plan["summary"]["total_items_cost"] > 0

        photos = set(listings["image_url"][:10])
        no_such_photo = f"{RUTEN_IMAGE_BASE_URL}/no-such-image.jpg"
        missing, unknown = check_photos(photos | {no_such_photo})
        # 少數幾張逾時沒關係，伺服器斷線時才會全部讀不到
        assert photos - missing - unknown, "露天商品圖全部讀不到"
        assert no_such_photo in missing, "露天沒有圖的商品，現在分辨不出來"
