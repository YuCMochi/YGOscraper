"""
app/services/site_errors.py - 把 requests 的錯誤變成使用者看得懂的說明
======================================================================
Konami 和 GitHub（salix5 的卡片資料）共用。露天用的是 aiohttp，說明寫在 ruten_scraper.py。
"""
import requests
from urllib3.exceptions import ReadTimeoutError


def describe_request_error(site: str, error: requests.RequestException) -> str:
    """說明連線失敗的原因，例如「Konami 官網太久沒有回應」。"""
    # 中英文之間要空格
    padded = f" {site} " if site[-1].isascii() else f" {site}"
    return _describe(padded, error).strip().replace(" ，", "，")


def _describe(site: str, error: requests.RequestException) -> str:
    # 重試多次後，讀取逾時會包在 ConnectionError 裡面
    cause = getattr(error.args[0], "reason", None) if error.args else None
    if isinstance(error, requests.Timeout) or isinstance(cause, ReadTimeoutError):
        return f"{site}太久沒有回應"
    if isinstance(error, requests.exceptions.RetryError):
        return f"連不上{site}，對方的伺服器發生錯誤"
    status = error.response.status_code if error.response is not None else None
    if status in (403, 429):
        return f"{site}暫時不接受查詢，請過一段時間再試"
    if status in (404, 410):
        return f"{site}上找不到資料，可能已經搬移"
    if status:
        return f"連不上{site}，對方的伺服器發生錯誤（{status}）"
    return f"連不上{site}"
