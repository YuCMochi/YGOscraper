"""
app/services/cleaner_service.py - 爬蟲資料清洗服務
===================================================
從根目錄 clean_csv.py 重構而來，封裝為 DataCleaner 類別。

把露天爬蟲抓下來的每件商品分成符合、不符、無法判斷，並附上原因：
1. 先排除使用者不要或買不到的商品：黑名單賣家、超過 5000 元、eBay 代購、
   含排除關鍵字、沒有可寄送方式、不是露天心選賣家（有開啟時）
2. 其餘交給 version_matcher 判斷是不是目標的卡號、罕貴度和圖案

輸出兩個檔案：
- cleaned_ruten_data.csv：只有「符合」的商品，用來計算最佳組合
- judged_ruten_data.csv：全部商品，多了 verdict、reason、warnings 等欄位，
  讓使用者確認「無法判斷」的商品

使用者確認或排除過的商品，以使用者的決定為準。
"""
import csv
import json
import logging
import os
import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable

from app.services.konami_scraper_service import KonamiScraperService
from app.services.ruten_photo import check_photos
from app.services.shipping import is_overseas
from app.services.version_matcher import (
    MATCH,
    NO,
    UNCLEAR,
    Judgement,
    Target,
    judge_listing,
    normalize,
)

# 設定日誌
logger = logging.getLogger(__name__)

JUDGED_FILENAME = "judged_ruten_data.csv"
JUDGED_FIELDS = [
    "verdict", "reason", "warnings", "matched_card_number", "matched_rarity_id", "decision",
]

# decision 欄位：使用者自己決定的商品，其他商品是空字串
CONFIRMED = "confirmed"
EXCLUDED = "excluded"

# 開啟「只看露天心選」時的原因，缺卡說明會用這兩個字串統計件數
NOT_CHOICE_SELLER = "不是露天心選賣家"
UNKNOWN_CHOICE_SELLER = "查不到是不是露天心選賣家"

# 價格和同版本的中位數差這麼多倍就提醒；件數太少時中位數不可靠
PRICE_OUTLIER_RATIO = 4
PRICE_OUTLIER_MIN_COUNT = 4


def _parse_targets(card_numbers: list) -> list[Target]:
    """把購物車的目標卡號轉成 Target。舊購物車的卡號是純字串，沒有罕貴度。"""
    infos = [raw if isinstance(raw, dict) else {"card_number": raw} for raw in card_numbers]
    return [
        Target(info["card_number"], str(info.get("rarity_id") or ""), info.get("art") or "")
        for info in infos
        if info.get("card_number")
    ]


def can_confirm(row: dict) -> bool:
    """
    「無法判斷」的商品，能不能由使用者確認後列入計算。

    確認只代表「就是這張卡」，解決不了價格不明（總價會算錯）和查不到是不是露天心選。
    """
    return row.get("alt_price") != "True" and row["reason"] != UNKNOWN_CHOICE_SELLER


