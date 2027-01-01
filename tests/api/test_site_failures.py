"""
tests/api/test_site_failures.py - 模擬露天、Konami、GitHub（salix5）故障

起一個真的會連線的假網站，從 API 執行到讀取結果，檢查使用者看到的內容。
"""
import asyncio
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.services import card_db, konami_scraper, run_service, ruten_scraper, storage
from app.services.konami_scraper_service import KonamiScraperService
from server import app

NUMBERS = {"SD39-JP020": "三眼怪", "SD33-JP017": "幻銃士"}


KONAMI_PAGE = "<!-- ///CardDetail_packlist  -->" + "".join(
    f'''<div class="t_row"> <div class="card_number">{number}</div>
    <div class="pack_name flex_1">p</div> <div class="icon rid_1"><p>N</p><span>ノーマル</span>
    </div></div><!-- .icon -->''' for number in NUMBERS
) + "<!-- ///"


class FakeSites:
    """failures 是 [(網址要包含的文字, 故障方式)]，故障方式是狀態碼、"timeout"、"html" 或改資料的函式"""

    def __init__(self):
        self.failures = []
        self.requests = []

    def body(self, url):
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        if "/search/" in url:
            return {"TotalRows": 1, "Rows": [{"Id": f"p{query['q']}"}]}
        if "/prod/" in url:
            return [
                {"ProdId": i, "ProdName": f"{i[1:]} 普卡", "SellerId": "s", "PriceRange": [10, 10],
                 "StockQty": 5, "SoldQty": 0, "SpecActive": "N"}
                for i in query["id"].split(",")
            ]
        return {"data": [
            {"id": i, "num": 5, "available": True, "deliver_way": {"SEVEN": 60}}
            for i in query["gno"].split(",")
        ]}


@pytest.fixture
def sites(monkeypatch, tmp_dir):
    sites = FakeSites()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            sites.requests.append(self.path)
            failure = next((how for text, how in sites.failures if text in self.path), None)
            status, content_type, body = 200, "application/json", None
            if failure == "timeout":
                time.sleep(0.5)
            elif failure == "html":
                content_type, body = "text/html", b"<html>maintenance</html>"
            elif isinstance(failure, int):
                status, body = failure, b"{}"
            elif "/konami" in self.path:
                content_type, body = "text/html", KONAMI_PAGE.encode()
            if body is None:
                data = sites.body(self.path)
                body = json.dumps(failure(data) if callable(failure) else data).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Retry-After", "0")
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass  # 逾時的請求，對方已經斷線

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sites.url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(ruten_scraper, "BASE_URL", sites.url)
    monkeypatch.setattr(ruten_scraper, "RUTEN_ITEMS_API_BASE_URL", sites.url)
    monkeypatch.setattr(ruten_scraper, "DEFAULT_TIMEOUT", 0.2)
    monkeypatch.setattr(ruten_scraper, "DEFAULT_RETRY_DELAY", 0)
    monkeypatch.setattr(ruten_scraper, "SEARCH_INTERVAL", 0)
    monkeypatch.setattr(ruten_scraper, "DETAIL_INTERVAL", 0)
    monkeypatch.setattr(run_service, "_last_run", None)

    monkeypatch.setattr(konami_scraper, "KONAMI_DB_BASE_URL", f"{sites.url}/konami")
    monkeypatch.setattr(konami_scraper, "TIMEOUT", 0.2)
    monkeypatch.setattr(konami_scraper.random, "uniform", lambda low, high: 0)
    monkeypatch.setattr(konami_scraper.Retry, "sleep", lambda self, response=None: None)
    monkeypatch.setattr(KonamiScraperService.__init__, "__defaults__", (str(tmp_dir / "cache"),))
    yield sites
    server.shutdown()
    server.server_close()


@pytest.fixture
async def client(sites, monkeypatch, tmp_dir):
    monkeypatch.setattr(storage, "get_project_dir", lambda name: str(tmp_dir / name))
    monkeypatch.setattr(storage, "_get_plan_path", lambda name: str(tmp_dir / name / "plan.json"))
    (tmp_dir / "a").mkdir()
    _write_cart(tmp_dir, NUMBERS)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _write_cart(tmp_dir, numbers):
    cart = {"shopping_cart": [
        {"card_name_zh": name, "required_amount": 1, "target_card_numbers": [number], "cid": index}
        for index, (number, name) in enumerate(numbers.items(), start=1)
    ]}
    (tmp_dir / "a" / "cart.json").write_text(json.dumps(cart), encoding="utf-8")


