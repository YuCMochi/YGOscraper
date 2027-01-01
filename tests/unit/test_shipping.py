"""tests/unit/test_shipping.py - 寄送方式解析與實際運費計算"""
import csv
import json

import pytest

from app.services.calculator_service import PurchaseOptimizer
from app.services.shipping import describe_methods, parse_deliver_way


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


@pytest.mark.parametrize("fee", ["60", {"fee": 60}, None, True])
def test_domestic_fee_that_is_not_a_number_is_an_error(fee):
    with pytest.raises(TypeError):
        parse_deliver_way({"SEVEN": fee})


def test_store_pickup_preferred_over_cheaper_post(solve):
    result = solve([_listing("A", "s", 10, {"POST": 40, "SEVEN": 60})], {"A": 1})
    assert result["sellers"]["s"]["shipping_method"] == "7-11"
    assert result["summary"]["total_shipping_cost"] == 60


def test_store_item_joins_post_parcel_when_cheaper(optimize):
    """B 只能郵寄時，A 可以一起郵寄，不必分成超商和郵寄兩個包裹"""
    result = optimize(
        [_listing("A", "s", 10, {"POST": 65, "SEVEN": 60}), _listing("B", "s", 10, {"POST": 80})],
        {"A": 1, "B": 1},
    )
    assert result["sellers"]["s"]["shipping_method"] == "郵寄"
    assert result["summary"]["total_shipping_cost"] == 80


def test_two_parcels_kept_when_combined_post_costs_more(optimize):
    result = optimize(
        [_listing("A", "s", 10, {"POST": 200, "SEVEN": 60}), _listing("B", "s", 10, {"POST": 80})],
        {"A": 1, "B": 1},
    )
    assert result["summary"]["total_shipping_cost"] == 140


def test_free_methods_are_not_listed_twice(solve):
    result = solve(
        [_listing("A", "s", 10, {"SEVEN": 0}), _listing("A", "s", 99, {"FAMI": 0})], {"A": 1}
    )
    assert result["sellers"]["s"]["shipping_method"] == "7-11"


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


@pytest.fixture
def optimize(tmp_dir):
    """從購物車和 CSV 檔案開始，跑完整的計算流程"""
    def _run(listings, needed, cart_settings=None, global_settings=None):
        cart = tmp_dir / "cart.json"
        cart.write_text(json.dumps({
            "shopping_cart": [
                {"card_name_zh": name, "required_amount": n} for name, n in needed.items()
            ],
            "global_settings": {"default_shipping_cost": 60, **(global_settings or {})},
            "cart_settings": cart_settings or {},
        }), encoding="utf-8")
        market = tmp_dir / "m.csv"
        rows = [
            {**item, "post_time": "", "image_url": "",
             "shipping_methods": json.dumps(item["shipping_methods"]) if item["shipping_methods"] else ""}
            for item in listings
        ]
        with open(market, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        return PurchaseOptimizer().optimize(
            str(cart), str(market), str(tmp_dir / "o.log"), str(tmp_dir / "o.json")
        )
    return _run


@pytest.mark.parametrize("override, expected", [(None, 45), (0, 0), (90, 90)])
def test_optimize_reads_methods_and_project_override(optimize, override, expected):
    result = optimize(
        [_listing("A", "s", 10, {"SEVEN": 45, "POST": 30}), _listing("A", "s2", 1000)],
        {"A": 1}, {"shipping_cost": override},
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


@pytest.mark.parametrize("accepted, method, total", [
    (["store", "post", "home"], "7-11", 70),
    (["post", "home"], "郵寄", 50),
    (["home"], "宅配", 510),
])
def test_only_accepted_methods_are_used(optimize, accepted, method, total):
    listings = [
        _listing("A", "s1", 10, {"SEVEN": 60, "POST": 40}),
        _listing("A", "s2", 400, {"SEVEN": 60, "HOUSE": 110}),
    ]
    for settings in ({"cart_settings": {"accepted_shipping": accepted}},
                     {"global_settings": {"accepted_shipping": accepted}}):
        result = optimize(listings, {"A": 1}, **settings)
        (seller,) = result["sellers"].values()
        assert (seller["shipping_method"], result["summary"]["grand_total"]) == (method, total)


def test_project_choice_overrides_global(optimize):
    result = optimize(
        [_listing("A", "s", 10, {"SEVEN": 60, "POST": 40})], {"A": 1},
        cart_settings={"accepted_shipping": ["post"]}, global_settings={"accepted_shipping": ["store"]},
    )
    assert result["summary"]["total_shipping_cost"] == 40


def test_unsupported_seller_is_excluded_even_with_fixed_fee(optimize):
    """固定運費只改金額，不代表賣家變成支援那種取貨方式"""
    result = optimize(
        [_listing("A", "post_only", 10, {"POST": 40}), _listing("A", "store", 50, {"FAMI": 60})],
        {"A": 1}, {"accepted_shipping": ["store"], "shipping_cost": 30},
    )
    assert list(result["sellers"]) == ["store"]
    assert result["summary"]["grand_total"] == 80


def test_card_is_missing_when_no_seller_supports_method(optimize):
    result = optimize(
        [_listing("A", "s1", 10, {"POST": 40}), _listing("B", "s2", 10, {"FAMI": 60})],
        {"A": 1, "B": 1}, {"accepted_shipping": ["store"]},
    )
    assert [card["card_name_zh"] for card in result["missing_cards"]] == ["A"]
    assert result["summary"]["grand_total"] == 70


@pytest.mark.parametrize("method, accepted, label", [
    ("POST_IBOX", "post", "i郵箱"),
    ("R_POSTCOD", "post", "郵局貨到付款"),
    ("MAPLE", "home", "便利帶"),
    ("SELF_FAMI_COD", "store", "全家取貨付款"),
])
def test_methods_are_grouped_and_named(optimize, method, accepted, label):
    listings = [_listing("A", "s", 10, {method: 60})]
    result = optimize(listings, {"A": 1}, {"accepted_shipping": [accepted]})
    assert result["sellers"]["s"]["shipping_method"] == label
    others = [group for group in ("store", "post", "home") if group != accepted]
    assert optimize(listings, {"A": 1}, {"accepted_shipping": others})["missing_cards"]


@pytest.mark.parametrize("methods, cart_settings, estimated", [
    (None, {"accepted_shipping": ["post"]}, True),  # 抓不到運費：照樣列入，但要提醒
    ({"POST": 60}, {"accepted_shipping": ["post"]}, False),
    (None, {"shipping_cost": 60}, False),  # 使用者自己填的金額不是估計值
])
def test_unknown_shipping_is_kept_and_marked(optimize, methods, cart_settings, estimated):
    result = optimize([_listing("A", "s", 10, methods)], {"A": 1}, cart_settings)
    assert result["summary"]["grand_total"] == 70
    assert result["sellers"]["s"]["shipping_estimated"] is estimated
