"""tests/api/test_recalculate.py - 確認或排除商品後，不重新搜尋就重新計算"""
import asyncio
import csv
import json

import pytest

from app.services import run_service
from tests.api.test_site_failures import client, sites  # noqa: F401

NAME = "三眼怪"
NUMBER = "SD39-JP020"
TARGETS = [{"card_number": NUMBER, "rarity_id": "1", "pack_name": "", "art": ""}]
CONFIRMED = {"product_id": "unclear", "card_name_zh": NAME, "product_name": f"{NUMBER} 三眼怪",
             "target_card_numbers": TARGETS}


def _set_listings(sites, tmp_dir):  # noqa: F811
    """同一張卡有三件商品：20 元沒寫罕貴度，30 和 50 元的寫明是普卡"""
    listings = {"unclear": (f"{NUMBER} 三眼怪", 20), "cheap": (f"{NUMBER} 三眼怪 普卡", 30),
                "other": (f"{NUMBER} 三眼怪 普卡", 50)}

    def search(data):
        return {"TotalRows": 3, "Rows": [{"Id": i} for i in listings]}

    def products(data):
        return [{"ProdId": i, "ProdName": title, "SellerId": f"seller-{i}", "PriceRange": [price, price],
                 "StockQty": 5, "SoldQty": 0, "SpecActive": "N"} for i, (title, price) in listings.items()]

    sites.failures = [("/search/", search), ("/prod/", products)]
    # Konami 說這張卡有兩種罕貴度，標題沒寫的就無法判斷
    versions = [{"card_number": NUMBER, "rarity_id": rarity, "pack_name": ""} for rarity in ("1", "5")]
    (tmp_dir / "cache").mkdir()
    (tmp_dir / "cache" / "1.json").write_text(
        json.dumps({"fetched_at": "2026-01-01T00:00:00+00:00", "card_numbers": versions}), encoding="utf-8")


async def _save_cart(client, numbers=TARGETS, amount=1, **cart_settings):  # noqa: F811
    cart = {"shopping_cart": [{"card_name_zh": NAME, "cid": 1, "required_amount": amount,
                               "target_card_numbers": numbers}],
            "cart_settings": cart_settings}
    assert (await client.post("/api/projects/a/cart", json=cart)).status_code == 200


async def _calculate(client, path="recalculate"):  # noqa: F811
    assert (await client.post(f"/api/projects/a/{path}")).status_code == 202
    await asyncio.wait_for(run_service.get("a").task, 15)
    run = (await client.get("/api/projects/a/run")).json()
    results = (await client.get("/api/projects/a/results")).json()
    return run, results


def _bought(results):
    return [item["product_id"] for seller in results["plan"] for item in seller["items"]]


async def _decisions(client):  # noqa: F811
    listings = (await client.get("/api/projects/a/listings")).json()
    return {listing["product_id"]: listing["decision"] for listing in listings}


async def test_decisions_change_the_plan_without_searching(client, sites, tmp_dir):  # noqa: F811
    _set_listings(sites, tmp_dir)
    await _save_cart(client)
    _, results = await _calculate(client, "run")
    assert _bought(results) == ["cheap"]
    [listing] = (await client.get("/api/projects/a/listings")).json()
    assert (listing["product_id"], listing["price"], listing["can_confirm"]) == ("unclear", 20, True)
    assert listing["reason"]

    searched_at, sent = results["searched_at"], len(sites.requests)
    await _save_cart(client, confirmed_listings=[CONFIRMED])
    _, results = await _calculate(client)
    assert _bought(results) == ["unclear"]
    assert await _decisions(client) == {"unclear": "confirmed"}

    await _save_cart(client, exclude_products=["unclear", "cheap"])
    _, results = await _calculate(client)
    assert _bought(results) == ["other"]
    assert await _decisions(client) == {"unclear": "excluded", "cheap": "excluded"}

    await _save_cart(client, exclude_seller=["seller-cheap"])
    _, results = await _calculate(client)
    assert _bought(results) == ["other"]

    # 復原後回到原本的結果，搜尋時間也還是當初那一次
    await _save_cart(client)
    _, results = await _calculate(client)
    assert _bought(results) == ["cheap"]
    assert results["searched_at"] == searched_at
    assert len(sites.requests) == sent