async def _run(client):
    assert (await client.post("/api/projects/a/run")).status_code == 202
    await asyncio.wait_for(run_service.get("a").task, 15)
    return (await client.get("/api/projects/a/run")).json()


async def _results(client):
    return (await client.get("/api/projects/a/results")).json()


def _without(field):
    """模擬改格式：每筆資料的這個欄位改名"""
    def rename(data):
        if isinstance(data, list):
            return [rename(d) for d in data]
        if isinstance(data, dict):
            return {(f"{k}_new" if k == field else k): rename(v) for k, v in data.items()}
        return data
    return rename


def _every(field, value):
    """每筆資料的這個欄位都變成同一個值"""
    def change(data):
        for record in data if isinstance(data, list) else data["data"]:
            record[field] = value
        return data
    return change


async def test_healthy_sites_have_no_problems(client):
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert (results["total_cost"], results["missing_cards"], results["problems"]) == (80, [], [])
    assert results["calculated_at"] and results["last_run_error"] is None


@pytest.mark.parametrize("path, failure, message", [
    ("/search/", 500, "伺服器發生錯誤（500）"),
    ("/search/", "timeout", "太久沒有回應"),
    ("/search/", "html", "不是商品資料"),
    ("/search/", 429, "放慢"),
    ("/search/", 403, "拒絕"),
    ("/search/", _without("Rows"), "改了格式"),
    ("/search/", _without("Id"), "改了格式"),
    ("/prod/", 500, "伺服器發生錯誤（500）"),
    ("/prod/", _without("PriceRange"), "改了格式"),
    ("/prod/", _without("ProdName"), "改了格式"),
    ("/search/", lambda data: {"TotalRows": 50, "Rows": []}, "改了格式"),
    ("/search/", lambda data: {"TotalRows": 0, "Rows": None}, "改了格式"),
    ("/prod/", lambda data: [], "改了格式"),
    ("/prod/", _every("StockQty", None), "改了格式"),
    ("/prod/", _every("PriceRange", None), "改了格式"),
    ("/prod/", _every("PriceRange", []), "改了格式"),
    ("/prod/", _every("PriceRange", [0]), "改了格式"),
    ("/items/", lambda data: {"data": []}, "庫存和運費：露天回傳的資料不完整"),
    ("/items/", _every("num", None), "庫存和運費：露天回傳的資料不完整"),
    ("/items/", _every("deliver_way", None), "庫存和運費：露天回傳的資料不完整"),
    ("/items/", _every("deliver_way", {"SEVEN": "60"}), "庫存和運費：露天回傳的資料不完整"),
    ("/items/", _every("deliver_way", {"SEVEN": {"fee": 60}}), "庫存和運費：露天回傳的資料不完整"),
    ("/items/", _every("deliver_way", [{"method": "SEVEN", "fee": 60}]), "看不懂露天的運費資料"),
    ("/items/", _every("deliver_way", {"store": {"SEVEN": 60}}), "看不懂露天的運費資料"),
    ("/items/", _every("deliver_way", {"seven_new": "60", "SELF": 0}), "看不懂露天的運費資料"),
    ("/items/", _every("deliver_way", {"seven_new": {"fee": 60}}), "看不懂露天的運費資料"),
    ("/items/", _every("deliver_way", {"version": 2, "methods": {"SEVEN": 60}}), "看不懂露天的運費資料"),
    ("/items/", _every("deliver_way", {"STORE_711": True}), "看不懂露天的運費資料"),
    ("/items/", _every("deliver_way", {"SELF": "0"}), "庫存和運費：露天回傳的資料不完整"),
    ("/items/", 500, "庫存和運費：露天的伺服器發生錯誤（500）"),
    ("/items/", _without("num"), "庫存和運費：露天回傳的資料不完整"),
    ("/items/", _without("deliver_way"), "庫存和運費：露天回傳的資料不完整"),
])
async def test_ruten_down_fails_and_keeps_previous_results(client, sites, path, failure, message):
    """不能把全部的卡當成缺貨，也不能蓋掉或冒充上一次的結果"""
    await _run(client)
    before = await _results(client)

    sites.failures = [(path, failure)]
    run = await _run(client)
    assert run["status"] == "failed"
    assert message in run["error"]
    assert await _results(client) == {**before, "last_run_error": run["error"]}


