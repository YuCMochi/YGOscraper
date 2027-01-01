"""
tests/integration/test_seller_shipping.py - 用真實賣家驗證運費

驗收標準：30 個真實賣家，計算用的運費要和露天回傳的各寄送方式全部一致。
"""
import json

import httpx
import pandas as pd
import pytest

from app.config import RUTEN_ITEMS_API_BASE_URL
from app.services.calculator_service import PurchaseOptimizer
from app.services.ruten_scraper import RutenScraper

SELLERS = 30
KEYWORD = "SD33-JP017"  # 幻銃士，賣家夠多
STORE_PREFIXES = ("SEVEN", "FAMI", "HILIFE", "SELF_SEVEN", "SELF_FAMI", "SELF_HILIFE")


def _expected_fee(deliver_way):
    """直接從露天原始資料算運費，不使用 app 的解析程式。"""
    fees = {
        method: fee for method, fee in deliver_way.items()
        if method not in ("SELF", "ISLAND") and not isinstance(fee, dict)
    }
    store = [fee for method, fee in fees.items() if method.startswith(STORE_PREFIXES)]
    return min(store or fees.values(), default=None)


@pytest.mark.integration
async def test_fee_matches_ruten_for_30_sellers(tmp_path):
    cart = tmp_path / "cart.json"
    cart.write_text(json.dumps({"shopping_cart": [
        {"card_name_zh": "幻銃士", "target_card_numbers": [KEYWORD]},
    ]}), encoding="utf-8")
    raw_csv = tmp_path / "raw.csv"
    await RutenScraper().run(str(cart), str(raw_csv))
    products = pd.read_csv(
        raw_csv, dtype={"product_id": str, "seller_id": str}, keep_default_na=False
    ).to_dict("records")

    by_seller = {}
    for product in products:
        if product["stock_qty"] > 0 and product["shipping_methods"] not in ("", "{}"):
            by_seller.setdefault(product["seller_id"], product)
    sample = list(by_seller.values())[:SELLERS]
    assert len(sample) == SELLERS, f"只找到 {len(sample)} 個賣家"

    raw = {}
    async with httpx.AsyncClient(timeout=15.0) as client:
        for start in range(0, SELLERS, 20):
            ids = [p["product_id"].split("_")[0] for p in sample[start:start + 20]]
            response = await client.get(
                f"{RUTEN_ITEMS_API_BASE_URL}/items/v2/list",
                params={"gno": ",".join(ids), "level": "detail"},
            )
            response.raise_for_status()
            raw.update({str(item["id"]): item["deliver_way"] for item in response.json()["data"]})

    mismatches = []
    for product in sample:
        market = tmp_path / "market.csv"
        RutenScraper()._save_data([{**product, "search_card_name": "A"}], str(market))
        # 預設運費給一個不可能的數字，確認用的是實際運費
        listings = PurchaseOptimizer()._load_market_data({"A": 1}, str(market))
        result = PurchaseOptimizer()._solve(
            listings, {"A": 1}, 9999, 0, str(tmp_path / "a.log"), str(tmp_path / "a.json")
        )
        actual = result["summary"]["total_shipping_cost"]
        expected = _expected_fee(raw[product["product_id"].split("_")[0]])
        if actual != expected:
            mismatches.append((product["product_id"], actual, expected))
    assert not mismatches
