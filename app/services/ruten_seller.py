"""
app/services/ruten_seller.py - 從賣場連結找出賣家
==================================================
商品資料用數字的賣家 ID，賣場網址用的卻是賣家帳號，所以要向露天查詢。
"""
import re
from urllib.parse import parse_qs, urlsplit

import requests

from app.config import RUTEN_ITEMS_API_BASE_URL

REQUEST_TIMEOUT = 15
_HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}


class SellerNotFoundError(Exception):
    """看不懂輸入的內容，或露天沒有這個賣家。"""


class RutenUnavailableError(Exception):
    """連不上露天，或露天回傳的內容不對。"""


def _get_json(path: str) -> dict:
    try:
        response = requests.get(
            f"{RUTEN_ITEMS_API_BASE_URL}/{path}", headers=_HEADERS, timeout=REQUEST_TIMEOUT
        )
        # 查無賣家時，露天回傳 400 和 JSON 說明
        if response.status_code != 400:
            response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as e:
        raise RutenUnavailableError("露天目前無法查詢，請稍後再試") from e


def _parse(text: str) -> tuple[str, str]:
    """回傳（種類, 內容），種類是 "id"、"account" 或 "item"。"""
    text = text.strip()
    # 從 app 分享時，連結前面會有其他文字
    if link := re.search(r"(?:https?://)?(?:\w+\.)*ruten\.com\.tw/\S*", text):
        url = urlsplit(re.sub(r"^(?:https?://)?", "https://", link[0]))
        # 商品編號是一長串數字，分享的網址前面可能還有追蹤參數
        if url.path.startswith(("/item/", "/goods/")) and (
            match := re.search(r"(?<!\d)(\d{11,})(?!\d)", f"{url.path}?{url.query}")
        ):
            return "item", match[1]
        if match := re.match(r"/store/([\w.-]+)", url.path, re.ASCII):
            return "account", match[1]
        text = parse_qs(url.query).get("s", [""])[0] if url.path.startswith("/user/") else ""
        if re.fullmatch(r"[\w.-]+", text, re.ASCII):
            return "account", text
    elif re.fullmatch(r"\d+", text, re.ASCII):
        return "id", text
    elif re.fullmatch(r"[\w.-]+", text, re.ASCII):
        return "account", text
    raise SellerNotFoundError("看不懂這個連結，請貼上露天的賣場或商品網址")


def lookup(text: str) -> dict:
    """
    用賣場連結、商品連結、賣家帳號或賣家 ID 找出賣家。

    Returns:
        {"seller_id", "store_name"}。輸入賣家 ID 時不連線，店名是空字串
    Raises:
        SellerNotFoundError, RutenUnavailableError
    """
    kind, value = _parse(text)
    if kind == "id":
        return {"seller_id": value, "store_name": ""}
    try:
        if kind == "item":
            items = _get_json(f"items/v2/list?gno={value}&level=simple")["data"]
            if not items:
                raise SellerNotFoundError("露天找不到這件商品，請改貼賣場網址")
            return {"seller_id": str(items[0]["ctrl_rowid"]), "store_name": items[0]["store_name"] or ""}
        result = _get_json(f"users/v1/index.php/{value}/storeinfo")
        if result["status"] != "success":
            raise SellerNotFoundError("露天找不到這個賣家，請確認網址或帳號")
        return {
            "seller_id": str(result["data"]["user_id"]),
            "store_name": result["data"]["store_name"] or "",
        }
    except (KeyError, TypeError) as e:
        raise RutenUnavailableError("露天回傳的賣家資料格式變了，需要更新程式") from e