async def test_ruten_offline(client, monkeypatch):
    with socket.socket() as unused:  # 沒有人在聽的連接埠
        unused.bind(("127.0.0.1", 0))
        monkeypatch.setattr(ruten_scraper, "BASE_URL", f"http://127.0.0.1:{unused.getsockname()[1]}")
        # Windows 被拒絕連線時會自己重試約 2 秒才回報，時間上限太短會變成逾時
        monkeypatch.setattr(ruten_scraper, "DEFAULT_TIMEOUT", 10)
        run = await _run(client)
    assert (run["status"], run["error"]) == ("failed", "連不上露天，請確認網路是否正常。")
    assert (await client.get("/api/projects/a/results")).status_code == 404


async def test_one_failed_card_is_not_reported_as_out_of_stock(client, sites):
    sites.failures = [("q=SD33-JP017", 500)]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert results["total_cost"] == 70  # 另一張卡照算
    [missing] = results["missing_cards"]
    assert missing["card_name_zh"] == "幻銃士" and missing["search_failed"]
    [problem] = results["problems"]
    assert "幻銃士（SD33-JP017）" in problem and "500" in problem and "三眼怪" not in problem


@pytest.fixture
def three_listings(sites):
    """每個卡號搜到 3 件商品，最便宜的是 pA"""
    original = sites.body

    def body(url):
        data = original(url)
        if "/search/" in url:
            number = data["Rows"][0]["Id"][1:]
            return {"TotalRows": 3, "Rows": [{"Id": f"{i}{number}"} for i in "ABC"]}
        if "/prod/" in url:
            for product in data:
                product["PriceRange"] = [{"A": 10, "B": 20, "C": 30}[product["ProdId"][0]]] * 2
        return data

    sites.body = body


async def test_one_broken_product_is_skipped_not_free(client, sites, three_listings):
    def break_cheapest(data):
        data[0]["PriceRange"] = []
        return data

    sites.failures = [("/prod/", break_cheapest)]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert results["total_item_cost"] == 40  # 兩張卡都改買 20 元的
    assert results["problems"] == ["有 2 件商品的露天資料不完整，沒有列入計算。"]


async def test_price_below_one_dollar_is_not_broken_data(client, sites):
    """露天有 0.99 元的 eBay 代購商品"""
    sites.failures = [("/prod/", lambda data: [{**p, "PriceRange": [0.99, 0.99]} for p in data])]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert results["problems"] == []
    assert results["total_item_cost"] == 2


async def test_one_broken_detail_is_reported_and_others_still_used(client, sites, three_listings):
    def break_first(data):
        del data["data"][0]["num"]
        return data

    sites.failures = [("/items/", break_first)]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert results["missing_cards"] == []
    [problem] = results["problems"]
    assert "有 1 件商品" in problem and "估計值" in problem


@pytest.mark.parametrize("empty", [[], {}])
async def test_missing_shipping_fee_is_an_estimate_not_a_shortage(client, sites, empty):
    """真的有商品的 deliver_way 是空的 list（2026-12-31 實測）"""
    sites.failures = [("/items/", _every("deliver_way", empty))]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert results["missing_cards"] == []
    assert all(seller["shipping_estimated"] for seller in results["plan"])


@pytest.mark.parametrize("image, deliver_way", [
    ("", {"SELF": 0}),
    ("https://i.ebayimg.com/a.jpg", {"Standard International Shipping": {"cost": 209}}),
])
async def test_listings_that_cannot_ship_are_not_a_format_change(client, sites, image, deliver_way):
    """只能面交的商品和 eBay 代購，本來就沒有可用的寄送方式"""
    sites.failures = [("/items/", _every("deliver_way", deliver_way)), ("/prod/", _every("Image", image))]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert len(results["missing_cards"]) == 2 and results["problems"] == []


async def test_real_shortage_is_not_blamed_on_ruten(client, sites):
    """一張查詢失敗、另一張真的沒有商品，要分得出來"""
    sites.failures = [
        ("q=SD33-JP017", 500), ("q=SD39-JP020", lambda data: {"TotalRows": 0, "Rows": []}),
    ]
    await _run(client)
    assert {c["card_name_zh"]: c["search_failed"] for c in (await _results(client))["missing_cards"]} == {
        "幻銃士": True, "三眼怪": False,
    }


