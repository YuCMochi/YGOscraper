"""
app/services/ruten_photo.py - 檢查露天商品有沒有自己的商品圖
============================================================
圖片不見時，露天仍回傳 200 和一張預設圖，並用 x-fallback 標頭註明，
所以不能只看狀態碼。只看有沒有圖，不辨識圖片內容。
"""
import logging
from urllib.parse import urljoin

import requests

from app.config import RUTEN_IMAGE_BASE_URL

logger = logging.getLogger(__name__)

TIMEOUT = 10


def has_photo(image_url: str) -> bool:
    """
    商品有沒有自己的圖。連不上圖片伺服器時當成有圖，避免網路問題影響全部商品。

    Args:
        image_url: 爬蟲抓到的圖片網址，可能是完整網址或只有路徑
    """
    if not image_url:
        return False
    try:
        # 露天的圖片伺服器對 HEAD 一律回 404，只能用 GET；stream 讓內容不必下載
        with requests.get(
            urljoin(RUTEN_IMAGE_BASE_URL, image_url), stream=True, timeout=TIMEOUT
        ) as response:
            return response.status_code != 404 and "x-fallback" not in response.headers
    except requests.RequestException as e:
        logger.warning(f"無法檢查商品圖 {image_url}: {e}")
        return True
