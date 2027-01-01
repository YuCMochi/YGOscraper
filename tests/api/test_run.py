"""tests/api/test_run.py - 背景執行、查進度、取消"""
import asyncio
import json
import threading

import pytest
from fastapi import HTTPException

from app.routers import tasks
from app.services import run_service, storage
from app.services.ruten_scraper import SearchReport


class Steps:
    """假的爬蟲、清洗、計算。爬蟲會停在 gate，測試才能看到執行中的狀態"""

    def __init__(self):
        self.gate = asyncio.Event()
        self.error = None
        self.scraped = 0

    async def scrape(self, cart, output, on_progress):
        self.scraped += 1
        on_progress("search", 1, 3)
        await self.gate.wait()
        if self.error:
            raise self.error
        self._write(output, "new")
        return SearchReport()

    def clean(self, input_csv, output_csv, cart):
        self._write(output_csv, "new")
        return {}

    def optimize(self, cart, market, log, plan):
        self.solver_thread = threading.current_thread()
        self._write(plan, json.dumps({"missing_cards": [], "from": "new"}))

    @staticmethod
    def _write(path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


@pytest.fixture
async def steps(monkeypatch, tmp_dir):
    steps = Steps()
    for service, method in (("RutenScraper", "run"), ("DataCleaner", "clean"), ("PurchaseOptimizer", "optimize")):
        fake = type(service, (), {method: staticmethod(
            {"run": steps.scrape, "clean": steps.clean, "optimize": steps.optimize}[method]
        )})
        fake.wait_seconds = 0
        monkeypatch.setattr(run_service, service, fake)
    monkeypatch.setattr(run_service, "_last_run", None)
    monkeypatch.setattr(storage, "get_project_dir", lambda name: str(tmp_dir / name))
    for name in ("a", "b"):
        (tmp_dir / name).mkdir()
        (tmp_dir / name / "cart.json").write_text(json.dumps({}), encoding="utf-8")
        (tmp_dir / name / "plan.json").write_text(json.dumps({"from": "old"}), encoding="utf-8")
    yield steps
    for name in ("a", "b"):
        await tasks.cancel_run(name)


async def _wait(name):
    await asyncio.wait_for(run_service.get(name).task, 5)
    return await tasks.get_run(name)


def _plan(tmp_dir, name="a"):
    return json.loads((tmp_dir / name / "plan.json").read_text(encoding="utf-8"))["from"]


async def test_run_reports_progress_then_replaces_results(steps, tmp_dir):
    assert (await tasks.get_run("a"))["status"] == "idle"
    assert (await tasks.start_run("a"))["status"] == "running"
    await asyncio.sleep(0.01)
    assert await tasks.get_run("a") == {
        "status": "running", "step": "search", "done": 1, "total": 3, "error": "",
        "wait_seconds": 0,
    }
    run_service.get("a").scraper.wait_seconds = 170
    assert (await tasks.get_run("a"))["wait_seconds"] == 170
    await tasks.start_run("a")  # 重複按不會再跑一次
    assert _plan(tmp_dir) == "old"

    steps.gate.set()
    assert (await _wait("a"))["status"] == "completed"
    assert steps.scraped == 1
    assert _plan(tmp_dir) == "new"
    assert (tmp_dir / "a" / "cleaned_ruten_data.csv").exists()
    # 計算不能佔住處理 API 的執行緒，否則查不到進度也不能取消
    assert steps.solver_thread is not threading.main_thread()


async def test_cancel_keeps_previous_results(steps, tmp_dir):
    await tasks.start_run("a")
    await asyncio.sleep(0.01)
    assert (await tasks.cancel_run("a"))["status"] == "cancelled"
    assert _plan(tmp_dir) == "old"
    # 取消後可以馬上再執行
    steps.gate.set()
    await tasks.start_run("a")
    assert (await _wait("a"))["status"] == "completed"


async def test_cancel_before_first_step_starts(steps):
    await tasks.start_run("a")
    assert (await tasks.cancel_run("a"))["status"] == "cancelled"


async def test_failure_is_reported_and_keeps_previous_results(steps, tmp_dir):
    steps.error = RuntimeError("露天拒絕了連線")
    steps.gate.set()
    await tasks.start_run("a")
    result = await _wait("a")
    assert (result["status"], result["error"]) == ("failed", "露天拒絕了連線")
    assert _plan(tmp_dir) == "old"


async def test_only_one_project_runs_at_a_time(steps):
    await tasks.start_run("a")
    with pytest.raises(HTTPException) as error:
        await tasks.start_run("b")
    assert error.value.status_code == 409
    assert (await tasks.get_run("a"))["status"] == "running"


async def test_unknown_project(steps):
    with pytest.raises(HTTPException) as error:
        await tasks.start_run("沒有這個專案")
    assert error.value.status_code == 404
