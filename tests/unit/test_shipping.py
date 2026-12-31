"""tests/unit/test_shipping.py - 寄送方式解析與實際運費計算"""
import csv
import json

import pytest

from app.services.calculator_service import PurchaseOptimizer
from app.services.shipping import describe_methods, parse_deliver_way, prefer_store_pickup


def _listing(card, seller, price, methods=None, stock=5):
    return {
        "search_card_name": card, "seller_id": seller, "price": price,
        "stock_qty": stock, "shipping_methods": methods,
        "product_id": f"{seller}-{card}", "product_name": card,
    }


@pytest.fixture
def solve(tmp_dir):
    def _run(data, needed, fee=60, min_purchase=0):
        return PurchaseOptimizer()._solve(
            data, needed, fee, min_purchase, str(tmp_dir / "a.log"), str(tmp_dir / "a.json")
        )
    return _run


def test_parse_skips_pickup_island_and_overseas():
    assert parse_deliver_way({
        "SEVEN": 66, "SELF": 0, "ISLAND": 100,
        "Standard International Shipping": {"cost": 209},
    }) == {"SEVEN": 66}
    assert parse_deliver_way({"SELF": 0}) == {}


def test_store_pickup_preferred_over_cheaper_post():
    assert prefer_store_pickup({"POST": 40, "SEVEN": 60}) == {"SEVEN": 60}
    assert prefer_store_pickup({"POST": 40, "HOUSE": 120}) == {"POST": 40, "HOUSE": 120}


def test_describe_methods_merges_same_store():
    assert describe_methods({"SEVEN", "SEVEN_COD", "FAMI_COD"}) == "7-11、全家取貨付款"
    assert describe_methods({""}) == ""


def test_real_shipping_changes_best_seller(solve):
    """單價較低但運費貴的賣家不該被選"""
    result = solve(
        [_listing("A", "s1", 10, {"HOUSE": 150}), _listing("A", "s2", 50, {"SEVEN": 60})],
        {"A": 1},
    )
    assert list(result["sellers"]) == ["s2"]
    assert result["sellers"]["s2"]["shipping_cost"] == 60
    assert result["sellers"]["s2"]["shipping_method"] == "7-11"
    assert result["summary"]["grand_total"] == 110


def test_combined_order_uses_highest_fee_of_one_method(solve):
    """合併運費 = 同一寄送方式中單品最高的運費；A 最便宜的 POST 不適用於 B"""
    result = solve(
        [_listing("A", "s", 10, {"POST": 40, "SEVEN": 60}), _listing("B", "s", 10, {"SEVEN": 70})],
        {"A": 1, "B": 1},
    )
    assert result["summary"]["total_shipping_cost"] == 70


def test_only_bought_items_affect_fee(solve):
    result = solve(
        [_listing("A", "s", 10, {"SEVEN": 60}), _listing("A", "s", 5, {"SEVEN": 100})], {"A": 1}
    )
    assert result["summary"]["grand_total"] == 70


def test_no_common_method_needs_two_parcels(solve):
    result = solve(
        [_listing("A", "s", 10, {"POST": 40}), _listing("B", "s", 10, {"SEVEN": 60})],
        {"A": 1, "B": 1},
    )
    assert result["summary"]["total_shipping_cost"] == 100
    assert result["sellers"]["s"]["shipping_method"] == "7-11 + 郵寄" or \
        result["sellers"]["s"]["shipping_method"] == "郵寄 + 7-11"


def test_unknown_shipping_uses_default(solve):
    result = solve([_listing("A", "s", 10)], {"A": 1}, fee=65)
    assert result["summary"]["total_shipping_cost"] == 65
    # 同賣家其他商品運費已知時，未知的可併入同一包裹
    result = solve(
        [_listing("A", "s", 10), _listing("B", "s", 10, {"SEVEN": 80})], {"A": 1, "B": 1}
    )
    assert result["summary"]["total_shipping_cost"] == 80


def test_min_purchase_still_applies(solve):
    result = solve(
        [_listing("A", "s1", 50, {"SEVEN": 40}), _listing("A", "s2", 150, {"SEVEN": 60})],
        {"A": 1}, min_purchase=100,
    )
    assert list(result["sellers"]) == ["s2"]


@pytest.mark.parametrize("override, expected", [(None, 45), (0, 0), (90, 90)])
def test_optimize_reads_methods_and_project_override(tmp_dir, override, expected):
    cart = tmp_dir / "cart.json"
    cart.write_text(json.dumps({
        "shopping_cart": [{"card_name_zh": "A", "required_amount": 1}],
        "global_settings": {"default_shipping_cost": 60},
        "cart_settings": {"shipping_cost": override},
    }), encoding="utf-8")
    market = tmp_dir / "m.csv"
    row = {**_listing("A", "s", 10, json.dumps({"SEVEN": 45, "POST": 30})), "post_time": "", "image_url": ""}
    unknown = {**row, "seller_id": "s2", "price": 1000, "shipping_methods": ""}
    with open(market, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row)
        writer.writeheader()
        writer.writerows([row, unknown])
    result = PurchaseOptimizer().optimize(
        str(cart), str(market), str(tmp_dir / "o.log"), str(tmp_dir / "o.json")
    )
    assert result["summary"]["total_shipping_cost"] == expected


def test_two_parcels_do_not_double_stock(solve):
    """同賣家選兩個寄送方案時，購買量仍不能超過庫存"""
    cheap = _listing("A", "s1", 10, {"SEVEN": 40}, stock=1)
    result = solve(
        [cheap, _listing("B", "s1", 10, {"SEVEN": 45}, stock=1),
         _listing("A", "s2", 200, {"SEVEN": 60}, stock=9)],
        {"A": 2, "B": 1},
    )
    bought = {i["product_id"]: i["buy_qty"] for s in result["sellers"].values() for i in s["items"]}
    assert bought == {"s1-A": 1, "s1-B": 1, "s2-A": 1}
    assert result["summary"]["grand_total"] == 10 + 10 + 200 + 45 + 60
