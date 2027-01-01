"""
tests/unit/test_card_db.py - 本機卡庫：離線、更新失敗、異圖
"""
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.services import card_db as module
from app.services.card_db import CardDatabaseService

# id, alias, 卡名, 效果
CARDS = [
    (89631139, 0, "青眼白龍", "以高攻擊力著稱的傳說之龍。"),
    (89631140, 89631139, "青眼白龍", "以高攻擊力著稱的傳說之龍。"),
    (5405694, 0, "混沌士兵", "儀式怪獸"),
    (5405695, 5405694, "混沌士兵", "通常怪獸"),
    (67712104, 0, "海晶少女 水晶之心", "效果 A"),
    (30933452, 67712104, "海晶少女 藍水晶之心", "效果 B"),
    (64865, 0, "電子界代碼魔術師", "效果 C"),
    (64866, 64865, "電子界代碼魔術師", "效果 C"),
]
CIDS = {"4007": 89631139, "5000": 5405694, "13000": 67712104, "22706": 100256017}


def make_cdb(cards=CARDS) -> bytes:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE datas(id, ot, alias, setcode, type, atk, def, level, race, attribute, category)")
    db.execute("CREATE TABLE texts(id, name, desc)")
    for id_, alias, name, desc in cards:
        db.execute("INSERT INTO datas VALUES(?,3,?,0,17,3000,2500,8,8192,16,0)", (id_, alias))
        db.execute("INSERT INTO texts VALUES(?,?,?)", (id_, name, desc))
    db.commit()
    return db.serialize()


@pytest.fixture
def upstream(monkeypatch):
    """假的 GitHub：files 可以隨時換內容，值是 int 時回傳那個 HTTP 狀態碼"""
    files = {"/cards.cdb": make_cdb(), "/cid_table.json": json.dumps(CIDS).encode()}
    downloads = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = files[self.path]
            etag = f'"{hash(body)}"'
            if isinstance(body, int):
                self.send_response(body)
                body = b""
            elif self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                body = b""
            else:
                self.send_response(200)
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", "Wed, 30 Dec 2026 17:08:18 GMT")
                downloads.append(self.path)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(module, "MIN_ROWS", 3)
    for name in (module.CDB_FILE, module.CID_FILE):
        monkeypatch.setitem(module._RESOURCES[name], "url", f"{base}/{name}")
    yield type("Upstream", (), {"files": files, "downloads": downloads})
    server.shutdown()
    server.server_close()


def start(directory) -> CardDatabaseService:
    """啟動卡庫並等背景更新結束"""
    db = CardDatabaseService(str(directory))
    db.initialize()
    with db._update_lock:
        return db


def cids(db, query):
    return {c["passcode"]: c["cid"] for c in db.search(query)}


def test_offline_restart_uses_local_copy_and_reports_date(upstream, tmp_dir):
    start(tmp_dir)
    upstream.files.update({"/cards.cdb": 503, "/cid_table.json": 503})

    db = start(tmp_dir)

    assert cids(db, "青眼白龍")["89631139"] == "4007"
    status = db.status()
    assert status["ready"] and status["data_date"].startswith("2026-12-30")
    assert "連不上 GitHub" in status["error"]


@pytest.mark.parametrize(
    "path, broken",
    [
        ("/cards.cdb", b"<html>404</html>"),
        ("/cards.cdb", b""),
        ("/cards.cdb", make_cdb()[:3000]),
        ("/cards.cdb", make_cdb(CARDS[:1])),
        ("/cid_table.json", b"<html>404</html>"),
        ("/cid_table.json", b"[]"),
        ("/cid_table.json", b'{"4007": {"id": 89631139}}'),
        ("/cid_table.json", b'{"4007": 89631139}'),
    ],
)
def test_broken_download_never_replaces_good_data(upstream, tmp_dir, path, broken):
    start(tmp_dir)
    upstream.files[path] = broken

    db = start(tmp_dir)
    assert "格式不對" in db.status()["error"]
    assert cids(db, "青眼白龍")["89631139"] == "4007"

    # 壞檔案也不能留在硬碟上
    upstream.files[path] = 503
    assert cids(start(tmp_dir), "青眼白龍")["89631139"] == "4007"


def test_first_run_without_network_is_not_ready_then_recovers(upstream, tmp_dir):
    good = dict(upstream.files)
    upstream.files["/cid_table.json"] = 503
    db = start(tmp_dir)
    assert not db.status()["ready"]

    upstream.files.update(good)
    db.start_update()
    with db._update_lock:
        assert db.status()["ready"] and db.status()["error"] is None


def test_unchanged_files_are_not_downloaded_again(upstream, tmp_dir):
    start(tmp_dir)
    start(tmp_dir)
    assert sorted(upstream.downloads) == ["/cards.cdb", "/cid_table.json"]


def test_damaged_local_file_is_downloaded_again(upstream, tmp_dir):
    start(tmp_dir)
    (tmp_dir / "cards.cdb").write_bytes(b"broken")
    assert start(tmp_dir).search("青眼白龍")


def test_alt_art_uses_cid_of_main_card(upstream, tmp_dir):
    db = start(tmp_dir)
    alt = db.get_card(89631140)
    assert (alt["cid"], alt["is_alt_art"]) == ("4007", True)
    assert not db.get_card(89631139)["is_alt_art"]


def test_alias_to_a_different_card_does_not_borrow_its_cid(upstream, tmp_dir):
    db = start(tmp_dir)
    # 同名但效果不同、名稱不同但規則上視為同名，都是另一張卡
    for passcode in (5405695, 30933452):
        card = db.get_card(passcode)
        assert (card["cid"], card["is_alt_art"]) == (None, False)


def test_found_cid_is_remembered_after_restart(upstream, tmp_dir):
    db = start(tmp_dir)
    # 編號表裡的 22706 指向卡庫沒有的暫時編號，不能算已知
    assert "22706" not in db.known_cids()
    db.save_found_cid(db.get_card(64866), "22706")  # 先查到的是異圖，主卡也要能用

    db = start(tmp_dir)
    assert db.get_card(64865)["cid"] == db.get_card(64866)["cid"] == "22706"
    # 比對出來的編號要標示，編號表裡的（含異圖）不用；編號表補上後就不再標示
    guessed = {code: db.get_card(code)["cid_guessed"] for code in (64865, 64866, 89631139, 89631140, 5405695)}
    assert guessed == {64865: True, 64866: True, 89631139: False, 89631140: False, 5405695: False}
    db._loaded[module.CID_FILE]["64865"] = "22706"
    assert not db.get_card(64865)["cid_guessed"] and not db.get_card(64866)["cid_guessed"]
    assert "22706" in db.known_cids()
