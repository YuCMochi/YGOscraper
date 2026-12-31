"""
app/services/calculator_service.py - 最佳購買組合計算服務
==========================================================
從根目錄 caculator.py 重構而來，封裝為 PurchaseOptimizer 類別。
修正歷史拼字錯誤：caculator → calculator

功能：使用 PuLP（線性規劃）找出最省錢的購買方案。
目標函數：商品總價 + 運費 = 最小化
"""
import datetime
import json
import logging
import os

import pandas as pd
import pulp

from app.services.cleaner_service import (
    JUDGED_FILENAME,
    NOT_CHOICE_SELLER,
    UNKNOWN_CHOICE_SELLER,
)
from app.services.shipping import STORE_METHODS, describe_methods, filter_accepted
from app.services.version_matcher import UNCLEAR

# 設定日誌
logger = logging.getLogger(__name__)

# 市場資料 CSV 的欄位
NUMBER_COLUMNS = ("price", "stock_qty", "shipping_cost")
TEXT_COLUMNS = (
    "search_card_name", "product_id", "product_name", "seller_id", "shipping_methods",
    "option_name", "post_time", "image_url", "warnings", "store_name", "seller_account",
)


class PurchaseOptimizer:
    """
    購買方案最佳化計算器。

    使用 PuLP 線性規劃求解器，在所有可能的購買組合中
    找到「商品總價 + 運費」最低的方案。

    使用方法：
        optimizer = PurchaseOptimizer()
        optimizer.optimize(
            cart_path="data/project/cart.json",
            input_csv="data/project/cleaned_ruten_data.csv",
            output_log="data/project/caculate.log",
            output_json="data/project/plan.json"
        )
    """

    def _load_shopping_cart(self, cart_path: str) -> tuple:
        """
        讀取購物車設定，了解使用者想買什麼。

        Args:
            cart_path: 購物車 JSON 檔案路徑

        Returns:
            tuple: (needed_cards, shipping_fee, min_purchase_limit)
                - needed_cards: {卡片名稱: 需要數量}
                - shipping_fee: 預設運費
                - min_purchase_limit: 賣家最低消費門檻
        """
        logger.info(f"正在讀取購物車設定: {cart_path}...")
        with open(cart_path, "r", encoding="utf-8") as f:
            cart_data = json.load(f)

        # 建立需求清單：{卡片名稱: 需要數量}
        # 同一張卡可能有多筆（舊購物車、手動新增），數量要相加而不是覆蓋
        needed_cards = {}
        for item in cart_data["shopping_cart"]:
            name = item["card_name_zh"]
            needed_cards[name] = needed_cards.get(name, 0) + item["required_amount"]

        settings = cart_data.get("global_settings", {})
        cart_s = cart_data.get("cart_settings", {})

        # 兩層設定合併（v0.4.0）：cart_settings 有值就覆蓋 global_settings
        shipping_fee = cart_s.get("shipping_cost") if cart_s.get("shipping_cost") is not None else settings.get("default_shipping_cost", 60)
        min_purchase_limit = cart_s.get("min_purchase") if cart_s.get("min_purchase") is not None else settings.get("min_purchase_limit", 0)

        logger.info(f"預設運費: {shipping_fee} 元")
        if min_purchase_limit > 0:
            logger.info(f"賣家最低消費限制: {min_purchase_limit} 元")

        logger.info("本次購物清單:")
        for name, amount in needed_cards.items():
            logger.info(f"  - {name} (需 {amount} 張)")

        return needed_cards, shipping_fee, min_purchase_limit

    def _apply_shipping_settings(self, market_data: list, cart_path: str) -> list:
        """
        套用使用者的取貨設定：
        - 只留可接受的取貨方式，賣家都不支援的商品就不列入（運費未知的商品無法判斷，照樣列入）
        - 專案設定填了運費時，所有賣家都用該金額，不看實際運費
        """
        with open(cart_path, "r", encoding="utf-8") as f:
            cart_data = json.load(f)
        cart_s = cart_data.get("cart_settings", {})
        # 舊購物車沒有這個設定，視為全部接受
        accepted = cart_s.get("accepted_shipping") or cart_data.get("global_settings", {}).get(
            "accepted_shipping", ["store", "post", "home"]
        )

        listings = []
        for listing in market_data:
            methods = filter_accepted(listing["shipping_methods"], accepted)
            if methods or not listing["shipping_methods"]:
                listings.append({**listing, "shipping_methods": methods})
        logger.info(f"已排除 {len(market_data) - len(listings)} 筆不支援所選取貨方式的商品。")

        has_fixed_fee = cart_s.get("shipping_cost") is not None
        for listing in listings:
            # 抓不到運費時用預設值計算，也不知道賣家支援哪些方式，結果頁要提醒使用者
            listing["shipping_unknown"] = not listing["shipping_methods"] and not has_fixed_fee
            if has_fixed_fee:
                listing["shipping_methods"] = {}
        return listings

    def _load_market_data(self, needed_cards: dict, market_data_path: str) -> list:
        """
        讀取清理後的市場資料 CSV。

        Args:
            needed_cards: 需求清單 {卡片名稱: 數量}
            market_data_path: 清理後的 CSV 路徑

        Returns:
            list: 有效商品的 dict 列表

        Raises:
            FileNotFoundError: 找不到市場資料檔案
        """
        logger.info(f"正在讀取市場行情資料: {market_data_path}...")

        if not os.path.exists(market_data_path):
            raise FileNotFoundError(f"找不到市場資料檔案: {market_data_path}")

        # 文字欄位照原文讀取：ID 不會變成科學記號，空值是空字串而不是 NaN（不能寫進 JSON）
        df = pd.read_csv(
            market_data_path,
            dtype=dict.fromkeys(TEXT_COLUMNS, str),
            keep_default_na=False,
            na_values=dict.fromkeys(NUMBER_COLUMNS, ""),
        )
        # 露天完全搜不到時，爬蟲寫的是沒有商品欄位的空檔案
        if df.empty:
            return []

        # 只保留我們需要的卡片資料
        market_data = df[df["search_card_name"].isin(needed_cards.keys())].copy()

        # 過濾掉庫存是 0 的無效商品
        original_count = len(market_data)
        market_data = market_data[market_data["stock_qty"] > 0]
        filtered_count = len(market_data)

        if original_count > filtered_count:
            logger.info(f"已過濾掉 {original_count - filtered_count} 筆無庫存商品。")

        # 幫每個商品加上唯一編號
        market_data["listing_id"] = market_data.index

        # 轉成字典列表格式
        card_listings = market_data.to_dict("records")

        # CSV 中的 shipping_methods 是 JSON 字串；空值（未知）或舊版 CSV 沒有此欄位
        for listing in card_listings:
            raw_methods = listing.get("shipping_methods")
            listing["shipping_methods"] = json.loads(raw_methods) if raw_methods else {}

        logger.info(f"有效商品數量: {len(card_listings)} 筆。")

        return card_listings

    def _count_left_out(self, market_data_path: str) -> dict:
        """
        數每張卡有幾件還有庫存、但沒有列入計算的商品，缺卡時要告訴使用者。

        Returns:
            {卡片名稱: {"unclear_listings": 無法判斷版本,
                        "not_choice_listings": 只因為不是露天心選賣家,
                        "unknown_choice_listings": 查不到是不是露天心選賣家}}，0 件的不列
        """
        path = os.path.join(os.path.dirname(market_data_path), JUDGED_FILENAME)
        if not os.path.exists(path):
            return {}
        df = pd.read_csv(path)
        if df.empty:
            return {}
        df = df[df["stock_qty"] > 0]
        unknown_choice = df["reason"] == UNKNOWN_CHOICE_SELLER
        counts = {}
        for key, rows in (
            ("unclear_listings", df[(df["verdict"] == UNCLEAR) & ~unknown_choice]),
            ("not_choice_listings", df[df["reason"] == NOT_CHOICE_SELLER]),
            ("unknown_choice_listings", df[unknown_choice]),
        ):
            for card, n in rows["search_card_name"].value_counts().items():
                counts.setdefault(card, {})[key] = int(n)
        return counts

    def _shipping_options(
        self, data: list, seller_indices: list, shipping_fee: int
    ) -> list:
        """
        列出向一個賣家下單時可選的寄送方案。

        露天預設的合併運費是「同一寄送方式中，單品最高的運費」，所以每個方案是
        (寄送方式, 運費上限)，只能裝運費不超過上限的商品。

        有超商取貨的商品優先用超商，所以郵寄、宅配等方案要買了「不能寄超商、但這個方案能寄」
        的商品才能用；這時同賣家的其他商品可以一起寄，合併成一個包裹。

        Returns:
            list: [{"cost": 運費, "items": 可寄的商品索引, "methods": 寄送方式代碼,
                    "requires": 至少要買其中一件才能用這個方案的商品索引，None 代表沒有限制}]
        """
        known_methods = {
            m for i in seller_indices for m in (data[i].get("shipping_methods") or {})
        }
        # 運費未知的商品：視為可用該賣家的任何方式寄送，運費用預設值
        unknown = dict.fromkeys(known_methods or {""}, shipping_fee)
        fees = {i: data[i].get("shipping_methods") or unknown for i in seller_indices}
        no_store_items = {i for i, f in fees.items() if not STORE_METHODS & f.keys()}

        options = {}  # (可寄的商品, 運費, 是否超商) → 寄送方式
        for method in known_methods or {""}:
            for cost in {f[method] for f in fees.values() if method in f}:
                items = frozenset(
                    i for i, f in fees.items() if method in f and f[method] <= cost
                )
                key = (items, cost, method in STORE_METHODS)
                options.setdefault(key, set()).add(method)

        # 去掉「沒有比較便宜，能寄的商品又比較少」的方案，減少計算量。
        # 超商方案沒有使用限制，不能因為有郵寄方案比較便宜就去掉。
        return [
            {
                "cost": cost,
                "items": items,
                "methods": methods,
                "requires": None if is_store else items & no_store_items,
            }
            for (items, cost, is_store), methods in options.items()
            if not any(
                other != (items, cost, is_store)
                and other[0] >= items
                and other[1] <= cost
                and other[2] >= is_store
                for other in options
            )
        ]

    @staticmethod
    def _run_solver(prob: pulp.LpProblem) -> bool:
        """
        求解（時間限制 300 秒）。有最佳解時回傳 True，條件無法滿足時回傳 False。

        不用 PuLP 內建的 CBC：它的前處理偶爾會把較貴的組合當成最佳解。
        """
        prob.solve(pulp.HiGHS(timeLimit=300, msg=False, gapRel=0.0, gapAbs=0.0))
        if prob.sol_status == pulp.LpSolutionInfeasible:
            return False
        # 逾時時 status 仍是 Optimal，要看 sol_status 才知道是否已確認為最便宜
        if prob.sol_status != pulp.LpSolutionOptimal:
            raise RuntimeError(
                "計算逾時，還沒確認哪個組合最便宜。請減少卡片種類或目標卡號後再試。"
            )
        return True

    def _solve(
        self,
        data: list,
        needed_cards: dict,
        shipping_fee: int,
        min_purchase_limit: int,
        log_path: str,
        output_json_path: str,
        left_out: dict | None = None,
    ) -> dict:
        """
        核心演算法：使用 PuLP（線性規劃）找出最省錢的買法。

        買不齊時不會失敗：先買到最多張，再求最低總價，缺的卡列在 missing_cards。

        Args:
            data: 有效商品列表
            needed_cards: 需求清單
            shipping_fee: 預設運費（商品沒有 shipping_methods 時使用）
            min_purchase_limit: 最低消費門檻
            log_path: 運算日誌輸出路徑
            output_json_path: 結果 JSON 輸出路徑
            left_out: _count_left_out 的結果，附在缺卡資訊裡

        Returns:
            dict: 最佳採購方案（包含 sellers、missing_cards 和 summary）

        Raises:
            RuntimeError: 計算失敗（例如運算超時）
        """
        logger.info("正在計算最佳購買組合（啟動數學模型）...")

        # --- 1. 建立索引 ---
        num_listings = len(data)
        card_to_indices = {}
        seller_to_indices = {}

        for i, item in enumerate(data):
            c_name = item["search_card_name"]
            s_id = item["seller_id"]

            if c_name not in card_to_indices:
                card_to_indices[c_name] = []
            card_to_indices[c_name].append(i)

            if s_id not in seller_to_indices:
                seller_to_indices[s_id] = []
            seller_to_indices[s_id].append(i)

        sellers = list(seller_to_indices.keys())

        # --- 2. 庫存不足的卡片，改成有幾張買幾張 ---
        available = {
            card: min(required, sum(data[i]["stock_qty"] for i in card_to_indices.get(card, [])))
            for card, required in needed_cards.items()
        }

        # --- 3. 設定數學題目（最小化問題）---
        prob = pulp.LpProblem("Card_Optimizer", pulp.LpMinimize)

        # use_seller[賣家ID]: 0=不跟這家買, 1=要跟這家買
        use_seller = pulp.LpVariable.dicts("UseSeller", sellers, cat="Binary")

        # buy_qty[商品ID]: 這個商品要買幾張？（整數，不能是負的）
        buy_qty = pulp.LpVariable.dicts(
            "BuyQty", range(num_listings), lowBound=0, cat="Integer"
        )

        # use_shipping[賣家][方案]: 要不要用這個寄送方案（每選一個就付一次運費）
        shipping_options = {
            s_id: self._shipping_options(data, seller_to_indices[s_id], shipping_fee)
            for s_id in sellers
        }
        use_shipping = {
            s_id: [
                pulp.LpVariable(f"UseShipping_{n}_{k}", cat="Binary")
                for k in range(len(shipping_options[s_id]))
            ]
            for n, s_id in enumerate(sellers)
        }

        # --- 4. 設定規則 (Constraints) ---

        # 規則 A: 每種卡片買到的數量 + 買不到的數量 = 市場上買得到的需求量
        # unmet 平常固定為 0，只有最低消費讓清單買不齊時才放寬（見第 6 步）
        unmet = {
            card: pulp.LpVariable(f"Unmet_{n}", lowBound=0, upBound=0, cat="Integer")
            for n, card in enumerate(available)
        }
        for n, (card, amount) in enumerate(available.items()):
            prob += (
                pulp.lpSum(buy_qty[i] for i in card_to_indices.get(card, [])) + unmet[card]
                == amount,
                f"Fulfill_{n}",
            )

        # 規則 B: 庫存與運費連動
        for s_id in sellers:
            seller_indices = seller_to_indices[s_id]
            seller_var = use_seller[s_id]

            for i in seller_indices:
                # 上限用「庫存和需求量較小者」，避免庫存 999 張這種過大的係數
                stock = min(data[i]["stock_qty"], needed_cards[data[i]["search_card_name"]])
                # 購買量不能超過庫存（同賣家選了多個寄送方案時，下一條的上限會加倍）
                prob += buy_qty[i] <= stock, f"Stock_{i}"
                # 購買量 <= 庫存量 * 是否選了能寄這個商品的方案
                prob += (
                    buy_qty[i] <= stock * pulp.lpSum(
                        var
                        for var, option in zip(use_shipping[s_id], shipping_options[s_id])
                        if i in option["items"]
                    ),
                    f"Link_Stock_Shipping_{i}",
                )

            for var, option in zip(use_shipping[s_id], shipping_options[s_id]):
                prob += var <= seller_var, f"Link_{var.name}_Seller"
                # 郵寄、宅配等方案：要買了不能寄超商的商品才能用
                if option["requires"] is not None:
                    prob += (
                        var <= pulp.lpSum(buy_qty[i] for i in option["requires"]),
                        f"Require_{var.name}",
                    )

        # 規則 C: 最低消費
        if min_purchase_limit > 0:
            for s_id in sellers:
                seller_indices = seller_to_indices[s_id]
                seller_var = use_seller[s_id]
                seller_items_cost = pulp.lpSum(
                    [buy_qty[i] * data[i]["price"] for i in seller_indices]
                )
                prob += (
                    seller_items_cost >= min_purchase_limit * seller_var,
                    f"Min_Purchase_Limit_{s_id}",
                )

        # --- 5. 設定目標：商品總價 + 運費 → 最小化 ---
        items_cost = pulp.lpSum(
            [buy_qty[i] * data[i]["price"] for i in range(num_listings)]
        )
        shipping_total = pulp.lpSum(
            var * option["cost"]
            for s_id in sellers
            for var, option in zip(use_shipping[s_id], shipping_options[s_id])
        )
        total_cost = items_cost + shipping_total
        prob += total_cost

        # --- 6. 開始求解 ---
        if not log_path:
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            log_path = f"data/{timestamp}.log"

        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        logger.info(f"正在記錄計算過程: {log_path}")
        prob.writeLP(log_path)

        if not self._run_solver(prob):
            # 只有最低消費會讓清單買不齊：先求最少缺幾張，再固定缺的張數求最低總價
            for card, var in unmet.items():
                var.upBound = available[card]
            total_unmet = pulp.lpSum(unmet.values())
            prob.setObjective(total_unmet)
            self._run_solver(prob)
            prob += total_unmet == round(pulp.value(total_unmet)), "Fewest_Unmet"
            prob.setObjective(total_cost)
            self._run_solver(prob)

        # --- 7. 輸出結果 ---
        total_price_with_shipping = pulp.value(prob.objective)
        logger.info(
            f"計算成功！最佳總金額（含運費）: ${round(total_price_with_shipping)}"
        )

        # 整理結果轉為 JSON
        final_json_output = {"sellers": {}, "missing_cards": [], "summary": {}}
        for card, required in needed_cards.items():
            blocked = round(unmet[card].varValue)
            out_of_stock = required - available[card]
            if out_of_stock or blocked:
                final_json_output["missing_cards"].append({
                    "card_name_zh": card,
                    "required": required,
                    "missing": out_of_stock + blocked,
                    "out_of_stock": out_of_stock,
                    "below_min_purchase": blocked,
                    "has_listing": available[card] > 0,
                    "unclear_listings": 0,
                    "not_choice_listings": 0,
                    "unknown_choice_listings": 0,
                    **(left_out or {}).get(card, {}),
                })

        temp_sellers = {}
        bought = set()
        for i in range(num_listings):
            # 求解器可能回傳 0.9999999，要四捨五入，不能直接取整數
            quantity = round(buy_qty[i].varValue)
            if quantity > 0:
                bought.add(i)
                listing = data[i]
                seller_id = listing["seller_id"]

                if seller_id not in temp_sellers:
                    temp_sellers[seller_id] = []

                item_details = {
                    "buy_qty": quantity,
                    "search_card_name": listing.get("search_card_name"),
                    "product_id": listing.get("product_id"),
                    "product_name": listing.get("product_name"),
                    "seller_id": seller_id,
                    "price": listing.get("price"),
                    "shipping_cost": listing.get("shipping_cost", shipping_fee),
                    "post_time": listing.get("post_time"),
                    "image_url": listing.get("image_url"),
                    "warnings": listing.get("warnings", ""),
                }
                temp_sellers[seller_id].append(item_details)

        # 計算小計
        all_items_cost = 0
        total_shipping_cost = 0
        sorted_seller_ids = sorted(temp_sellers.keys())

        for seller_id in sorted_seller_ids:
            items = temp_sellers[seller_id]
            seller_items_cost = sum(item["price"] * item["buy_qty"] for item in items)
            all_items_cost += seller_items_cost
            # 運費 0 元的方案即使沒裝東西也不影響總價，求解器可能多選，所以只留有用到的
            chosen = []
            remaining = bought & set(seller_to_indices[seller_id])
            for var, option in zip(use_shipping[seller_id], shipping_options[seller_id]):
                if var.varValue > 0.5 and remaining & option["items"]:
                    chosen.append(option)
                    remaining -= option["items"]
            seller_shipping = sum(option["cost"] for option in chosen)
            total_shipping_cost += seller_shipping
            # 有些商品可能沒查到賣家資料，用查得到的那件
            listings = [data[i] for i in seller_to_indices[seller_id]]
            final_json_output["sellers"][seller_id] = {
                "store_name": next((x["store_name"] for x in listings if x.get("store_name")), ""),
                "seller_account": next(
                    (x["seller_account"] for x in listings if x.get("seller_account")), ""
                ),
                "items": items,
                "items_subtotal": int(seller_items_cost),
                "shipping_cost": int(seller_shipping),
                "shipping_method": " + ".join(
                    describe_methods(option["methods"]) for option in chosen
                ),
                "shipping_estimated": any(
                    data[i].get("shipping_unknown")
                    for i in bought.intersection(seller_to_indices[seller_id])
                ),
            }

        # 總結資訊
        num_sellers = len(temp_sellers)
        final_json_output["summary"] = {
            "total_items_cost": int(all_items_cost),
            "total_shipping_cost": int(total_shipping_cost),
            "grand_total": int(all_items_cost + total_shipping_cost),
            "sellers_count": num_sellers,
        }

        # 寫入 JSON 檔案
        if not output_json_path:
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            output_json_path = f"data/purchase_plan_{timestamp}.json"

        os.makedirs(os.path.dirname(output_json_path), exist_ok=True)

        with open(output_json_path, "w", encoding="utf-8") as f:
            json.dump(final_json_output, f, ensure_ascii=False, indent=4)

        logger.info(f"方案已儲存至: {output_json_path}")
        return final_json_output

    def optimize(
        self,
        cart_path: str,
        input_csv: str,
        output_log: str = None,
        output_json: str = None,
    ) -> dict:
        """
        執行完整的最佳化計算流程。

        依序執行：
        1. 讀取購物車需求
        2. 讀取市場資料
        3. 線性規劃求解

        Args:
            cart_path: 購物車 JSON 路徑
            input_csv: 清理後的市場資料 CSV 路徑
            output_log: 運算日誌輸出路徑（可選）
            output_json: 結果 JSON 輸出路徑（可選）

        Returns:
            dict: 最佳採購方案

        Raises:
            FileNotFoundError: 找不到輸入檔案
            RuntimeError: 計算過程中發生錯誤
        """
        # 載入資料
        needed_cards, shipping_fee, min_purchase_limit = self._load_shopping_cart(
            cart_path
        )
        market_data = self._load_market_data(needed_cards, input_csv)
        market_data = self._apply_shipping_settings(market_data, cart_path)

        # 執行計算
        return self._solve(
            market_data,
            needed_cards,
            shipping_fee,
            min_purchase_limit,
            output_log,
            output_json,
            self._count_left_out(input_csv),
        )
