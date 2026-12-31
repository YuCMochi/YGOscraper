"""tests/api/test_results.py - 從市場資料計算到結果 API，確認缺卡資訊有傳到前端"""
import json

import pytest
from fastapi.testclient import TestClient

from app.routers import tasks
from app.services import storage
from app.services.calculator_service import PurchaseOptimizer
from app.services.cleaner_service import JUDGED_FILENAME, DataCleaner
from app.services.ruten_scraper import RutenScraper
from app.services.version_matcher import MATCH, UNCLEAR
from server import app


@pytest.mark.parametrize("rows, missing, total", [
    ("黑魔術師,s1,100,1,1_2,黑魔術師\n", ["青眼白龍"], 160),
    ("", ["青眼白龍", "黑魔術師"], 0),  # 有搜尋結果，但清理後一件都不剩
])
async def test_missing_cards_reach_api(tmp_dir, monkeypatch, rows, missing, total):
    cart = {"shopping_cart": [
        {"card_name_zh": "青眼白龍", "required_amount": 1},
        {"card_name_zh": "黑魔術師", "required_amount": 1},
    ]}
    (tmp_dir / "cart.json").write_text(json.dumps(cart), encoding="utf-8")
    (tmp_dir / "m.csv").write_text(
        "search_card_name,seller_id,price,stock_qty,product_id,product_name\n" + rows,
        encoding="utf-8",
    )
    # 青眼白龍有 2 件無法判斷，其中 1 件沒庫存；黑魔術師的都已判斷
    (tmp_dir / JUDGED_FILENAME).write_text(
        "search_card_name,stock_qty,verdict,reason\n"
        f"青眼白龍,1,{UNCLEAR},\n青眼白龍,0,{UNCLEAR},\n黑魔術師,1,{MATCH},\n",
        encoding="utf-8",
    )
    plan = PurchaseOptimizer().optimize(
        str(tmp_dir / "cart.json"), str(tmp_dir / "m.csv"),
        str(tmp_dir / "a.log"), str(tmp_dir / "plan.json"),
    )
    monkeypatch.setattr(storage, "get_plan", lambda name: plan)
    monkeypatch.setattr(storage, "get_cart", lambda name: cart)

    result = await tasks.get_results("test")

    assert [card["card_name_zh"] for card in result["missing_cards"]] == missing
    assert [card["unclear_listings"] for card in result["missing_cards"]] == [1, 0][:len(missing)]
    assert result["total_cost"] == total


async def test_nothing_found_on_ruten_lists_all_cards_as_missing(tmp_dir, monkeypatch):
    """露天完全搜不到時，從爬蟲寫的空檔案一路跑到計算，仍要列出缺卡"""
    scraper = RutenScraper()

    async def no_products(session, keyword):
        return [], ""

    monkeypatch.setattr(scraper, "_search", no_products)
    cart, raw, clean = (str(tmp_dir / name) for name in ("cart.json", "raw.csv", "clean.csv"))
    with open(cart, "w", encoding="utf-8") as f:
        json.dump({"shopping_cart": [
            {"card_name_zh": "虛構卡", "required_amount": 2, "target_card_numbers": ["ZZQX-JP998"]},
        ]}, f)

    await scraper.run(cart, raw)
    DataCleaner(get_versions=lambda cid: []).clean(raw, clean, cart)
    plan = PurchaseOptimizer().optimize(
        cart, clean, str(tmp_dir / "a.log"), str(tmp_dir / "plan.json")
    )

    (card,) = plan["missing_cards"]
    assert (card["missing"], card["has_listing"]) == (2, False)
    assert plan["summary"]["grand_total"] == 0


def test_items_with_empty_text_fields_reach_api(tmp_dir, monkeypatch):
    """商品沒有圖片等文字資料時，結果頁仍要打得開；賣家名稱剛好是 NA 也不能當成空值"""
    monkeypatch.setattr(storage, "get_project_dir", lambda name: str(tmp_dir))
    (tmp_dir / "cart.json").write_text(json.dumps(
        {"shopping_cart": [{"card_name_zh": "A", "required_amount": 1}]}
    ), encoding="utf-8")
    (tmp_dir / "m.csv").write_text(
        "search_card_name,seller_id,price,stock_qty,product_id,product_name,"
        "shipping_methods,option_name,post_time,image_url,warnings\n"
        "A,NA,100,1,1,,,,,,\n", encoding="utf-8",
    )
    PurchaseOptimizer().optimize(
        str(tmp_dir / "cart.json"), str(tmp_dir / "m.csv"),
        str(tmp_dir / "a.log"), str(tmp_dir / "plan.json"),
    )

    response = TestClient(app).get("/api/projects/test/results")

    assert response.status_code == 200
    (seller,) = response.json()["plan"]
    assert seller["seller"] == "NA"
    assert (seller["items"][0]["name"], seller["items"][0]["image_url"]) == ("", "")