async def test_confirmation_expires_when_title_or_targets_change(client, sites, tmp_dir):  # noqa: F811
    _set_listings(sites, tmp_dir)
    await _save_cart(client)
    await _calculate(client, "run")
    for changed in ({"product_name": "以前的標題"},
                    {"target_card_numbers": [{**TARGETS[0], "rarity_id": "5"}]}):
        await _save_cart(client, confirmed_listings=[{**CONFIRMED, **changed}])
        _, results = await _calculate(client)
        assert _bought(results) == ["cheap"]


def _edit_searched(tmp_dir, product_id, **changes):
    """改掉上次搜尋到的一件商品，並讓它查不到是不是露天心選，其他商品都是"""
    path = tmp_dir / "a" / "ruten_data.csv"
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            is_target = row["product_id"] == product_id
            row["is_choice_seller"] = "" if is_target else "True"
            writer.writerow({**row, **(changes if is_target else {})})


@pytest.mark.parametrize("changes, settings", [
    ({"alt_price": "True"}, {}),
    ({}, {"choice_sellers_only": True}),
])
async def test_confirmation_does_not_override_other_problems(client, sites, tmp_dir, changes, settings):  # noqa: F811
    """確認只代表是這張卡，不代表知道價格，也不代表是露天心選賣家"""
    _set_listings(sites, tmp_dir)
    await _save_cart(client)
    await _calculate(client, "run")
    _edit_searched(tmp_dir, "unclear", **changes)
    await _save_cart(client, confirmed_listings=[CONFIRMED], **settings)
    _, results = await _calculate(client)
    assert _bought(results) == ["cheap"]
    [listing] = (await client.get("/api/projects/a/listings")).json()
    assert (listing["decision"], listing["can_confirm"]) == ("", False)


async def test_new_card_number_must_be_searched_first(client, sites, tmp_dir):  # noqa: F811
    """沒搜尋過的卡號不能當成缺貨，上一次的結果要留著"""
    _set_listings(sites, tmp_dir)
    await _save_cart(client)
    _, before = await _calculate(client, "run")
    await _save_cart(client, [*TARGETS, "NEW-JP001"])
    run, results = await _calculate(client)
    assert run["status"] == "failed" and NAME in run["error"]
    assert _bought(results) == _bought(before)


async def test_result_from_older_version_asks_to_search_again(client, sites, tmp_dir):  # noqa: F811
    run, results = await _calculate(client, "run")
    assert run["status"] == "completed"
    (tmp_dir / "a" / run_service.SEARCH_FILENAME).unlink()
    run, _ = await _calculate(client)
    assert run["status"] == "failed" and "執行爬蟲" in run["error"]


async def test_failed_search_is_still_reported_after_recalculating(client, sites):  # noqa: F811
    sites.failures = [("q=SD33-JP017", 500)]
    _, before = await _calculate(client, "run")
    assert before["problems"]
    sites.failures = []
    _, after = await _calculate(client)
    assert after["problems"] == before["problems"]
    assert after["missing_cards"] == before["missing_cards"]
    assert after["missing_cards"][0]["search_failed"]


async def test_listings_before_first_run(client):  # noqa: F811
    assert (await client.get("/api/projects/a/listings")).json() == []


async def test_removed_card_needs_no_decision(client, sites, tmp_dir):  # noqa: F811
    _set_listings(sites, tmp_dir)
    await _save_cart(client)
    await _calculate(client, "run")
    assert await _decisions(client) == {"unclear": ""}
    cart = {"shopping_cart": []}
    assert (await client.post("/api/projects/a/cart", json=cart)).status_code == 200
    run, results = await _calculate(client)
    assert (run["status"], results["total_cost"]) == ("completed", 0)
    assert await _decisions(client) == {}
