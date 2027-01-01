"""tests/unit/test_ruten_scraper.py - 露天商品資料解析（資料取自 2026-12-31 實際回應）"""
import asyncio
import csv
import json
import time

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.services import ruten_scraper
from app.services.ruten_scraper import RutenBlockedError, RutenScraper


@pytest.fixture
def scraper():
    return RutenScraper()


def _prod(**kw):
    return {"ProdId": "1", "ProdName": "DABL-JP035", "SellerId": "s", "PriceRange": [5, 5],
            "StockQty": 189, "SoldQty": 186, "SpecActive": "N", "ShippingCost": 56, **kw}


def test_stock_fallback_subtracts_sold_only_without_options(scraper):
    assert scraper._extract_product_data(_prod())["stock_qty"] == 3
    with_options = _prod(StockQty=6, SoldQty=20, SpecActive="R")
    assert scraper._extract_product_data(with_options)["stock_qty"] == 6


def test_detail_overrides_stock_and_shipping(scraper):
    product = scraper._extract_product_data(_prod(StockQty=6, SoldQty=20))
    scraper._apply_item_detail(
        product, {"num": 6, "available": True, "deliver_way": {"SEVEN": 66, "POST": 40, "SELF": 0}}
    )
    assert product["stock_qty"] == 6
    assert product["shipping_cost"] == 40
    assert json.loads(product["shipping_methods"]) == {"SEVEN": 66, "POST": 40}


def test_seller_info_is_kept_for_every_option(scraper):
    parent = scraper._extract_product_data(_prod())
    assert parent["is_choice_seller"] == ""  # 還沒查到詳情前是未知，不是「不是心選」
    detail = {"num": 1, "available": True, "user": "test-card", "store_name": "測試卡舖", "is_ruten_choice_seller": False,
              "spec_info": {"specs": {"a": {"parent_id": "0", "spec_name": "金亮", "spec_num": 1,
                                            "spec_price": 5, "spec_status": "Y", "childs": []}}}}
    scraper._apply_item_detail(parent, detail)
    (option,) = scraper._expand_variants(parent, detail)
    for row in (parent, option):
        assert (row["store_name"], row["seller_account"], row["is_choice_seller"]) == (
            "測試卡舖", "test-card", False)


def test_unavailable_item_has_no_stock(scraper):
    product = scraper._extract_product_data(_prod())
    scraper._apply_item_detail(product, {"num": 5, "available": False})
    assert product["stock_qty"] == 0
    assert product["shipping_methods"] == ""


def test_price_below_one_dollar_is_not_free(scraper):
    parent = scraper._extract_product_data(_prod(PriceRange=[0.99, 0.99]))
    (option,) = scraper._expand_variants(parent, {"spec_info": {"specs": {
        "a": {"parent_id": "0", "spec_name": "金亮", "spec_num": 1,
              "spec_price": 0.99, "spec_status": "Y", "childs": []}}}})
    assert parent["price"] == option["price"] == 1


def test_two_level_options_expand_only_leaves(scraper):
    parent = scraper._extract_product_data(_prod())
    def spec(parent_id, name, num, price, childs):
        return {"parent_id": parent_id, "spec_name": name, "spec_num": num,
                "spec_price": price, "spec_status": "Y", "childs": childs}
    variants = scraper._expand_variants(parent, {"spec_info": {"specs": {
        "a": spec("0", "卡套", 0, 66, {"b": []}),
        "b": spec("a", "5 張一組", 6, 66, []),
    }}})
    assert [(v["product_id"], v["option_name"], v["stock_qty"]) for v in variants] == [
        ("1_b", "卡套 5 張一組", 6)
    ]
    assert scraper._expand_variants(parent, {"spec_info": []}) == []


