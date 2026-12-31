"""
tests/unit/test_calculator_brute_force.py - 用窮舉法驗證「最便宜的組合」

驗收標準：1,000 份隨機的小型購物清單，總價要和窮舉法全部相同。
窮舉法刻意不使用 calculator_service 或 shipping 的任何程式，避免兩邊一起錯。
"""
import itertools
import random

import pytest

from app.services.calculator_service import PurchaseOptimizer

STORE = {"SEVEN", "FAMI"}
METHODS = ["SEVEN", "FAMI", "POST", "HOUSE"]
FEES = [0, 40, 45, 60, 65, 100]
DEFAULT_FEE = 60
CARTS_PER_BATCH = 100


def _random_cart(rng):
    cards = "ABC"[:rng.randint(2, 3)]
    sellers = ["s1", "s2", "s3"][:rng.randint(2, 3)]
    listings = []
    for card in cards:
        # 同一個賣家可能有兩件同樣的卡，所以賣家可以重複
        for seller in rng.choices(sellers, k=rng.randint(2, 3)):
            methods = {}  # 空的代表運費未知
            if rng.random() > 0.1:
                methods = {m: rng.choice(FEES) for m in rng.sample(METHODS, rng.randint(1, 3))}
            listings.append({
                "search_card_name": card, "seller_id": seller,
                "price": rng.randint(1, 80), "stock_qty": rng.choice([1, 2, 2, 999]),
                "shipping_methods": methods,
                "product_id": str(len(listings)), "product_name": card,
            })
    needed = {card: rng.randint(1, 3) for card in cards}
    return listings, needed, rng.choice([0, 0, 50])


def _cheapest_shipping(items, seller_methods):
    """試過「每件商品各用哪種方式寄」的所有分法；同一種方式合併成一個包裹，收最高的單品運費。"""
    choices = [
        item["shipping_methods"] or dict.fromkeys(seller_methods or ["?"], DEFAULT_FEE)
        for item in items
    ]
    best = None
    for assignment in itertools.product(*choices):
        parcels = {}
        for fees, method in zip(choices, assignment):
            parcels.setdefault(method, []).append(fees)
        costs = {m: max(fees[m] for fees in parcel) for m, parcel in parcels.items()}
        # 超商優先：郵寄、宅配的包裹，要能順便裝下某件「買了但不能寄超商」的商品才可以用
        if any(
            method not in STORE and not any(
                method in fees and fees[method] <= cost
                for fees in choices if not STORE & fees.keys()
            )
            for method, cost in costs.items()
        ):
            continue
        cost = sum(costs.values())
        best = cost if best is None else min(best, cost)
    return best


def _brute_force(listings, needed, min_purchase):
    """回傳 (最多能買到幾張, 買到這麼多張的最低總價)。"""
    in_stock = {
        card: sum(item["stock_qty"] for item in listings if item["search_card_name"] == card)
        for card in needed
    }
    most = {card: min(amount, in_stock[card]) for card, amount in needed.items()}
    # 先看能不能把有庫存的全部買齊；最低消費讓清單買不齊時，才列出少買幾張的所有買法
    return _cheapest_order(listings, most, min_purchase, allow_fewer=False) or (
        _cheapest_order(listings, most, min_purchase, allow_fewer=True)
    )


def _cheapest_order(listings, needed, min_purchase, allow_fewer):
    """列出所有買法，張數多的優先，張數相同時取總價最低的；都不符合條件時回傳 None。"""
    seller_methods = {}
    for item in listings:
        seller_methods.setdefault(item["seller_id"], set()).update(item["shipping_methods"])

    ways_per_card = []
    for card, amount in needed.items():
        indices = [i for i, item in enumerate(listings) if item["search_card_name"] == card]
        ranges = [range(min(listings[i]["stock_qty"], amount) + 1) for i in indices]
        ways_per_card.append([
            {i: n for i, n in zip(indices, counts) if n}
            for counts in itertools.product(*ranges)
            if sum(counts) == amount or (allow_fewer and sum(counts) < amount)
        ])

    seller_cost = {}  # 同一個賣家買同樣的東西只算一次
    best = None
    for ways in itertools.product(*ways_per_card):
        orders = {}
        for i, n in (pair for way in ways for pair in way.items()):
            orders.setdefault(listings[i]["seller_id"], []).append((i, n))
        total = 0
        for seller, order in orders.items():
            key = tuple(order)
            if key not in seller_cost:
                subtotal = sum(listings[i]["price"] * n for i, n in order)
                seller_cost[key] = None if subtotal < min_purchase else subtotal + (
                    _cheapest_shipping([listings[i] for i, _ in order], seller_methods[seller])
                )
            if seller_cost[key] is None:
                break
            total += seller_cost[key]
        else:
            count = sum(n for way in ways for n in way.values())
            if best is None or (-count, total) < (-best[0], best[1]):
                best = (count, total)
    return best


def _assert_plan_is_valid(result, listings, needed):
    """總價相同還不夠，買的東西也要真的符合清單，而且加總無誤。"""
    bought = dict.fromkeys(needed, 0)
    items_cost = 0
    for seller, order in result["sellers"].items():
        for item in order["items"]:
            listing = listings[int(item["product_id"])]
            assert listing["seller_id"] == seller
            assert item["buy_qty"] <= listing["stock_qty"]
            bought[item["search_card_name"]] += item["buy_qty"]
            items_cost += item["buy_qty"] * listing["price"]
    missing = {card["card_name_zh"]: card["missing"] for card in result["missing_cards"]}
    assert {card: n + missing.get(card, 0) for card, n in bought.items()} == needed
    for card in result["missing_cards"]:
        in_stock = sum(
            item["stock_qty"] for item in listings if item["search_card_name"] == card["card_name_zh"]
        )
        assert card["out_of_stock"] == max(0, card["required"] - in_stock)
        assert card["missing"] == card["out_of_stock"] + card["below_min_purchase"]
    shipping = sum(order["shipping_cost"] for order in result["sellers"].values())
    assert result["summary"]["grand_total"] == items_cost + shipping


@pytest.mark.parametrize("seed", range(10))
def test_total_matches_brute_force(seed, tmp_dir):
    rng = random.Random(seed)
    complete = 0
    for n in range(CARTS_PER_BATCH):
        listings, needed, min_purchase = _random_cart(rng)
        result = PurchaseOptimizer()._solve(
            listings, needed, DEFAULT_FEE, min_purchase,
            str(tmp_dir / "a.log"), str(tmp_dir / "a.json"),
        )
        missing = sum(card["missing"] for card in result["missing_cards"])
        actual = (sum(needed.values()) - missing, result["summary"]["grand_total"])
        cart = f"seed={seed} 第 {n} 份: {needed=} {min_purchase=} {listings=}"
        assert actual == _brute_force(listings, needed, min_purchase), cart
        _assert_plan_is_valid(result, listings, needed)
        complete += not missing
    # 大部分清單要真的買得齊，但也要有買不齊的
    assert CARTS_PER_BATCH * 0.7 <= complete < CARTS_PER_BATCH
