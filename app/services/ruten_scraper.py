"""
app/services/ruten_scraper.py - 露天拍賣爬蟲服務
=================================================
從根目錄 scraper.py 搬移而來，移除 CLI 相關程式碼。
保留 RutenScraper 類別的完整邏輯，並新增 run() 方法供 router 直接呼叫。

功能：根據購物車中的卡片清單，到露天拍賣搜尋商品並儲存為 CSV。
"""
import asyncio
import json
import logging
import math
import os
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable, Dict, Iterable, List

import aiohttp
import pandas as pd
from fake_useragent import UserAgent

from app.config import (
    RUTEN_API_BASE_URL,
    RUTEN_BASE_URL,
    RUTEN_ITEMS_API_BASE_URL,
)
from app.services.ruten_photo import photo_url
from app.services.shipping import is_overseas, is_unreadable, parse_deliver_way
from app.services.version_matcher import Target, is_ruled_out_by_title

# 設定日誌
logger = logging.getLogger(__name__)

# 基本設定
BASE_URL = RUTEN_API_BASE_URL
DEFAULT_TIMEOUT = 20       # 預設連線超時秒數（尖峰時 items/v2 查 20 筆要 10 秒以上）
DEFAULT_RETRY_DELAY = 1    # 重試連線前的等待秒數
MAX_RETRIES = 3            # 最大重試次數
ITEMS_PER_PAGE = 110       # 每次搜尋抓取的商品數量
MAX_CONNECTIONS = 3        # 對露天同時最多幾個請求（搜尋和詳情合計）
# 同一種查詢至少隔幾秒才送下一個。搜尋和商品列表在同一個主機，實測兩者合計 10 秒 21 個時
# 四次有三次被要求等 3 分鐘，推測上限約是 10 秒 20 個，所以放慢到約 14 個
SEARCH_INTERVAL = 1.5      # 搜尋和商品列表，各自計算
DETAIL_INTERVAL = 0.25     # 商品詳情，在另一個主機
MAX_PAGES = 5              # 每個卡號最多搜尋幾頁，避免抓太久
THROTTLED_DELAY = 10       # 露天要求放慢時，沒有指定秒數就等這麼久
LONG_THROTTLED_DELAY = 60  # 要求等超過這麼久時，只等一次，再被要求就停止
MAX_THROTTLED_DELAY = 300  # 要求等更久就直接停止，不讓使用者一直等
MAX_FAILURES_IN_A_ROW = 10 # 連續失敗這麼多次（含重試）就當作露天故障，不再試其他卡
DETAIL_BATCH_SIZE = 20     # items/v2 每次查詢的商品數量（實測 20 筆可用）
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/91.0.4472.124 Safari/537.36"
)


# (步驟, 完成數, 總數)
ProgressCallback = Callable[[str, int, int], None]


class RutenError(RuntimeError):
    """一次查詢失敗。訊息會直接顯示給使用者。"""


class RutenBlockedError(RutenError):
    """露天拒絕了我們的請求或整個故障。不能重試，要停下來告訴使用者。"""


def _describe_failure(error: Exception) -> str:
    if isinstance(error, asyncio.TimeoutError):
        return "露天太久沒有回應"
    if isinstance(error, (aiohttp.ContentTypeError, ValueError)):
        return "露天回傳的不是商品資料，可能正在維護或改了格式"
    if isinstance(error, aiohttp.ClientResponseError):
        return f"露天的伺服器發生錯誤（{error.status}）"
    return "連不上露天，請確認網路是否正常"


def _parse_most(records, parse: Callable[[dict], object], expected: int) -> tuple[list, int]:
    """
    逐筆解析露天回傳的資料，略過少數壞掉的。

    少了欄位時不能照用，價格或庫存會變成 0，算出錯的結果。

    Args:
        parse: 解析一筆資料，資料有問題時拋出例外
        expected: 向露天要了幾筆
    Returns:
        （解析結果, 壞掉的筆數）
    Raises:
        RutenError: 能用的不到一半，當作格式改變
    """
    parsed, broken = [], 0
    for record in records if isinstance(records, list) else []:
        try:
            parsed.append(parse(record))
        except (KeyError, TypeError, ValueError, IndexError, AttributeError) as e:
            logger.warning(f"略過一筆壞掉的露天資料: {e!r}")
            broken += 1
    if len(parsed) * 2 < expected:
        raise RutenError("露天回傳的資料不完整，可能改了格式")
    return parsed, broken