def test_old_plan_with_nan_can_still_be_opened(tmp_dir, monkeypatch):
    monkeypatch.setattr(storage, "get_project_dir", lambda name: str(tmp_dir))
    (tmp_dir / "plan.json").write_text(
        '{"sellers": {"s": {"items_subtotal": 5, "shipping_cost": 60, "items": '
        '[{"product_id": 1, "price": 5, "buy_qty": 1, "image_url": NaN}]}}}', encoding="utf-8",
    )

    response = TestClient(app).get("/api/projects/test/results")

    assert response.status_code == 200
    assert response.json()["plan"][0]["items"][0]["image_url"] is None


def test_store_name_and_link_reach_api(tmp_dir, monkeypatch):
    """沒買的那件商品有店名時也要用得到；舊的結果沒有店名，仍要打得開"""
    monkeypatch.setattr(storage, "get_project_dir", lambda name: str(tmp_dir))
    (tmp_dir / "cart.json").write_text(json.dumps(
        {"shopping_cart": [{"card_name_zh": "A", "required_amount": 1}]}
    ), encoding="utf-8")
    (tmp_dir / "m.csv").write_text(
        "search_card_name,seller_id,price,stock_qty,product_id,store_name,seller_account\n"
        "A,12345,100,1,1,,\nA,12345,200,1,2,測試卡舖,test-card\n", encoding="utf-8",
    )
    PurchaseOptimizer().optimize(
        str(tmp_dir / "cart.json"), str(tmp_dir / "m.csv"),
        str(tmp_dir / "a.log"), str(tmp_dir / "plan.json"),
    )
    client = TestClient(app)
    (seller,) = client.get("/api/projects/test/results").json()["plan"]
    assert (seller["store_name"], seller["store_url"]) == (
        "測試卡舖", "https://www.ruten.com.tw/store/test-card/")

    plan = json.loads((tmp_dir / "plan.json").read_text(encoding="utf-8"))
    del plan["sellers"]["12345"]["store_name"], plan["sellers"]["12345"]["seller_account"]
    (tmp_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (seller,) = client.get("/api/projects/test/results").json()["plan"]
    assert (seller["store_name"], seller["store_url"]) == ("", "")


@pytest.mark.parametrize("is_choice, expected", [
    ("False", {"unclear_listings": 0, "not_choice_listings": 1, "unknown_choice_listings": 0}),
    ("", {"unclear_listings": 0, "not_choice_listings": 0, "unknown_choice_listings": 1}),
])
def test_missing_card_says_when_choice_sellers_only_is_the_reason(tmp_dir, is_choice, expected):
    """卡片只因為「只看露天心選」而買不到時，要和缺貨、版本不明分開；本來就不符的不算"""
    cart, raw, clean = (str(tmp_dir / name) for name in ("cart.json", "raw.csv", "clean.csv"))
    with open(cart, "w", encoding="utf-8") as f:
        json.dump({"cart_settings": {"choice_sellers_only": True}, "shopping_cart": [
            {"card_name_zh": "增殖的G", "required_amount": 1, "target_card_numbers": ["RC04-JP005"]},
        ]}, f)
    with open(raw, "w", encoding="utf-8") as f:
        f.write("search_card_name,product_id,product_name,seller_id,price,stock_qty,image_url,is_choice_seller\n")
        f.write(f"增殖的G,1,RC04-JP005 增殖的G,s,10,1,,{is_choice}\n")
        f.write(f"增殖的G,2,RC04-JP999 別張卡,s,10,1,,{is_choice}\n")

    DataCleaner(get_versions=lambda cid: []).clean(raw, clean, cart)
    plan = PurchaseOptimizer().optimize(cart, clean, str(tmp_dir / "a.log"), str(tmp_dir / "plan.json"))

    (card,) = plan["missing_cards"]
    assert {key: card[key] for key in expected} == expected
