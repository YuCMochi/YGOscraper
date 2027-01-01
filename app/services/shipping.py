"""
app/services/shipping.py - 露天寄送方式與運費的共用工具
=======================================================
解析 items/v2 的 deliver_way 欄位，並把寄送方式代碼轉成中文名稱。
"""
from typing import Iterable

# 不能用來寄到台灣本島的方式：面交自取（運費 0，會被誤認為免運）、只寄離島
EXCLUDED_METHODS = {"SELF", "ISLAND"}

# 顯示順序即此字典的順序
METHOD_LABELS = {
    "SEVEN": "7-11",
    "FAMI": "全家",
    "HILIFE": "萊爾富",
    "SEVEN_COD": "7-11 取貨付款",
    "FAMI_COD": "全家取貨付款",
    "HILIFE_COD": "萊爾富取貨付款",
    "SELF_SEVEN_COD": "7-11 取貨付款",
    "SELF_FAMI_COD": "全家取貨付款",
    "SELF_HILIFE_COD": "萊爾富取貨付款",
    "POST": "郵寄",
    "POST_IBOX": "i郵箱",
    "R_POSTCOD": "郵局貨到付款",
    "HOUSE": "宅配",
    "TCAT": "黑貓宅急便",
    "MAPLE": "便利帶",  # 送到府的快遞，見 https://www.ruten.com.tw/help/seller/1079/
    "COD": "貨到付款",
}

# 多數使用者偏好超商取貨（見 openspec/specs/architecture-decisions.md 第 1 項）
STORE_METHODS = {m for m in METHOD_LABELS if m.removeprefix("SELF_").startswith(("SEVEN", "FAMI", "HILIFE"))}


# 中華郵政的服務，包括要自己到 i郵箱取件的
POST_METHODS = {"POST", "POST_IBOX", "R_POSTCOD"}


def filter_accepted(methods: dict[str, int], accepted: Iterable[str]) -> dict[str, int]:
    """只留下使用者可接受的取貨方式：store（超商）、post（郵局）、home（宅配和其他送到府的方式）。"""
    def group(method: str) -> str:
        if method in STORE_METHODS:
            return "store"
        return "post" if method in POST_METHODS else "home"

    return {method: fee for method, fee in methods.items() if group(method) in accepted}


def parse_deliver_way(deliver_way: object) -> dict[str, int]:
    """
    取出可寄到台灣本島的寄送方式與運費，例如 {"SEVEN": 60, "POST": 40}。

    海外（eBay 轉賣）商品用的是英文寄送名稱，運費是巢狀 dict，不列入。
    回傳空 dict 代表沒有任何可寄送的方式（例如只能面交）。

    Raises:
        TypeError: 台灣的寄送方式，運費卻不是數字。露天可能改了格式，不能當成沒有這個寄送方式
    """
    if not isinstance(deliver_way, dict):
        return {}
    for method, fee in deliver_way.items():
        known = method in METHOD_LABELS or method in EXCLUDED_METHODS
        if known and (isinstance(fee, bool) or not isinstance(fee, (int, float))):
            raise TypeError(f"{method} 的運費不是數字：{fee!r}")
    return {
        method: int(fee)
        for method, fee in deliver_way.items()
        if method not in EXCLUDED_METHODS and isinstance(fee, (int, float))
    }


def is_overseas(product_name: str, image_url: str) -> bool:
    """是不是 eBay 代購。運費高且久，寄送方式的格式也和一般商品不同。"""
    return "ebay" in product_name.lower() or "ebay" in image_url.lower()


def is_unreadable(deliver_way: object) -> bool:
    """有寄送方式的資料，卻沒有任何認得的代碼，而且不是只能面交或只寄離島。"""
    if not isinstance(deliver_way, dict):
        return bool(deliver_way)
    return not METHOD_LABELS.keys() & deliver_way.keys() and not deliver_way.keys() <= EXCLUDED_METHODS


def describe_methods(methods: Iterable[str]) -> str:
    """把同運費的寄送方式代碼合併成一行中文，例如 "7-11、全家"。"""
    methods = set(methods)
    # 同一家超商的「取貨」與「取貨付款」同價時，只顯示前者
    shown = {m for m in methods if not (m.endswith("_COD") and m.removesuffix("_COD") in methods)}
    labels = [label for method, label in METHOD_LABELS.items() if method in shown]
    labels += sorted(m for m in shown if m and m not in METHOD_LABELS)
    return "、".join(dict.fromkeys(labels))