@dataclass
class SearchReport:
    """這次查詢有哪些沒查到。"""

    failed_numbers: Dict[str, List[str]] = field(default_factory=dict)  # 卡名 → 沒查完的卡號
    reasons: List[str] = field(default_factory=list)
    details_failed: int = 0  # 查不到庫存和運費的商品件數
    broken_products: int = 0  # 資料不完整、沒有列入的商品件數


async def _gather(coroutines: Iterable[Awaitable]) -> list:
    """同時執行。其中一個失敗時，停掉還沒做完的，不再繼續發請求。"""
    tasks = [asyncio.ensure_future(coroutine) for coroutine in coroutines]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()


class RutenScraper:
    """
    露天拍賣爬蟲。

    使用方法（直接呼叫）：
        scraper = RutenScraper()
        await scraper.run(
            cart_path="data/project/cart.json",
            output_path="data/project/ruten_data.csv"
        )
    """

    def __init__(self):
        """初始化爬蟲工具"""
        self.ua = UserAgent()
        self._connections = asyncio.Semaphore(MAX_CONNECTIONS)
        self._resume_at = 0.0  # 露天要求放慢時，所有請求都等到這個時間（time.monotonic）
        self._long_wait_since = None  # 什麼時候開始那一次長時間等待
        # 每種查詢（用網址區分）各自排隊，隔開送出
        self._queues = defaultdict(asyncio.Lock)
        self._next_request_at = defaultdict(float)
        self._failures_in_a_row = 0
        self._broken_products = 0

    @property
    def wait_seconds(self) -> int:
        """露天要求放慢時，還要等幾秒。沒有在等是 0。"""
        return max(0, math.ceil(self._resume_at - time.monotonic()))

    @asynccontextmanager
    async def _request_slot(self, url: str):
        """
        等到可以送出請求：同時不超過 MAX_CONNECTIONS 個，和同一種查詢的上一個隔開，
        也不在露天要求等待的期間。
        """
        async with self._queues[url]:
            await self._connections.acquire()
            try:
                while (wait := max(self._resume_at, self._next_request_at[url]) - time.monotonic()) > 0:
                    await asyncio.sleep(wait)
            except BaseException:
                self._connections.release()
                raise
            is_detail = url.startswith(RUTEN_ITEMS_API_BASE_URL)
            self._next_request_at[url] = time.monotonic() + (
                DETAIL_INTERVAL if is_detail else SEARCH_INTERVAL
            )
        try:
            yield
        finally:
            self._connections.release()

    def _pause(self, delay: int, sent_at: float) -> None:
        """
        露天要求等 delay 秒，讓所有請求都等。sent_at 是被拒絕的請求送出的時間。

        Raises:
            RutenBlockedError: 要等太久，或已經長時間等過一次
        """
        minutes = math.ceil(delay / 60)
        if delay > MAX_THROTTLED_DELAY:
            raise RutenBlockedError(f"露天要求等 {minutes} 分鐘才能繼續，請到時候再試。")
        now = time.monotonic()
        if delay > LONG_THROTTLED_DELAY:
            if self._long_wait_since is None:
                self._long_wait_since = now
            elif sent_at > self._long_wait_since:  # 不是和第一次同時送出的請求
                raise RutenBlockedError(f"等過一次之後，露天又要求等 {minutes} 分鐘，請晚一點再試。")
        self._resume_at = max(self._resume_at, now + delay)
        logger.warning(f"露天要求放慢，{delay} 秒後再試")

    def _get_headers(self):
        """產生偽裝成瀏覽器的標頭資訊（隨機 User-Agent）"""
        try:
            return {
                "User-Agent": self.ua.random,
                "Accept": "application/json",
                "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
                "Referer": f"{RUTEN_BASE_URL}/",
                "Connection": "keep-alive",
            }
        except Exception as e:
            logger.warning(f"無法產生隨機 User-Agent，改用預設值: {e}")
            return {
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "application/json",
                "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
                "Referer": f"{RUTEN_BASE_URL}/",
                "Connection": "keep-alive",
            }

    async def _get_json(self, session: aiohttp.ClientSession, url: str, params: dict) -> dict | list:
        """
        [非同步] 查詢露天 API，失敗時重試。送出的速度由 _request_slot 控制。

        Raises:
            RutenBlockedError: 露天拒絕連線（403）、一直要求放慢、要求等太久，或連續多次查詢失敗
            RutenError: 重試後仍然失敗
        """
        for attempt in range(1, MAX_RETRIES + 1):
            async with self._request_slot(url):
                sent_at = time.monotonic()
                try:
                    async with session.get(
                        url, params=params, headers=self._get_headers(), timeout=DEFAULT_TIMEOUT
                    ) as response:
                        if response.status == 403:
                            raise RutenBlockedError("露天拒絕了連線，請過一段時間再試。")
                        if response.status not in (429, 503):
                            response.raise_for_status()
                            result = await response.json()
                            self._failures_in_a_row = 0
                            return result
                        retry_after = response.headers.get("Retry-After", "")
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                    logger.warning(f"露天查詢失敗（第 {attempt}/{MAX_RETRIES} 次）: {e!r}")
                    throttled = False
                    reason = _describe_failure(e)
                    self._failures_in_a_row += 1
                    if self._failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
                        raise RutenBlockedError(f"{reason}。") from e
                else:
                    throttled = True
                    delay = int(retry_after) if retry_after.isdigit() else THROTTLED_DELAY * attempt
                    self._pause(delay, sent_at)
            if attempt < MAX_RETRIES:
                await asyncio.sleep(DEFAULT_RETRY_DELAY)
        if throttled:
            raise RutenBlockedError("露天一直要求放慢速度，請過一段時間再試。")
        raise RutenError(reason)

    def _extract_product_data(self, product: Dict) -> Dict:
        """從原始資料中提取我們需要的欄位。缺少必要欄位時拋出例外。"""
        if not (product["ProdId"] and product["ProdName"] and product["SellerId"]):
            raise ValueError("商品編號、名稱或賣家是空的")

        # 只在 items/v2 查詢失敗時使用；正常情況會由 _apply_item_detail 覆蓋。
        # 有選項的商品（SpecActive=R），StockQty 已經是剩餘數量，不能再扣 SoldQty。
        remaining_stock = int(product["StockQty"])
        if product["SpecActive"] != "R":
            remaining_stock -= product.get("SoldQty") or 0

        price_range = product["PriceRange"]
        price = math.ceil(float(price_range[0]))  # 有 0.99 元的商品，不能變成 0 元
        if price <= 0:
            raise ValueError("價格不能是 0")

        return {
            "product_id": product["ProdId"],
            "product_name": product["ProdName"],
            "seller_id": product["SellerId"],
            "price": price,
            "alt_price": price_range[0] != price_range[-1],
            "stock_qty": remaining_stock,
            "shipping_cost": int(product.get("ShippingCost") or 0),
            "shipping_methods": "",  # 空字串 = 未知，計算時改用預設運費
            "option_name": "",
            "post_time": product.get("PostTime", ""),
            "image_url": photo_url(product.get("Image") or ""),
            # 以下由 _apply_item_detail 填入，空字串 = 未知
            "store_name": "",
            "seller_account": "",
            "is_choice_seller": "",
        }

    async def _fetch_item_details(
        self,
        session: aiohttp.ClientSession,
        products: Dict[str, bool],
        on_progress: ProgressCallback,
    ) -> tuple[Dict[str, dict], int]:
        """
        [非同步] 分批取得 items/v2 的資料（運費、剩餘庫存、各選項）。

        products 是 {商品 ID: 有沒有選項}。各選項只在 level=detail 才有，資料量大也比較慢，
        所以沒有選項的商品用 level=simple，庫存和運費是一樣的。

        回傳（{商品 ID: 詳情}, 查詢失敗的件數）。查詢失敗的商品不會出現在詳情中。

        Raises:
            RutenError: 全部都查詢失敗
        """
        details = {}
        done = failed = 0
        reason = ""

        async def fetch_batch(batch: List[str], level: str) -> None:
            nonlocal done, failed, reason
            try:
                result = await self._get_json(
                    session,
                    f"{RUTEN_ITEMS_API_BASE_URL}/items/v2/list",
                    {"gno": ",".join(batch), "level": level},
                )
                items, broken = _parse_most(
                    result.get("data") if isinstance(result, dict) else None,
                    lambda item: self._check_item_detail(item, level),
                    len(batch),
                )
                failed += broken
                details.update({str(item["id"]): item for item in items})
            except RutenBlockedError:
                raise
            except RutenError as e:
                logger.error(f"取得 {len(batch)} 筆商品詳情失敗: {e}")
                failed += len(batch)
                reason = str(e)
            done += len(batch)
            on_progress("details", done, len(products))

        on_progress("details", 0, len(products))
        batches = []
        for level, has_options in (("detail", True), ("simple", False)):
            ids = [product_id for product_id, value in products.items() if value == has_options]
            batches += [
                fetch_batch(ids[start:start + DETAIL_BATCH_SIZE], level)
                for start in range(0, len(ids), DETAIL_BATCH_SIZE)
            ]
        await _gather(batches)
        if products and failed == len(products):
            raise RutenError(f"查不到商品的庫存和運費：{reason}。")
        return details, failed

    def _check_item_detail(self, detail: dict, level: str) -> dict:
        """試著套用一次，欄位不完整時會拋出例外。"""
        if not isinstance(detail["deliver_way"], (dict, list)):  # 少數商品是空的 list
            raise TypeError("deliver_way 不是寄送方式")
        product = dict.fromkeys(
            ("product_id", "product_name", "seller_id", "shipping_cost", "post_time", "image_url")
        )
        self._apply_item_detail(product, detail)
        if level == "detail":
            detail["spec_info"]  # 只有 level=detail 才有
            self._expand_variants(product, detail)
        return detail

    def _apply_item_detail(self, product: Dict, detail: dict) -> None:
        """用 items/v2 的資料覆蓋庫存與運費，並補上賣家資料"""
        # num 是露天計算好的剩餘數量，不需要再扣已售出
        product["stock_qty"] = int(detail["num"]) if detail["available"] else 0

        # 只能面交的商品也會有 SELF，所以空的代表露天沒有給資料，當作運費不明
        if detail.get("deliver_way"):
            methods = parse_deliver_way(detail["deliver_way"])
            product["shipping_methods"] = json.dumps(methods)
            if methods:
                product["shipping_cost"] = min(methods.values())

        product["store_name"] = detail.get("store_name") or ""
        product["seller_account"] = detail.get("user") or ""
        product["is_choice_seller"] = detail.get("is_ruten_choice_seller", "")

    def _expand_variants(self, parent: Dict, item_detail: dict) -> List[Dict]:
        """
        將 items/v2 level=detail 的 spec_info.specs 展開為多筆獨立商品資料列。
        每筆子商品繼承父商品的 seller_id、image_url、post_time、search_card_name，
        以自己的 spec_price、spec_num 覆蓋，alt_price 設為 False。
        回傳空列表表示無法展開（應保留原始資料列）。
        """
        spec_info = item_detail.get("spec_info")
        # 沒有選項的商品，spec_info 會是空的 list
        specs = spec_info["specs"] if isinstance(spec_info, dict) else None
        if not specs:
            return []

        variants = []
        for spec_id, spec in specs.items():
            if spec["spec_status"] != "Y":
                continue
            # 兩層選項：上層只是分類，真正可買的是下層
            if spec["childs"]:
                continue
            option_name = spec["spec_name"]
            spec_parent = specs.get(spec["parent_id"])
            if spec_parent:
                option_name = f"{spec_parent['spec_name']} {option_name}"
            variant = {
                "product_id": f"{parent['product_id']}_{spec_id}",
                "product_name": f"{parent['product_name']} [{option_name}]",
                "seller_id": parent["seller_id"],
                "price": math.ceil(float(spec["spec_price"])),
                "alt_price": False,
                "stock_qty": int(spec["spec_num"]),
                "shipping_cost": parent["shipping_cost"],
                "shipping_methods": parent.get("shipping_methods", ""),
                "option_name": option_name,
                "post_time": parent["post_time"],
                "image_url": parent["image_url"],
                **{key: parent[key] for key in ("store_name", "seller_account", "is_choice_seller")},
            }
            if "search_card_name" in parent:
                variant["search_card_name"] = parent["search_card_name"]
            variants.append(variant)
        return variants

    async def _search(
        self, session: aiohttp.ClientSession, keyword: str
    ) -> tuple[List[dict], str]:
        """
        [非同步] 搜尋一個卡號。

        回傳（商品列表 API 的原始資料, 沒有查完的原因）。原始資料還沒有選項和各寄送方式的運費。
        全部查完時原因是空字串；中途失敗時，前面幾頁的商品仍然會回傳。
        """
        products = []
        for page in range(MAX_PAGES):
            try:
                result = await self._get_json(
                    session,
                    f"{BASE_URL}/search/v3/index.php/core/prod",
                    {
                        "q": keyword,
                        "type": "direct",
                        "sort": "rnk/dc",
                        "limit": ITEMS_PER_PAGE,
                        "offset": page * ITEMS_PER_PAGE + 1,
                    },
                )
                rows = result.get("Rows") if isinstance(result, dict) else None
                # 後面還有商品卻沒有回傳，不能當成查完
                try:
                    left = int(result["TotalRows"]) - page * ITEMS_PER_PAGE
                    expected = len(rows) or max(0, left)
                except (KeyError, TypeError, ValueError):
                    expected = 1
                ids, _ = _parse_most(rows, lambda row: row["Id"], expected)
                if not ids:
                    break
                found = await self._get_json(
                    session, f"{BASE_URL}/prod/v2/index.php/prod", {"id": ",".join(ids)}
                )
                valid, broken = _parse_most(
                    found, lambda product: (self._extract_product_data(product), product)[1], len(ids)
                )
                products.extend(valid)
                self._broken_products += broken
                # 如果這頁不滿，代表沒有下一頁了
                if len(ids) < ITEMS_PER_PAGE:
                    break
            except RutenBlockedError:
                raise
            except RutenError as e:
                logger.error(f"搜尋 '{keyword}' 的第 {page + 1} 頁時發生錯誤: {e}")
                return products, str(e)
        return products, ""

    def _add_detail(self, raw_product: dict, detail: dict | None) -> List[Dict]:
        """補上真正的剩餘庫存與各寄送方式運費，並展開有複數選項的商品（含各選項同價的）。"""
        product = self._extract_product_data(raw_product)
        if detail:
            self._apply_item_detail(product, detail)
            if variants := self._expand_variants(product, detail):
                return variants
        if product["alt_price"]:
            logger.warning(f"商品 {product['product_id']} 選項展開失敗，保留原始資料列")
        return [product]

    def _save_data(self, data: List[Dict], output_file: str) -> None:
        """將爬取到的資料儲存為 CSV 檔案"""
        if not output_file:
            output_file = f"ruten_products_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

        if not output_file.lower().endswith(".csv"):
            output_file += ".csv"

        try:
            df = pd.DataFrame(data)

            # 調整欄位順序，把 'search_card_name' 移到最前面
            cols = df.columns.tolist()
            if "search_card_name" in cols:
                cols.insert(0, cols.pop(cols.index("search_card_name")))
                df = df[cols]

            # 存檔（utf-8-sig 讓 Excel 正確顯示中文）
            df.to_csv(output_file, index=False, encoding="utf-8-sig")
            logger.info(f"資料已成功儲存到 {output_file}")
        except Exception as e:
            logger.error(f"儲存資料時發生錯誤：{e}")
            raise RuntimeError(f"儲存爬蟲結果失敗: {e}")

    async def run(
        self,
        cart_path: str,
        output_path: str,
        on_progress: ProgressCallback = lambda step, done, total: None,
    ) -> SearchReport:
        """
        執行完整的露天拍賣爬蟲流程。

        依序：
        1. 讀取購物車設定
        2. 搜尋購物車中的所有卡號
        3. 查詢商品詳情
        4. 儲存結果為 CSV

        Args:
            cart_path: 購物車 JSON 路徑
            output_path: 輸出 CSV 路徑
            on_progress: 進度更新時呼叫 (步驟, 完成數, 總數)，步驟是 "search" 或 "details"

        Returns:
            哪些卡號或商品沒有查到。全部都查不到時不會回傳，而是拋出 RutenError

        Raises:
            FileNotFoundError: 找不到購物車設定檔
            RuntimeError: 爬蟲過程中發生錯誤
        """
        # 1. 讀取購物車設定
        try:
            with open(cart_path, "r", encoding="utf-8") as f:
                cart_data = json.load(f)
            shopping_cart = cart_data.get("shopping_cart", [])
            if not shopping_cart:
                raise RuntimeError("購物車是空的，沒有東西可以爬取。")
        except FileNotFoundError:
            raise FileNotFoundError(f"找不到購物車設定檔: {cart_path}")
        except json.JSONDecodeError:
            raise RuntimeError(f"購物車設定檔格式不正確: {cart_path}")

        # 2. 整理每張卡要搜尋的卡號。同一個卡號會因罕貴度不同而重複出現，只搜尋一次
        targets_by_card: Dict[str, List[Target]] = {}
        for item in shopping_cart:
            targets = targets_by_card.setdefault(item.get("card_name_zh"), [])
            for raw in item.get("target_card_numbers", []):
                # 可能是純字串 "DABL-JP035"，或是 {"card_number": "DABL-JP035", "rarity_id": "5"}
                number = raw.get("card_number") if isinstance(raw, dict) else str(raw)
                if number and number not in {t.card_number for t in targets}:
                    targets.append(Target(number))
        targets_by_card.pop(None, None)
        numbers = list(dict.fromkeys(t.card_number for ts in targets_by_card.values() for t in ts))

        async with aiohttp.ClientSession() as session:
            # 3. 搜尋所有卡號
            self._broken_products = 0
            found: Dict[str, List[dict]] = {}
            failures: Dict[str, str] = {}  # 沒有查完的卡號 → 原因

            async def search(number: str) -> None:
                found[number], reason = await self._search(session, number)
                if reason:
                    failures[number] = reason
                on_progress("search", len(found), len(numbers))

            on_progress("search", 0, len(numbers))
            await _gather(search(number) for number in numbers)
            if failures and len(failures) == len(numbers) and not any(found.values()):
                raise RutenError(f"{next(iter(failures.values()))}。")

            # 4. 查詳情。這一步最花時間，所以重複的商品只查一次，標題就能確定不符的不查。
            # 有選項的商品可能只在選項寫卡號，一定要查
            need_detail = {
                product["ProdId"]: product.get("SpecActive") != "N"
                for targets in targets_by_card.values()
                for target in targets
                for product in found[target.card_number]
                if product.get("SpecActive") != "N"
                or not is_ruled_out_by_title(product.get("ProdName", ""), targets)
            }
            details, details_failed = await self._fetch_item_details(
                session, need_detail, on_progress
            )
            logger.info(f"共查詢 {len(need_detail)} 件商品的詳情，{sum(need_detail.values())} 件有選項")

        # 正常時只有極少數商品看不出寄送方式。大部分都看不出來就是格式變了，不能當成沒有人能寄
        domestic = {
            product["ProdId"]
            for products in found.values()
            for product in products
            if product["ProdId"] in details
            and not is_overseas(product["ProdName"], product.get("Image") or "")
        }
        unreadable = sum(is_unreadable(details[i]["deliver_way"]) for i in domestic)
        if unreadable * 2 > len(domestic):
            raise RutenError("看不懂露天的運費資料，可能改了格式。")

        all_products_list = [
            {**row, "search_card_name": card_name}
            for card_name, targets in targets_by_card.items()
            for target in targets
            for product in found[target.card_number]
            for row in self._add_detail(product, details.get(product["ProdId"]))
        ]

        # 5. 儲存結果
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        if all_products_list:
            self._save_data(all_products_list, output_file=output_path)
            logger.info(f"爬蟲完成！所有資料已儲存至：{output_path}")
        else:
            # 即使沒結果也建立空 CSV，讓後續流程不會因找不到檔案而失敗
            logger.warning("爬蟲完成，但沒有找到任何商品。建立空白 CSV。")
            pd.DataFrame().to_csv(output_path, index=False, encoding="utf-8-sig")

        return SearchReport(
            failed_numbers={
                card_name: failed
                for card_name, targets in targets_by_card.items()
                if (failed := [t.card_number for t in targets if t.card_number in failures])
            },
            reasons=list(dict.fromkeys(failures.values())),
            details_failed=details_failed,
            broken_products=self._broken_products,
        )
