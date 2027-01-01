"""
app/services/run_service.py - 在背景執行「爬蟲 → 清洗 → 計算」
===============================================================
爬露天要好幾分鐘，所以在背景執行，前端再用 get() 查進度、用 cancel() 取消。

同時只執行一個專案：露天的連線數是每次執行各自限制的，一起跑會讓請求加倍。

全部的檔案先寫在暫存資料夾，成功後才搬進專案。中途失敗或取消時，上一次的結果不變。
重新計算（recalculate）用上一次爬到的商品，只做「清洗 → 計算」，不連露天搜尋。

執行狀態只放在記憶體，關掉程式就沒了，不會留下永遠「執行中」的專案。
"""
import asyncio
import json
import logging
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from app.services import storage
from app.services.calculator_service import PurchaseOptimizer
from app.services.cleaner_service import JUDGED_FILENAME, DataCleaner
from app.services.ruten_scraper import RutenScraper, SearchReport

logger = logging.getLogger(__name__)

RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"

# 那次搜尋了哪些卡號、什麼時候搜尋、有哪些沒查到，重新計算時要用
SEARCH_FILENAME = "search.json"

# plan.json 放最後：結果頁讀的是它，其他檔案要先就位
OUTPUT_FILES = (
    SEARCH_FILENAME, "ruten_data.csv", "cleaned_ruten_data.csv", JUDGED_FILENAME,
    "caculate.log", "plan.json",
)


class AnotherRunningError(RuntimeError):
    """已經有別的專案在執行。"""


@dataclass
class Run:
    """一次執行的狀態。step 是 search、details、filter、solve 其中之一。"""

    project_name: str
    recalculate: bool = False
    status: str = RUNNING
    step: str = "search"
    done: int = 0
    total: int = 0
    error: str = ""
    task: asyncio.Task | None = field(default=None, repr=False)
    scraper: RutenScraper = field(default_factory=lambda: RutenScraper(), repr=False)

    def set_progress(self, step: str, done: int = 0, total: int = 0) -> None:
        self.step, self.done, self.total = step, done, total

    def to_dict(self) -> dict:
        return {
            "status": self.status, "step": self.step,
            "done": self.done, "total": self.total, "error": self.error,
            "wait_seconds": self.scraper.wait_seconds if self.status == RUNNING else 0,
        }


_last_run: Run | None = None


def get(project_name: str) -> Run | None:
    """這個專案最近一次的執行狀態。沒有執行過，或之後執行了別的專案，就回傳 None。"""
    if _last_run and _last_run.project_name == project_name:
        return _last_run
    return None


def start(project_name: str, recalculate: bool = False) -> Run:
    """
    開始執行。recalculate 代表用上一次爬到的商品重新計算。
    這個專案已經在執行時，直接回傳執行中的那一次。

    Raises:
        AnotherRunningError: 別的專案正在執行
    """
    global _last_run
    if _last_run and _last_run.status == RUNNING:
        if _last_run.project_name != project_name:
            raise AnotherRunningError(
                f"專案 {_last_run.project_name} 正在執行，請等它完成或取消後再試。"
            )
        return _last_run
    _last_run = run = Run(project_name, recalculate)
    run.task = asyncio.create_task(_execute(run))
    return run


async def cancel(project_name: str) -> Run | None:
    """取消執行中的專案，等它停下來才回傳。沒有在執行就什麼都不做。"""
    run = get(project_name)
    if run and run.status == RUNNING:
        run.task.cancel()
        await asyncio.wait([run.task])
        if run.status == RUNNING:  # 還沒開始就取消時，_execute 完全不會執行
            run.status = CANCELLED
    return run


async def _execute(run: Run) -> None:
    """執行全部步驟，結果記在 run。"""
    try:
        # 取消時，清洗或計算的執行緒可能還開著暫存檔（Windows 會因此刪不掉）
        with tempfile.TemporaryDirectory(
            prefix="ygoscraper-run-", ignore_cleanup_errors=True
        ) as work_dir:
            await _run_steps(run, work_dir)
        run.status = COMPLETED
    except asyncio.CancelledError:
        logger.info(f"專案 {run.project_name} 已取消執行")
        run.status = CANCELLED
    except Exception as e:
        logger.exception(f"專案 {run.project_name} 執行失敗")
        run.error = str(e)
        run.status = FAILED


