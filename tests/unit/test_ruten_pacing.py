"""tests/unit/test_ruten_pacing.py - 用會限流的假露天，確認整副牌組可以查完

時間是假的：沒有事情可做時，時鐘直接跳到下一個計時器，等 3 分鐘也不用真的等。
"""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import aiohttp
import pytest

from app.services import ruten_scraper
from app.services.ruten_scraper import RutenBlockedError, RutenScraper

# 搜尋和商品列表的主機 10 秒內超過 20 個請求就擋下。真正的規則不明，這是從 2026-12-31 的紀錄
# 推測的：三次都在 10 秒內第 21 個請求被擋。詳情在另一個主機，沒有觀察到被擋，所以不限制
WINDOW, LIMIT = 10, 20
PRODUCTS_PER_NUMBER = 112  # 2026-12-31 查 80 個卡號時的平均。一頁最多 110 件，所以要查兩頁


@pytest.fixture
def clock(monkeypatch):
    """回傳目前時間（秒）的函式"""
    now = 0.0

    async def install():
        loop = asyncio.get_running_loop()
        select = loop._selector.select

        def skip_waiting(timeout):
            nonlocal now
            now += timeout or 0
            return select(0)

        monkeypatch.setattr(loop._selector, "select", skip_waiting)
        monkeypatch.setattr(loop, "time", lambda: now)

    monkeypatch.setattr(ruten_scraper, "time", SimpleNamespace(monotonic=lambda: now))
    return SimpleNamespace(install=install, now=lambda: now)


class ThrottlingRuten:
    def __init__(self, clock):
        self.clock = clock
        self.requests = []       # (時間, 查詢種類)
        self.answered = []       # 查到結果的（卡號, 從第幾件開始）
        self.blocked_until = 0
        self.blocked_count = 0
        self.block_at = set()    # 第幾個請求一定擋下，用來模擬其他原因的限流
        self.retry_after = 180

    def all_searched_once(self, numbers):
        return sorted(self.answered) == [(number, start) for number in numbers for start in (0, 110)]

    @asynccontextmanager
    async def get(self, session, url, params, **kwargs):
        now = self.clock.now()
        self.requests.append((now, url))
        recent = [t for t, other in self.requests if "rtapi" in url and "rtapi" in other and now - t < WINDOW]
        blocked = now < self.blocked_until or len(recent) > LIMIT or len(self.requests) in self.block_at
        await asyncio.sleep(0.1)
        if blocked:
            self.blocked_count += 1
            self.blocked_until = max(self.blocked_until, now + self.retry_after)
            yield SimpleNamespace(status=429, headers={"Retry-After": str(self.retry_after)})
            return

        async def body():
            if "/search/" in url:
                start = params["offset"] - 1
                self.answered.append((params["q"], start))
                ids = [f"{params['q']}-{i}" for i in range(PRODUCTS_PER_NUMBER)]
                return {"TotalRows": len(ids),
                        "Rows": [{"Id": i} for i in ids[start:start + params["limit"]]]}
            if "/prod/" in url:
                return [{"ProdId": i, "ProdName": i, "SellerId": "s", "PriceRange": [5, 5],
                         "StockQty": 9, "SoldQty": 0, "SpecActive": "N"} for i in params["id"].split(",")]
            return {"data": [{"id": i, "num": 9, "available": True, "deliver_way": {"SEVEN": 60}}
                             for i in params["gno"].split(",")]}

        yield SimpleNamespace(status=200, headers={}, raise_for_status=lambda: None, json=body)


@pytest.fixture
def ruten(clock, monkeypatch):
    ruten = ThrottlingRuten(clock)
    monkeypatch.setattr(
        aiohttp.ClientSession, "get", lambda session, url, **kwargs: ruten.get(session, url, **kwargs)
    )
    return ruten


async def _run(clock, tmp_path, count, scraper=None):
    """搜尋 count 個卡號，回傳（卡號, 結果）"""
    numbers = [f"DABL-JP{i:03}" for i in range(count)]
    cart = {"shopping_cart": [{"card_name_zh": "A", "target_card_numbers": numbers}]}
    (tmp_path / "cart.json").write_text(json.dumps(cart), encoding="utf-8")
    await clock.install()
    scraper = scraper or RutenScraper()
    report = await scraper.run(str(tmp_path / "cart.json"), str(tmp_path / "raw.csv"))
    return numbers, report


async def test_full_deck_is_not_throttled(clock, ruten, tmp_path):
    """整副牌約 80 個卡號，以前一開始就會被擋下，等再久重試也一樣"""
    numbers, report = await _run(clock, tmp_path, 80)
    assert ruten.blocked_count == 0
    assert ruten.all_searched_once(numbers)
    assert not report.failed_numbers and not report.details_failed


async def test_twenty_cards_finish_within_five_minutes(clock, ruten, tmp_path):
    """驗收標準：20 種卡、每種 3 個卡號"""
    await _run(clock, tmp_path, 60)
    assert ruten.blocked_count == 0
    assert clock.now() < 300


async def test_continues_after_waiting_once(clock, ruten, tmp_path):
    """等完接著查剩下的，查過的不再查，等待時看得到還要多久"""
    ruten.block_at = {20}
    scraper, waits = RutenScraper(), []

    async def watch():
        while True:
            waits.append(scraper.wait_seconds)
            await asyncio.sleep(1)

    watcher = asyncio.create_task(watch())
    numbers, report = await _run(clock, tmp_path, 40, scraper)
    watcher.cancel()
    assert ruten.blocked_count == 1
    assert ruten.all_searched_once(numbers)
    assert not report.failed_numbers and not report.details_failed
    assert clock.now() > 180
    assert max(waits) > 170 and waits[-1] == 0


async def test_stops_when_throttled_again_after_waiting(clock, ruten, tmp_path):
    ruten.block_at = {20, 40}
    with pytest.raises(RutenBlockedError, match="又要求等 3 分鐘"):
        await _run(clock, tmp_path, 40)
    assert 180 < clock.now() < 360  # 第二次不再等


async def test_requests_sent_together_count_as_one_wait(clock, ruten, tmp_path, monkeypatch):
    """同時送出的幾個請求一起被擋，只算一次"""
    monkeypatch.setattr(ruten_scraper, "SEARCH_INTERVAL", 0)
    ruten.block_at = {1, 2, 3}
    numbers, _ = await _run(clock, tmp_path, 5)
    assert ruten.blocked_count == 3
    assert ruten.all_searched_once(numbers)


async def test_too_long_wait_stops_immediately(clock, ruten, tmp_path):
    ruten.block_at, ruten.retry_after = {5}, 3600
    with pytest.raises(RutenBlockedError, match="60 分鐘"):
        await _run(clock, tmp_path, 40)
    assert clock.now() < 60
