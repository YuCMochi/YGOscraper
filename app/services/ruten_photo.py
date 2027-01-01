"""
app/services/ruten_photo.py - 露天商品圖的網址，以及檢查商品有沒有自己的圖
========================================================================
商品圖分在兩個主機，用錯主機或圖片不見時，露天都會給一張預設圖，
並用 x-fallback 標頭註明。狀態碼可能是 200，所以不能只看狀態碼。
只看有沒有圖，不辨識圖片內容。
"""
import logging
import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache

import requests

from app.config import RUTEN_IMAGE_BASE_URL, RUTEN_OLD_IMAGE_BASE_URL

logger = logging.getLogger(__name__)

CONCURRENCY = 5
REQUEST_TIMEOUT = 5  # 單張圖的等待秒數
TOTAL_TIMEOUT = 20  # 全部圖片加起來的等待秒數


def photo_url(image_path: str) -> str:
    """
    把露天 API 給的圖片路徑變成完整網址，已經是完整網址的就不變。

    /c1/、/s6/ 這類開頭放在 a.rimg.com.tw，/g1/ 到 /g5/ 放在 gcs.rimg.com.tw。
    """
    if not image_path.startswith("/"):
        return image_path
    is_old = re.match(r"/[cs]\d+/", image_path)
    return (RUTEN_OLD_IMAGE_BASE_URL if is_old else RUTEN_IMAGE_BASE_URL) + image_path


@lru_cache(maxsize=10000)  # 重新計算時不必再查一次。查詢失敗會丟出例外，不會記住
def _is_missing(image_url: str) -> bool:
    if not image_url:
        return True
    # 露天的圖片伺服器對 HEAD 一律回 404，只能用 GET；stream 讓內容不必下載
    with requests.get(photo_url(image_url), stream=True, timeout=REQUEST_TIMEOUT) as response:
        if response.status_code == 404 or "x-fallback" in response.headers:
            return True
        response.raise_for_status()  # 其他錯誤碼看不出有沒有圖
        return False


def check_photos(image_urls: Iterable[str]) -> tuple[set[str], set[str]]:
    """
    檢查商品有沒有自己的圖。

    Returns:
        （沒有圖的網址, 無法檢查的網址）。連不上、伺服器出錯或來不及檢查的
        都算無法檢查
    """
    executor = ThreadPoolExecutor(max_workers=CONCURRENCY)
    checks = {executor.submit(_is_missing, url): url for url in set(image_urls)}
    done, unfinished = wait(checks, timeout=TOTAL_TIMEOUT)
    executor.shutdown(wait=False, cancel_futures=True)

    failed = {check for check in done if check.exception()}
    unknown = {checks[check] for check in failed | unfinished}
    if unknown:
        logger.warning(f"{len(unknown)} 張商品圖無法檢查")
    return {checks[check] for check in done - failed if check.result()}, unknown
