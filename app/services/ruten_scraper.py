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
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Dict, List

import aiohttp
import pandas as pd
import requests
from fake_useragent import UserAgent
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.config import (
    RUTEN_API_BASE_URL,
    RUTEN_BASE_URL,
    RUTEN_IMAGE_BASE_URL,
    RUTEN_ITEMS_API_BASE_URL,
)
from app.services.shipping import parse_deliver_way

# 設定日誌
logger = logging.getLogger(__name__)

# 基本設定
BASE_URL = RUTEN_API_BASE_URL
IMAGE_BASE_URL = RUTEN_IMAGE_BASE_URL
DEFAULT_TIMEOUT = 10       # 預設連線超時秒數
DEFAULT_RETRY_DELAY = 1    # 重試連線前的等待秒數
MAX_RETRIES = 3            # 最大重試次數
ITEMS_PER_PAGE = 110       # 每次搜尋抓取的商品數量
DETAIL_CONCURRENCY = 3     # items/v2 同時查詢的批次數
DETAIL_BATCH_SIZE = 20     # items/v2 每次查詢的商品數量（實測 20 筆可用）
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/91.0.4472.124 Safari/537.36"
)
MAX_CONCURRENT_REQUESTS = 10  # 同一時間最多發送幾個請求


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
        self.session = requests.Session()
        self.ua = UserAgent()

        # 設定連線重試策略，網路不穩時會自動重試
        retry_strategy = Retry(
            total=MAX_RETRIES,
            backoff_factor=0.5,
            status_forcelist=[500, 502, 503, 504],
            allowed_methods=["GET", "POST"],
        )
        adapter = HTTPAdapter(
            max_retries=retry_strategy, pool_connections=100, pool_maxsize=100
        )
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

        # 建立商品圖片資料夾
        self.image_dir = "product_images"
        if not os.path.exists(self.image_dir):
            os.makedirs(self.image_dir)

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

    async def _search_products_async(
        self, keyword: str, limit: int = ITEMS_PER_PAGE, offset: int = 1
    ) -> tuple:
        """
        [非同步] 搜尋商品。

        Args:
            keyword: 搜尋關鍵字
            limit: 數量限制
            offset: 頁數偏移量

        Returns:
            tuple: (搜尋結果 dict, 實際可用數量)
        """
        url = f"{BASE_URL}/search/v3/index.php/core/prod"
        params = {
            "q": keyword,
            "type": "direct",
            "sort": "rnk/dc",
            "limit": limit,
            "offset": offset,
        }

        async with aiohttp.ClientSession() as session:
            try:
                async with session.get(
                    url,
                    params=params,
                    headers=self._get_headers(),
                    timeout=DEFAULT_TIMEOUT,
                ) as response:
                    result = await response.json()
                    if result and "TotalRows" in result:
                        total_rows = result["TotalRows"]
                        if total_rows < limit:
                            logger.info(
                                f"搜尋結果只有 {total_rows} 個商品，調整爬取數量"
                            )
                            return result, total_rows
                    return result, limit
            except Exception as e:
                logger.error(f"搜尋商品時發生錯誤: {e}")
                return None, 0

    async def _get_product_details_async(self, product_ids: List[str]) -> Dict:
        """[非同步] 取得商品的詳細資訊"""
        if isinstance(product_ids, list):
            product_ids = ",".join(product_ids)

        url = f"{BASE_URL}/prod/v2/index.php/prod"
        params = {"id": product_ids}

        async with aiohttp.ClientSession() as session:
            try:
                async with session.get(
                    url,
                    params=params,
                    headers=self._get_headers(),
                    timeout=DEFAULT_TIMEOUT,
                ) as response:
                    return await response.json()
            except Exception as e:
                logger.error(f"獲取商品詳情時發生錯誤: {e}")
                return None

    def _extract_product_data(self, product: Dict) -> Dict:
        """從原始資料中提取我們需要的欄位"""
        try:
            # 只在 items/v2 查詢失敗時使用；正常情況會由 _apply_item_detail 覆蓋。
            # 有選項的商品（SpecActive=R），StockQty 已經是剩餘數量，不能再扣 SoldQty。
            remaining_stock = product.get("StockQty", 0)
            if product.get("SpecActive") != "R":
                remaining_stock -= product.get("SoldQty", 0)

            price_range = product.get("PriceRange", [0])
            price = (
                int(price_range[0])
                if price_range and price_range[0] is not None
                else 0
            )

            alt_price = (
                bool(price_range)
                and len(price_range) > 1
                and price_range[0] != price_range[-1]
            )

            shipping_cost = product.get("ShippingCost")
            shipping_cost = int(shipping_cost) if shipping_cost is not None else 0

            image_url = product.get("Image", "")

            return {
                "product_id": product.get("ProdId", ""),
                "product_name": product.get("ProdName", ""),
                "seller_id": product.get("SellerId", ""),
                "price": price,
                "alt_price": alt_price,
                "stock_qty": remaining_stock,
                "shipping_cost": shipping_cost,
                "shipping_methods": "",  # 空字串 = 未知，計算時改用預設運費
                "option_name": "",
                "post_time": product.get("PostTime", ""),
                "image_url": image_url,
            }
        except Exception as e:
            logger.error(f"處理商品資料時發生錯誤：{e}")
            return None

    async def _fetch_item_details_async(self, product_ids: List[str]) -> Dict[str, dict]:
        """
        [非同步] 分批取得 items/v2 level=detail 資料（運費、剩餘庫存、各選項）。

        回傳 {商品 ID: 詳情}。查詢失敗的商品不會出現在結果中。
        """
        url = f"{RUTEN_ITEMS_API_BASE_URL}/items/v2/list"
        details = {}
        semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

        async def fetch_batch(session: aiohttp.ClientSession, batch: List[str]) -> None:
            params = {"gno": ",".join(batch), "level": "detail"}
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    async with semaphore, session.get(
                        url,
                        params=params,
                        headers=self._get_headers(),
                        timeout=DEFAULT_TIMEOUT,
                    ) as response:
                        response.raise_for_status()
                        result = await response.json()
                    details.update(
                        {str(item["id"]): item for item in result.get("data") or []}
                    )
                    return
                except Exception as e:
                    logger.warning(
                        f"取得 {len(batch)} 筆商品詳情失敗"
                        f"（第 {attempt}/{MAX_RETRIES} 次）: {e!r}"
                    )
                    if attempt < MAX_RETRIES:
                        await asyncio.sleep(DEFAULT_RETRY_DELAY)

        async with aiohttp.ClientSession() as session:
            await asyncio.gather(*(
                fetch_batch(session, product_ids[start:start + DETAIL_BATCH_SIZE])
                for start in range(0, len(product_ids), DETAIL_BATCH_SIZE)
            ))
        return details

    def _apply_item_detail(self, product: Dict, detail: dict) -> None:
        """用 items/v2 的資料覆蓋庫存與運費"""
        # num 是露天計算好的剩餘數量，不需要再扣已售出
        product["stock_qty"] = int(detail.get("num") or 0) if detail.get("available", True) else 0

        if isinstance(detail.get("deliver_way"), dict):
            methods = parse_deliver_way(detail["deliver_way"])
            product["shipping_methods"] = json.dumps(methods)
            if methods:
                product["shipping_cost"] = min(methods.values())

    def _expand_variants(self, parent: Dict, item_detail: dict) -> List[Dict]:
        """
        將 items/v2 level=detail 的 spec_info.specs 展開為多筆獨立商品資料列。
        每筆子商品繼承父商品的 seller_id、image_url、post_time、search_card_name，
        以自己的 spec_price、spec_num 覆蓋，alt_price 設為 False。
        回傳空列表表示無法展開（應保留原始資料列）。
        """
        spec_info = item_detail.get("spec_info")
        # 沒有選項的商品，spec_info 會是空的 list
        specs = spec_info.get("specs") if isinstance(spec_info, dict) else None
        if not specs:
            return []

        variants = []
        for spec_id, spec in specs.items():
            if spec.get("spec_status") != "Y":
                continue
            # 兩層選項：上層只是分類，真正可買的是下層
            if spec.get("childs"):
                continue
            option_name = spec["spec_name"]
            spec_parent = specs.get(spec.get("parent_id"))
            if spec_parent:
                option_name = f"{spec_parent['spec_name']} {option_name}"
            variant = {
                "product_id": f"{parent['product_id']}_{spec_id}",
                "product_name": f"{parent['product_name']} [{option_name}]",
                "seller_id": parent["seller_id"],
                "price": int(spec.get("spec_price", 0)),
                "alt_price": False,
                "stock_qty": int(spec.get("spec_num", 0)),
                "shipping_cost": parent["shipping_cost"],
                "shipping_methods": parent.get("shipping_methods", ""),
                "option_name": option_name,
                "post_time": parent["post_time"],
                "image_url": parent["image_url"],
            }
            if "search_card_name" in parent:
                variant["search_card_name"] = parent["search_card_name"]
            variants.append(variant)
        return variants

    async def _process_products_async(
        self, keyword: str, max_pages: int = 999
    ) -> List[Dict]:
        """[非同步] 主要處理流程：搜尋 → 取得詳情 → 整理資料"""
        all_products = []
        page = 1

        while page <= max_pages:
            try:
                offset = (page - 1) * ITEMS_PER_PAGE + 1
                logger.info(f"正在處理關鍵字 '{keyword}' 的第 {page} 頁")

                # 搜尋商品
                search_result, available_items = await self._search_products_async(
                    keyword, limit=ITEMS_PER_PAGE, offset=offset
                )
                if (
                    not search_result
                    or "Rows" not in search_result
                    or not search_result["Rows"]
                ):
                    logger.info(f"關鍵字 '{keyword}' 在第 {page} 頁沒有更多結果了。")
                    break

                # 拿到所有商品 ID
                product_ids = [row["Id"] for row in search_result["Rows"]]

                # 取得詳細資訊
                product_details = await self._get_product_details_async(product_ids)
                if not product_details:
                    break

                # 多工處理資料轉換
                page_products = []
                with ThreadPoolExecutor(max_workers=MAX_CONCURRENT_REQUESTS) as executor:
                    futures = [
                        executor.submit(self._extract_product_data, product)
                        for product in product_details
                    ]
                    for future in as_completed(futures):
                        product_data = future.result()
                        if product_data:
                            page_products.append(product_data)

                # 補上真正的剩餘庫存與各寄送方式運費，並展開有複數選項的商品（含各選項同價的）
                details = await self._fetch_item_details_async(
                    [product["product_id"] for product in page_products]
                )
                for product in page_products:
                    item_detail = details.get(product["product_id"])
                    if item_detail:
                        self._apply_item_detail(product, item_detail)
                    variants = self._expand_variants(product, item_detail) if item_detail else []
                    if variants:
                        all_products.extend(variants)
                    else:
                        if product.get("alt_price"):
                            logger.warning(
                                f"商品 {product.get('product_id')} 選項展開失敗，保留原始資料列"
                            )
                        all_products.append(product)

                # 如果這頁不滿，代表沒有下一頁了
                if len(search_result["Rows"]) < ITEMS_PER_PAGE:
                    break

                page += 1
                await asyncio.sleep(0.5)

            except Exception as e:
                logger.error(
                    f"處理關鍵字 '{keyword}' 的第 {page} 頁時發生錯誤: {e}"
                )
                break

        return all_products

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

    async def run(self, cart_path: str, output_path: str) -> None:
        """
        執行完整的露天拍賣爬蟲流程。

        依序：
        1. 讀取購物車設定
        2. 逐一搜尋購物車中的卡片
        3. 儲存結果為 CSV

        Args:
            cart_path: 購物車 JSON 路徑
            output_path: 輸出 CSV 路徑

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

        # 2. 逐一搜尋購物車中的卡片
        all_products_list = []

        for item in shopping_cart:
            card_name = item.get("card_name_zh")
            target_card_numbers = item.get("target_card_numbers", [])

            if not card_name or not target_card_numbers:
                continue

            for target_card_number in target_card_numbers:
                # target_card_numbers 可能是純字串 "DABL-JP035"
                # 或是字典 {"card_number": "DABL-JP035", "rarity_name": "...", ...}
                if isinstance(target_card_number, dict):
                    card_number_str = target_card_number.get("card_number", "")
                else:
                    card_number_str = str(target_card_number)

                if not card_number_str:
                    continue

                logger.info(f"開始搜尋卡片：{card_name}, ID: {card_number_str}")

                # 限制最多 5 頁，避免抓太久
                products = await self._process_products_async(
                    card_number_str, max_pages=5
                )

                # 標記這是哪張卡片的搜尋結果
                for product in products:
                    product["search_card_name"] = card_name

                all_products_list.extend(products)

        # 3. 儲存結果
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        if all_products_list:
            self._save_data(all_products_list, output_file=output_path)
            logger.info(f"爬蟲完成！所有資料已儲存至：{output_path}")
        else:
            # 即使沒結果也建立空 CSV，讓後續流程不會因找不到檔案而失敗
            logger.warning("爬蟲完成，但沒有找到任何商品。建立空白 CSV。")
            pd.DataFrame().to_csv(output_path, index=False, encoding="utf-8-sig")