class DataCleaner:
    """
    爬蟲資料清洗服務。

    使用方法：
        cleaner = DataCleaner()
        cleaner.clean(
            input_csv="data/project/ruten_data.csv",
            output_csv="data/project/cleaned_ruten_data.csv",
            cart_path="data/project/cart.json"
        )
    """

    def __init__(
        self,
        get_versions: Callable[[int], list[dict]] | None = None,
        check_photos: Callable[[Iterable[str]], tuple[set[str], set[str]]] = check_photos,
    ):
        """
        Args:
            get_versions: 用 Konami 編號查卡片所有版本的函式，預設用本機快取，沒有才連線
            check_photos: 從圖片網址中找出（沒有圖的, 無法檢查的），預設向露天查詢
        """
        self._check_photos = check_photos
        self._get_versions = get_versions or KonamiScraperService().get_versions

    def _load_versions(self, cids: set[int]) -> tuple[list[dict], str]:
        """
        查出卡片的所有版本。

        回傳（版本, 查詢失敗的原因）。失敗時少了版本，改用標題寫的罕貴度比對。
        """
        versions = []
        failure = ""
        for cid in sorted(cids):
            try:
                versions.extend(self._get_versions(cid))
            except Exception as e:
                logger.warning(f"查詢 Konami 編號 {cid} 的版本失敗: {e}")
                failure = str(e)
        return versions, failure

    def _find_exclusion(
        self, row: dict, exclude_sellers: list[str], exclude_keywords: list[str]
    ) -> str:
        """回傳使用者不要或買不到這件商品的原因，沒有就回傳空字串。"""
        product_name = row.get("product_name", "")
        if row.get("seller_id") in exclude_sellers:
            return "封鎖的賣家"
        try:
            if float(row.get("price", 0)) > 5000:
                return "超過 5000 元"
        except (ValueError, TypeError):
            pass  # 價格不是數字就保留
        if is_overseas(product_name, row.get("image_url") or ""):
            return "eBay 代購，運費高且久"
        for keyword in exclude_keywords:
            if keyword in product_name:
                return f"含排除關鍵字「{keyword}」"
        # 空值代表運費未知，要保留
        if row.get("shipping_methods") == "{}":
            return "沒有可寄送的方式"
        return ""

    def _find_name_warnings(self, title: str, card_name: str, other_names: list[str]) -> list[str]:
        """
        檢查卡號和卡名有沒有矛盾。

        賣家常用俗稱（例如灰流麗寫成灰流晴），所以只提醒，不影響判斷。
        """
        title, card_name = normalize(title), normalize(card_name)
        warnings = []
        pairs = {card_name[i:i + 2] for i in range(len(card_name) - 1)}
        if pairs and not any(pair in title for pair in pairs):
            warnings.append("標題沒有出現卡名，請確認卡號沒有寫錯")
        others = [
            name for name in other_names
            if normalize(name) in title and normalize(name) not in card_name
        ]
        if others:
            warnings.append(f"標題還寫了別張卡：{'、'.join(others)}")
        return warnings

    def _apply_photo_checks(self, rows: list[dict]) -> None:
        """標題沒寫是哪種圖案時，沒有商品圖的改判為無法判斷，圖無法檢查的加上提醒。"""
        if not rows:
            return
        missing, unknown = self._check_photos({row.get("image_url") or "" for row in rows})
        for row in rows:
            if (row.get("image_url") or "") in missing:
                row.update(
                    verdict=UNCLEAR,
                    reason="沒有寫是不是異圖，也沒有商品圖可以確認",
                    matched_card_number="",
                    matched_rarity_id="",
                )
            elif (row.get("image_url") or "") in unknown:
                self._add_warning(row, "無法確認是原圖還是異圖，請看商品圖")

    @staticmethod
    def _apply_confirmations(
        rows: list[dict], confirmed: list[dict], targets_by_name: dict[str, list[Target]]
    ) -> None:
        """
        「無法判斷」但使用者確認過的商品，改判為符合。

        標題或目標卡號和確認時不同就不算數。
        """
        valid = {
            (item["product_id"], item["card_name_zh"], item["product_name"])
            for item in confirmed
            if set(_parse_targets(item["target_card_numbers"]))
            == set(targets_by_name.get(item["card_name_zh"], []))
        }
        for row in rows:
            key = (row.get("product_id"), row.get("search_card_name"), row.get("product_name"))
            if row["verdict"] == UNCLEAR and can_confirm(row) and key in valid:
                row.update(verdict=MATCH, decision=CONFIRMED)

    @staticmethod
    def _add_warning(row: dict, warning: str) -> None:
        row["warnings"] = "；".join(filter(None, [row["warnings"], warning]))

    def _add_price_warnings(self, rows: list[dict]) -> None:
        """「符合」的商品和同版本其他商品的價格差太多時，加上提醒。"""
        groups = defaultdict(list)
        for row in rows:
            if row["verdict"] != MATCH or not row["matched_card_number"]:
                continue
            try:
                price = float(row["price"])
            except (ValueError, TypeError):
                continue
            version = (row["matched_card_number"], row["matched_rarity_id"])
            groups[version].append((price, row))

        for group in groups.values():
            if len(group) < PRICE_OUTLIER_MIN_COUNT:
                continue
            median = statistics.median(price for price, _ in group)
            for price, row in group:
                if price * PRICE_OUTLIER_RATIO < median or price > median * PRICE_OUTLIER_RATIO:
                    self._add_warning(row, f"價格和同版本的中位數 {median:g} 元差很多")

    def clean(self, input_csv: str, output_csv: str, cart_path: str) -> dict[str, str]:
        """
        清理爬蟲抓下來的原始 CSV 資料。

        Args:
            input_csv: 原始 CSV 檔案路徑
            output_csv: 「符合」商品的 CSV 輸出路徑。全部商品的判斷結果會寫到
                同一個資料夾的 judged_ruten_data.csv
            cart_path: 購物車設定檔路徑（用來讀取黑名單與目標卡號）

        Returns:
            {卡名: 原因}，在 Konami 查不到版本、判斷可能比較不準的卡

        Raises:
            FileNotFoundError: 找不到輸入檔案或設定檔
            RuntimeError: 處理過程中發生錯誤
        """
        # 確保輸出目錄存在
        os.makedirs(os.path.dirname(output_csv), exist_ok=True)

        logger.info(f"正在處理檔案: {input_csv}")

        # ============================================================
        # 1. 讀取設定（黑名單與目標卡號）
        # ============================================================
        try:
            with open(cart_path, "r", encoding="utf-8") as f:
                config = json.load(f)
        except FileNotFoundError:
            raise FileNotFoundError(f"找不到設定檔: {cart_path}")
        except json.JSONDecodeError:
            raise RuntimeError(f"設定檔格式不正確: {cart_path}")

        global_settings = config.get("global_settings", {})
        cart_settings = config.get("cart_settings", {})

        # 兩層設定合併（v0.4.0 方案 A）：
        # - 列表型：全域 + 專案 聯集
        # - 數值型：專案有值就覆蓋，None 就用全域
        exclude_keywords = list(set(
            global_settings.get("global_exclude_keywords", []) +
            cart_settings.get("exclude_keywords", [])
        ))
        logger.info(f"排除關鍵字（合併後）: {exclude_keywords}")

        exclude_sellers = list(set(
            global_settings.get("global_exclude_seller", []) +
            cart_settings.get("exclude_seller", [])
        ))
        if exclude_sellers:
            logger.info(f"排除賣家 ID（合併後）: {exclude_sellers}")

        choice_only = cart_settings.get("choice_sellers_only")
        if choice_only is None:
            choice_only = global_settings.get("choice_sellers_only", False)
        exclude_products = set(cart_settings.get("exclude_products", []))

        # 卡片名稱 → 可接受的版本、Konami 編號。同一張卡有多筆時合併
        targets_by_name: dict[str, list[Target]] = {}
        cids_by_name: dict[str, set[int]] = {}
        for item in config.get("shopping_cart", []):
            name = item.get("card_name_zh")
            if not name:
                continue
            targets_by_name.setdefault(name, []).extend(
                _parse_targets(item.get("target_card_numbers", []))
            )
            cids = cids_by_name.setdefault(name, set())
            if item.get("cid"):
                cids.add(int(item["cid"]))

        # ============================================================
        # 2. 逐件判斷
        # ============================================================
        judged_rows = []
        need_photo_rows = []  # 標題沒寫圖案、要有商品圖才算符合的商品
        seen = set()
        versions_by_name: dict[str, list[dict]] = {}
        version_failures: dict[str, str] = {}

        try:
            # 使用 utf-8-sig 以處理可能的 BOM (Byte Order Mark)
            with open(input_csv, "r", encoding="utf-8-sig") as infile:
                reader = csv.DictReader(infile)
                fieldnames = list(reader.fieldnames or [])

                for row in reader:
                    name = row.get("search_card_name", "")
                    if name not in targets_by_name:
                        continue  # 搜尋之後從購物車移除的卡
                    product_id = row.get("product_id")
                    # 用不同卡號搜尋同一張卡，會搜到同一件商品
                    if product_id and (product_id, name) in seen:
                        continue
                    seen.add((product_id, name))

                    option = row.get("option_name") or ""
                    title = row.get("product_name", "")
                    if option:
                        title = title.removesuffix(f" [{option}]")

                    targets = targets_by_name.get(name)
                    decision = EXCLUDED if product_id in exclude_products else ""
                    if decision:
                        judgement = Judgement(NO, "你排除的商品")
                    elif reason := self._find_exclusion(row, exclude_sellers, exclude_keywords):
                        judgement = Judgement(NO, reason)
                    elif row.get("alt_price") == "True":
                        judgement = Judgement(UNCLEAR, "各選項價格不同，但抓不到選項內容")
                    elif not targets:
                        judgement = Judgement(UNCLEAR, "購物車沒有指定這張卡的卡號")
                    else:
                        if name not in versions_by_name:
                            versions_by_name[name], failure = self._load_versions(
                                cids_by_name[name]
                            )
                            if failure:
                                version_failures[name] = failure
                        judgement = judge_listing(
                            title, option, name, targets, versions_by_name[name]
                        )

                    # 最後才看心選，才知道有幾件商品是只因為這個條件而不列入
                    if choice_only and judgement.verdict != NO:
                        if not row.get("is_choice_seller"):
                            judgement = Judgement(UNCLEAR, UNKNOWN_CHOICE_SELLER)
                        elif row["is_choice_seller"] == "False":
                            judgement = Judgement(NO, NOT_CHOICE_SELLER)

                    warnings = []
                    if judgement.verdict != NO:
                        others = [other for other in targets_by_name if other != name]
                        warnings = self._find_name_warnings(f"{title} {option}", name, others)
                    if judgement.warning:
                        warnings.insert(0, judgement.warning)
                    judged_row = {
                        **row,
                        "verdict": judgement.verdict,
                        "reason": judgement.reason,
                        "warnings": "；".join(warnings),
                        "matched_card_number": judgement.card_number,
                        "matched_rarity_id": judgement.rarity_id,
                        "decision": decision,
                    }
                    judged_rows.append(judged_row)
                    if judgement.assumes_original_art:
                        need_photo_rows.append(judged_row)
        except FileNotFoundError:
            raise FileNotFoundError(f"找不到輸入檔案: {input_csv}")
        except Exception as e:
            raise RuntimeError(f"處理 CSV 時發生錯誤: {e}")

        self._apply_photo_checks(need_photo_rows)
        self._apply_confirmations(
            judged_rows, cart_settings.get("confirmed_listings", []), targets_by_name
        )
        self._add_price_warnings(judged_rows)

        # ============================================================
        # 3. 寫入結果檔案
        # ============================================================
        matched_rows = [row for row in judged_rows if row["verdict"] == MATCH]
        judged_csv = os.path.join(os.path.dirname(output_csv), JUDGED_FILENAME)
        try:
            for path, rows in ((output_csv, matched_rows), (judged_csv, judged_rows)):
                with open(path, "w", encoding="utf-8", newline="") as outfile:
                    writer = csv.DictWriter(outfile, fieldnames=fieldnames + JUDGED_FIELDS)
                    writer.writeheader()
                    writer.writerows(rows)
        except Exception as e:
            raise RuntimeError(f"寫入檔案時發生錯誤: {e}")

        unclear_count = sum(row["verdict"] == UNCLEAR for row in judged_rows)
        logger.info(
            f"共 {len(judged_rows)} 件商品：{len(matched_rows)} 件符合、"
            f"{unclear_count} 件無法判斷。結果已儲存至: {output_csv}、{judged_csv}"
        )
        return version_failures
