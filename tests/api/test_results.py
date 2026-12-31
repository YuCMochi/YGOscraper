"""tests/api/test_results.py - 從市場資料計算到結果 API，確認缺卡資訊有傳到前端"""
import json

import pytest

from app.routers import tasks
from app.services import storage
from app.services.calculator_service import PurchaseOptimizer
from app.services.cleaner_service import JUDGED_FILENAME
from app.services.version_matcher import MATCH, UNCLEAR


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
        "search_card_name,stock_qty,verdict\n"
        f"青眼白龍,1,{UNCLEAR}\n青眼白龍,0,{UNCLEAR}\n黑魔術師,1,{MATCH}\n",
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
