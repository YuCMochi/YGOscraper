"""
app/services/konami_scraper.py - Konami 官方資料庫爬蟲
======================================================
從根目錄 konami_scraper.py 搬移而來，移除 CLI 相關程式碼。
保留 KonamiScraper 類別的完整邏輯。

功能：根據 CID（Konami 卡片 ID）爬取該卡片的所有版本卡號與稀有度。
"""
import logging
import random
import re
import time

import requests
from fake_useragent import UserAgent
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.config import KONAMI_DB_BASE_URL, KONAMI_REFERER_URL
from app.services.site_errors import describe_request_error

# 設定日誌格式，方便追蹤程式執行狀況與錯誤
logger = logging.getLogger(__name__)

# 基本設定
MAX_RETRIES = 3  # 最大重試次數
TIMEOUT = 20  # 每次連線的等待秒數


class KonamiError(Exception):
    """Konami 官網連不上或格式改變，訊息會直接顯示給使用者"""


class KonamiUnreachableError(KonamiError):
    """連不上，換一張卡查也不會成功"""


class KonamiScraper:
    """
    Konami 官方卡片資料庫爬蟲。

    使用方法：
        scraper = KonamiScraper()
        versions = scraper.get_versions("4007")
        # versions = [{"card_number": "DABL-JP035", ...}, ...]
    """

    def __init__(self):
        """初始化爬蟲工具，設定 Session 與重試機制，模擬真實使用者行為"""
        self.session = requests.Session()
        self.ua = UserAgent()

        # 設定連線重試策略，當遇到 500, 502, 503, 504 錯誤時自動重試
        retry_strategy = Retry(
            total=MAX_RETRIES,
            backoff_factor=1,  # 每次重試間隔時間 (秒)
            status_forcelist=[500, 502, 503, 504],
            allowed_methods=["GET"],
            respect_retry_after_header=False,  # 對方可能要求等一小時，不能照等
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def _get_headers(self):
        """產生隨機的 User-Agent 與標準標頭，以偽裝成真實瀏覽器"""
        try:
            return {
                "User-Agent": self.ua.random,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                "Accept-Language": "ja,en-US;q=0.7,en;q=0.3",
                "Referer": KONAMI_REFERER_URL,
                "Connection": "keep-alive",
                "Upgrade-Insecure-Requests": "1",
            }
        except Exception as e:
            logger.warning(f"無法產生隨機 User-Agent，使用預設值: {e}")
            return {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
                "Accept-Language": "ja",
            }

    def _get(self, params: dict) -> str:
        """
        抓取 Konami 資料庫的一個頁面。

        Raises:
            KonamiUnreachableError: 連不上或回傳錯誤
        """
        try:
            # 加入隨機延遲 (1~3秒)，避免被伺服器視為惡意攻擊
            time.sleep(random.uniform(1, 3))
            response = self.session.get(
                KONAMI_DB_BASE_URL, params=params, headers=self._get_headers(), timeout=TIMEOUT
            )
            response.raise_for_status()
            return response.text
        except requests.RequestException as e:
            logger.error(f"抓取 Konami 頁面 {params} 時發生錯誤: {e}")
            raise KonamiUnreachableError(describe_request_error("Konami 官網", e)) from e

    def search(self, params: dict) -> str:
        """
        取得搜尋結果頁的 HTML。

        Raises:
            KonamiError: 連不上，或頁面不是預期的格式
        """
        html = self._get(params)
        if "検索結果" not in html:
            raise KonamiError("Konami 搜尋頁的格式變了")
        return html

    def get_versions(self, cid: str) -> list[dict]:
        """
        取得指定 CID 的所有版本，欄位見 parse_html。

        Raises:
            KonamiError: 連不上，或頁面不是預期的格式
        """
        html = self._get({"ope": 2, "cid": cid, "request_locale": "ja"})
        versions = self.parse_html(html)
        # 少數版本可能沒有卡號或罕貴度，但不會全部都沒有
        if versions and not (
            any(v["card_number"] for v in versions) and any(v["rarity_id"] for v in versions)
        ):
            raise KonamiError("Konami 卡片頁的格式變了")
        # 沒有任何版本時，要分辨是真的沒收錄，還是網頁改版讀不到
        if not versions and ('class="card_number"' in html or 'id="update_list"' not in html):
            raise KonamiError("Konami 卡片頁的格式變了")
        return versions

    def parse_html(self, html_content):
        """
        解析 HTML 內容並提取卡片版本資訊。

        Args:
            html_content (str): 網頁 HTML 內容

        Returns:
            list: 包含卡片版本資訊的字典列表
        """
        versions = []

        if not html_content:
            return versions

        # 尋找版本列表區塊 (CardDetail_packlist)
        packlist_match = re.search(
            r"<!-- ///CardDetail_packlist  -->(.*?)<!-- ///",
            html_content,
            re.DOTALL,
        )
        if not packlist_match:
            # 備用方案：某些頁面結構可能不同
            packlist_match = re.search(
                r'<div id="update_list" class="list">(.*?)</div>\s*</div>\s*<!-- \.icon -->',
                html_content,
                re.DOTALL,
            )

        # 決定要搜尋的內容範圍
        content_to_search = packlist_match.group(1) if packlist_match else html_content

        # 尋找每一列 (t_row)，後面可能還有其他 class，例如 "t_row  pack_iid_8"
        row_pattern = re.compile(
            r'<div class="t_row(?:\s[^"]*)?"(.*?)>\s*(.*?)\s*</div>\s*</div>\s*<!-- \.icon -->',
            re.DOTALL,
        )

        for row_match in row_pattern.finditer(content_to_search):
            row_html = row_match.group(2)

            # 提取卡片編號 (Card Number)
            card_num_match = re.search(
                r'<div class="card_number">\s*(.*?)\s*</div>', row_html, re.DOTALL
            )
            card_number = card_num_match.group(1).strip() if card_num_match else ""

            # 提取卡包名稱 (Pack Name)
            pack_name_match = re.search(
                r'<div class="pack_name flex_1"\s*>\s*(.*?)\s*</div>',
                row_html,
                re.DOTALL,
            )
            pack_name = pack_name_match.group(1).strip() if pack_name_match else ""

            # 提取稀有度 ID 與名稱 (Rarity)
            rarity_id = ""
            rarity_name = ""

            rid_match = re.search(r"rid_(\d+)", row_html)
            if rid_match:
                rarity_id = rid_match.group(1)

                # 簡稱位於 <p> 標籤內 (例如 UR)
                p_match = re.search(r"<p>(.*?)</p>", row_html)
                short_name = p_match.group(1).strip() if p_match else ""

                # 完整名稱位於 <span> 標籤內
                span_match = re.search(
                    r"<span[^>]*>\s*(.*?)\s*</span>", row_html, re.DOTALL
                )
                full_name = span_match.group(1).strip() if span_match else ""

                if short_name and full_name:
                    rarity_name = f"{short_name} ({full_name})"
                else:
                    rarity_name = short_name or full_name

            versions.append(
                {
                    "card_number": card_number,
                    "pack_name": pack_name,
                    "rarity_id": rarity_id,
                    "rarity_name": rarity_name,
                }
            )

        return versions