@pytest.fixture
def fake_ruten(scraper, monkeypatch):
    """假的露天。products 是 {卡號: 搜尋到的商品}，requests 記錄收到的請求"""
    class Fake:
        def ids(self, level):
            return sorted(i for kind, ids in self.requests if kind == level for i in ids)

    fake = Fake()
    fake.products, fake.requests = {}, []

    async def get_json(session, url, params):
        if "/search/" in url:
            fake.requests.append(("search", [params["q"]]))
            return {"Rows": [{"Id": p["ProdId"]} for p in fake.products[params["q"]]]}
        if "/prod/" in url:
            ids = params["id"].split(",")
            products = {p["ProdId"]: p for found in fake.products.values() for p in found}
            return [products[i] for i in ids]
        ids = params["gno"].split(",")
        fake.requests.append((params["level"], ids))
        return {"data": [{"id": i, "num": 7, "available": True, "deliver_way": {"SEVEN": 60},
                          "spec_info": []}
                         for i in ids]}

    monkeypatch.setattr(scraper, "_get_json", get_json)
    return fake


async def _run(scraper, tmp_path, cart, **kwargs):
    path = tmp_path / "cart.json"
    path.write_text(json.dumps({"shopping_cart": [
        {"card_name_zh": name, "target_card_numbers": numbers} for name, numbers in cart
    ]}), encoding="utf-8")
    await scraper.run(str(path), str(tmp_path / "out" / "raw.csv"), **kwargs)
    with open(tmp_path / "out" / "raw.csv", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


async def test_same_card_number_is_searched_once(scraper, fake_ruten, tmp_path):
    """同卡號只差罕貴度時只搜尋一次，結果不重複；兩張卡共用卡號時兩張都要有結果"""
    fake_ruten.products = {
        number: [_prod(ProdId=f"p{number}", ProdName=number)]
        for number in ("AAAA-JP001", "AAAA-JP002")
    }
    rows = await _run(scraper, tmp_path, [
        ("A", [{"card_number": "AAAA-JP001", "rarity_id": "1"},
               {"card_number": "AAAA-JP001", "rarity_id": "5"}, "AAAA-JP002"]),
        ("A", ["AAAA-JP001"]),
        ("B", ["AAAA-JP002"]),
    ])

    assert fake_ruten.ids("search") == ["AAAA-JP001", "AAAA-JP002"]
    assert [(row["search_card_name"], row["product_id"]) for row in rows] == [
        ("A", "pAAAA-JP001"), ("A", "pAAAA-JP002"), ("B", "pAAAA-JP002")
    ]


async def test_details_are_only_fetched_when_needed(scraper, fake_ruten, tmp_path):
    """標題確定不符的不查；有選項的一定查，因為卡號可能只寫在選項裡；同一件商品只查一次"""
    hit = _prod(ProdId="hit", ProdName="DABL-JP035 普卡")
    fake_ruten.products = {
        "DABL-JP035": [
            hit,
            _prod(ProdId="other", ProdName="DABL-JP036 普卡 搜:青眼白龍"),
            _prod(ProdId="mentioned", ProdName="DABL-JP036 搜:DABL-JP035"),
            _prod(ProdId="options", ProdName="DABL-JP036 單卡", SpecActive="R"),
        ],
        "DABL-JP037": [hit],
    }
    progress = []
    rows = await _run(scraper, tmp_path, [("A", ["DABL-JP035", "DABL-JP037"])],
                      on_progress=lambda *args: progress.append(args))

    assert fake_ruten.ids("simple") == ["hit", "mentioned"]
    assert fake_ruten.ids("detail") == ["options"]
    # 沒查詳情的商品仍然保留，由後面的清洗決定
    stock = {row["product_id"]: row["stock_qty"] for row in rows}
    assert stock == {"hit": "7", "other": "3", "mentioned": "7", "options": "7"}
    assert [p for p in progress if p[0] == "search"] == [("search", n, 2) for n in range(3)]
    assert progress[-1] == ("details", 3, 3)


@pytest.fixture
async def server(monkeypatch):
    """真的會回應的本機伺服器。replies 依序是每次的 (狀態碼, 標頭)，用完後都回 200"""
    monkeypatch.setattr(ruten_scraper, "DEFAULT_RETRY_DELAY", 0)
    monkeypatch.setattr(ruten_scraper, "SEARCH_INTERVAL", 0)

    class State:
        replies = []
        times = []
        active = most_active = 0

    async def handle(request):
        State.times.append(time.monotonic())
        State.active += 1
        State.most_active = max(State.most_active, State.active)
        await asyncio.sleep(0.02)
        State.active -= 1
        status, headers = State.replies.pop(0) if State.replies else (200, {})
        return web.json_response({"ok": True}, status=status, headers=headers)

    State.replies, State.times = [], []
    app = web.Application()
    app.router.add_get("/", handle)
    async with TestServer(app) as test_server:
        State.url = str(test_server.make_url("/"))
        yield State


async def test_blocked_by_ruten_stops_without_retry(scraper, server):
    server.replies = [(403, {})] * 3
    async with aiohttp.ClientSession() as session:
        with pytest.raises(RutenBlockedError):
            await scraper._get_json(session, server.url, {})
    assert len(server.times) == 1


async def test_throttling_pauses_all_requests(scraper, server):
    """露天要求等 1 秒時，之後的所有請求都要等"""
    server.replies = [(429, {"Retry-After": "1"})]
    async with aiohttp.ClientSession() as session:
        assert await scraper._get_json(session, server.url, {}) == {"ok": True}
        assert server.times[1] - server.times[0] >= 1

        server.times.clear()
        server.replies = [(429, {"Retry-After": "1"})]
        first = asyncio.create_task(scraper._get_json(session, server.url, {}))
        await asyncio.sleep(0.2)
        await asyncio.gather(first, scraper._get_json(session, server.url, {}))
    assert all(t - server.times[0] >= 1 for t in server.times[1:])


async def test_long_throttling_stops_immediately(scraper, server):
    """露天要求等一小時時不能照等，畫面會像卡住"""
    server.replies = [(429, {"Retry-After": "3600"})]
    async with aiohttp.ClientSession() as session:
        with pytest.raises(RutenBlockedError, match="60 分鐘"):
            await asyncio.wait_for(scraper._get_json(session, server.url, {}), 5)
    assert len(server.times) == 1


async def test_short_throttling_is_visible(scraper, server):
    server.replies = [(429, {"Retry-After": "1"})]
    async with aiohttp.ClientSession() as session:
        request = asyncio.create_task(scraper._get_json(session, server.url, {}))
        assert scraper.wait_seconds == 0
        await asyncio.sleep(0.3)
        assert scraper.wait_seconds == 1
        await request
    assert scraper.wait_seconds == 0


async def test_endless_throttling_is_reported_as_blocked(scraper, server):
    server.replies = [(503, {"Retry-After": "0"})] * 3
    async with aiohttp.ClientSession() as session:
        with pytest.raises(RutenBlockedError):
            await scraper._get_json(session, server.url, {})
    assert len(server.times) == 3


async def test_connections_are_limited(scraper, server):
    async with aiohttp.ClientSession() as session:
        await asyncio.gather(*(scraper._get_json(session, server.url, {}) for _ in range(12)))
    assert server.most_active == ruten_scraper.MAX_CONNECTIONS


async def test_block_during_search_stops_the_run(scraper, tmp_path, monkeypatch):
    """被拒絕時整次執行要停下來，不能把還沒搜到的卡當成缺貨"""
    calls = []

    async def blocked(session, url, params):
        calls.append(params)
        await asyncio.sleep(0.01 * len(calls))
        raise RutenBlockedError("擋")

    monkeypatch.setattr(scraper, "_get_json", blocked)
    with pytest.raises(RutenBlockedError):
        await _run(scraper, tmp_path, [("A", ["DABL-JP035", "DABL-JP036"])])
    assert not (tmp_path / "out" / "raw.csv").exists()


def test_image_url_is_complete(scraper):
    """畫面直接用這個網址顯示商品圖"""
    row = scraper._extract_product_data(_prod(Image="/s6/6f6/1_m.jpg"))
    assert row["image_url"] == "https://a.rimg.com.tw/s6/6f6/1_m.jpg"
