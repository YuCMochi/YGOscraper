"""
desktop.py - Windows 桌面版的入口
==================================
在背景啟動後端，再用系統內建的 WebView2 開一個視窗顯示前端。
後端只聽 127.0.0.1，連接埠由系統挑沒人用的，不會和其他程式衝突。

開發時不需要這個檔案，照 README 用 start_dev.sh 即可。
"""
import ctypes
import logging
import mimetypes
import os
import socket
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from app.paths import APP_HOME

TITLE = "YGOscraper 遊戲王卡片比價"
# 安裝程式用同一個名稱判斷程式是否正在執行（installer/setup.iss 的 AppMutex）
MUTEX_NAME = "YGOscraper-running"
LOG_PATH = os.path.join(APP_HOME, "logs", "app.log")
FRONTEND_DIR = Path(__file__).resolve().parent / "frontend" / "dist"

logger = logging.getLogger(__name__)


class _Frontend(StaticFiles):
    """前端的網址（例如 /project/123）沒有對應的檔案，要回傳 index.html 讓前端自己處理。"""

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as e:
            if e.status_code != 404 or scope["path"].startswith("/api/"):
                raise
            return await super().get_response("index.html", scope)


def mount_frontend(app: FastAPI, directory: Path = FRONTEND_DIR) -> None:
    # Windows 從登錄檔讀副檔名對應，被其他軟體改過時 .js 會變成 text/plain，畫面會一片空白
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    app.mount("/", _Frontend(directory=directory, html=True))


def _show_error(message: str) -> None:
    MB_ICONERROR = 0x10
    ctypes.windll.user32.MessageBoxW(None, message, TITLE, MB_ICONERROR)


def _is_first_instance() -> bool:
    """程式結束時系統會自動收回 mutex，當掉也不會卡住下次啟動。"""
    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, MUTEX_NAME)
    return ctypes.get_last_error() != ERROR_ALREADY_EXISTS


def _focus_existing_window() -> None:
    SW_RESTORE = 9
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = ctypes.c_void_p
    window = ctypes.c_void_p(user32.FindWindowW(None, TITLE))
    if window:
        user32.ShowWindow(window, SW_RESTORE)
        user32.SetForegroundWindow(window)


def _run() -> None:
    import webview
    from webview.platforms.winforms import is_chromium

    if not is_chromium:
        _show_error("這台電腦缺少 Microsoft Edge WebView2，請重新執行 YGOscraper 安裝檔。")
        return

    # 這兩個環境變數只有 installer/e2e.mjs 會設定
    debug_port = os.environ.get("YGOSCRAPER_DEBUG_PORT")  # 讓測試能操作視窗
    if fake_sites := os.environ.get("YGOSCRAPER_FAKE_SITES"):  # 用假的露天和 Konami 測試
        from app import config

        # 其他模組載入時就會讀這些網址，所以要在 import server 之前改
        config.RUTEN_API_BASE_URL = config.RUTEN_ITEMS_API_BASE_URL = fake_sites
        config.KONAMI_DB_BASE_URL = f"{fake_sites}/konami"

    from server import app

    mount_frontend(app)
    listener = socket.create_server(("127.0.0.1", 0))
    # 沒有主控台時 uvicorn 預設的 log 設定會出錯，改用 main() 設定的檔案
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, timeout_graceful_shutdown=3))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("後端無法啟動")
        time.sleep(0.05)

    port = listener.getsockname()[1]
    webview.settings["REMOTE_DEBUGGING_PORT"] = debug_port
    webview.create_window(TITLE, f"http://127.0.0.1:{port}/", width=1280, height=860)
    webview.start()

    server.should_exit = True
    thread.join(timeout=5)


def main() -> None:
    if not _is_first_instance():
        # 兩個視窗同時改同一份購物車會互相覆蓋，所以只開一個
        _focus_existing_window()
        return

    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=1, encoding="utf-8")],
    )
    exit_code = 0
    try:
        _run()
    except Exception:
        logger.exception("程式無法啟動")
        _show_error(f"程式無法啟動，詳細原因記錄在：\n{LOG_PATH}")
        exit_code = 1
    logging.shutdown()
    # 爬蟲還在跑時，它的執行緒會讓程式關了視窗卻不結束，所以直接結束
    os._exit(exit_code)


if __name__ == "__main__":
    main()