@pytest.mark.parametrize("numbers", [{"SD39-JP020": "三眼怪"}, {}], ids=["其他卡有卡號", "全部沒有卡號"])
async def test_card_without_numbers_is_not_reported_as_out_of_stock(client, sites, tmp_dir, numbers):
    _write_cart(tmp_dir, numbers)
    cart_path = tmp_dir / "a" / "cart.json"
    cart = json.loads(cart_path.read_text(encoding="utf-8"))
    cart["shopping_cart"].append({"card_name_zh": "幻銃士", "required_amount": 2, "target_card_numbers": []})
    cart_path.write_text(json.dumps(cart), encoding="utf-8")

    run = await _run(client)
    assert run["status"] == "completed", run["error"]
    [missing] = (await _results(client))["missing_cards"]
    assert (missing["card_name_zh"], missing["missing"]) == ("幻銃士", 2)
    assert missing["no_card_numbers"] and not missing["search_failed"]


async def test_nothing_on_sale_is_not_a_failure(client, sites):
    sites.failures = [("/search/", lambda data: {"TotalRows": 0, "Rows": []})]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert len(results["missing_cards"]) == 2 and results["problems"] == []
    assert not any(card["no_card_numbers"] for card in results["missing_cards"])


async def test_dead_ruten_stops_before_trying_every_card(client, sites, tmp_dir):
    _write_cart(tmp_dir, {f"AAAA-JP{i:03}": f"卡{i}" for i in range(40)})
    sites.failures = [("/search/", 500)]
    assert (await _run(client))["status"] == "failed"
    # 達到上限時，可能還有幾個正在進行的請求
    limit = ruten_scraper.MAX_FAILURES_IN_A_ROW + ruten_scraper.MAX_CONNECTIONS
    assert len(sites.requests) <= limit


@pytest.mark.parametrize("failure, message", [
    (500, "對方的伺服器發生錯誤"),
    ("timeout", "Konami 官網太久沒有回應"),
    (429, "Konami 官網暫時不接受查詢"),
    ("html", "格式變了"),
])
async def test_konami_failure_is_explained(client, sites, failure, message):
    sites.failures = [("/konami", failure)]
    assert (await _run(client))["status"] == "completed"
    results = await _results(client)
    assert results["total_cost"] == 80  # 改用標題判斷，照樣能算
    [problem] = results["problems"]
    assert message in problem and "三眼怪、幻銃士" in problem


@pytest.mark.parametrize("field", ["rid_", "card_number", "t_row"])
async def test_changed_konami_page_is_explained_and_not_cached(
    client, sites, tmp_dir, monkeypatch, field
):
    monkeypatch.setitem(globals(), "KONAMI_PAGE", KONAMI_PAGE.replace(field, "changed"))
    await _run(client)
    results = await _results(client)
    assert results["total_cost"] == 80
    [problem] = results["problems"]
    assert "Konami 卡片頁的格式變了" in problem
    assert not (tmp_dir / "cache").exists()


async def test_unreachable_konami_is_not_retried_for_every_card(client, sites, tmp_dir):
    _write_cart(tmp_dir, {f"AAAA-JP{i:03}": f"卡{i}" for i in range(20)})
    sites.failures = [("/konami", 429)]
    await _run(client)
    assert sum("/konami" in path for path in sites.requests) == 1


@pytest.mark.parametrize("failure, message", [
    (500, "連不上 GitHub，對方的伺服器發生錯誤（500）"),
    ("timeout", "GitHub 太久沒有回應"),
    (429, "GitHub 暫時不接受查詢"),
    (404, "GitHub 上找不到資料"),
    ("html", "檔案格式不對"),
])
def test_salix5_failure_is_explained(sites, monkeypatch, tmp_dir, failure, message):
    for resource in card_db._RESOURCES.values():
        monkeypatch.setitem(resource, "url", f"{sites.url}/salix5")
    monkeypatch.setattr(card_db, "TIMEOUT", 0.2)
    sites.failures = [("/salix5", failure)]
    database = card_db.CardDatabaseService(str(tmp_dir))
    database.initialize()
    with database._update_lock:
        status = database.status()
    assert not status["ready"]
    assert message in status["error"]