def _get_numbers(cart_path: str) -> list[list[str]]:
    """購物車裡全部的 [卡名, 卡號]。舊購物車的卡號是純字串。"""
    with open(cart_path, encoding="utf-8") as f:
        items = json.load(f).get("shopping_cart", [])
    return [
        [item["card_name_zh"], number["card_number"] if isinstance(number, dict) else number]
        for item in items
        for number in item["target_card_numbers"]
    ]


def _load_search(project_dir: str, cart_path: str) -> dict:
    """
    讀取上一次搜尋的紀錄，並確認現在購物車的每個卡號都搜尋過。

    Raises:
        RuntimeError: 沒有紀錄，或有卡號沒搜尋過（直接計算會被當成缺貨）
    """
    try:
        with open(os.path.join(project_dir, SEARCH_FILENAME), encoding="utf-8") as f:
            search = json.load(f)
    except FileNotFoundError:
        raise RuntimeError("沒有上次的搜尋紀錄，請回專案按「執行爬蟲」。")
    missing = {name: None for name, number in _get_numbers(cart_path)
               if [name, number] not in search["numbers"]}
    if missing:
        raise RuntimeError(
            f"{'、'.join(missing)}有還沒搜尋過的卡號，請回專案按「執行爬蟲」。"
        )
    return search


def _add_search_info(
    plan_path: str, cart_path: str, search: dict, version_failures: dict[str, str]
) -> None:
    """
    把搜尋時間和沒查到的資料寫進結果。

    沒查到的要說明，使用者才不會以為是真的缺貨或已經是最便宜。
    """
    report = SearchReport(**search["report"])
    problems = []
    if report.failed_numbers:
        cards = "、".join(
            f"{name}（{'、'.join(numbers)}）" for name, numbers in report.failed_numbers.items()
        )
        problems.append(
            f"{'；'.join(report.reasons)}。這些卡號沒有查完，可能有更便宜的商品沒算到：{cards}。"
        )
    if report.details_failed:
        problems.append(
            f"有 {report.details_failed} 件商品在露天查不到庫存和運費，用估計值計算，下單前請確認。"
        )
    if report.broken_products:
        problems.append(f"有 {report.broken_products} 件商品的露天資料不完整，沒有列入計算。")
    if version_failures:
        reasons = "；".join(dict.fromkeys(version_failures.values()))
        problems.append(
            f"{reasons}。查不到這些卡出過哪些版本，只能用商品標題判斷，"
            f"下單前請確認罕貴度和圖案：{'、'.join(version_failures)}。"
        )
    with open(plan_path, encoding="utf-8") as f:
        plan = json.load(f)
    plan["searched_at"] = search["searched_at"]
    plan["problems"] = problems
    cards_with_numbers = {name for name, _ in _get_numbers(cart_path)}
    for card in plan["missing_cards"]:
        card["no_card_numbers"] = card["card_name_zh"] not in cards_with_numbers
        card["search_failed"] = card["card_name_zh"] in report.failed_numbers
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=4)


async def _run_steps(run: Run, work_dir: str) -> None:
    project_dir = storage.get_project_dir(run.project_name)
    search_path, raw, clean, _, log, plan = (os.path.join(work_dir, name) for name in OUTPUT_FILES)
    # 用開始時的購物車，執行中存檔不會讓前後步驟的設定不一致
    cart = shutil.copy(os.path.join(project_dir, "cart.json"), work_dir)

    if run.recalculate:
        search = _load_search(project_dir, cart)
        raw = os.path.join(project_dir, os.path.basename(raw))
    else:
        report = await run.scraper.run(cart, raw, run.set_progress)
        search = {
            "searched_at": datetime.now(timezone.utc).isoformat(),
            "numbers": _get_numbers(cart),
            "report": asdict(report),
        }
        with open(search_path, "w", encoding="utf-8") as f:
            json.dump(search, f, ensure_ascii=False, indent=4)
    # 清洗和計算會佔住 CPU 或等網路，放到執行緒才不會讓其他 API 停住
    run.set_progress("filter")
    version_failures = await asyncio.to_thread(DataCleaner().clean, raw, clean, cart)
    run.set_progress("solve")
    await asyncio.to_thread(PurchaseOptimizer().optimize, cart, clean, log, plan)
    _add_search_info(plan, cart, search, version_failures)

    if not os.path.isdir(project_dir):
        raise RuntimeError("專案在執行途中被刪除了。")
    for name in OUTPUT_FILES:
        path = os.path.join(work_dir, name)
        if os.path.exists(path):
            shutil.move(path, os.path.join(project_dir, name))
