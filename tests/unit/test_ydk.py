"""tests/unit/test_ydk.py - 讀取 .ydk 牌組檔"""
import httpx
import pytest

from app.services import card_db as module
from server import app
from tests.unit.test_card_db import CIDS, make_cdb


@pytest.fixture
async def client(tmp_dir, monkeypatch):
    monkeypatch.setattr(module, "MIN_ROWS", 1)
    db = module.CardDatabaseService(str(tmp_dir))
    db._loaded = {
        module.CDB_FILE: module._parse_cdb(make_cdb()),
        module.CID_FILE: {str(code): cid for cid, code in CIDS.items()},
    }
    monkeypatch.setattr(app.state, "card_db", db, raising=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _read(client, content):
    return await client.post("/api/cards/deck", json={"content": content})


async def test_counts_all_sections_and_merges_alternate_art(client):
    """異圖和原圖算同一張；只是規則上同名的卡（混沌士兵 5405695）要分開"""
    deck = (
        "\ufeff#created by Player 1\r\n#main\r\n89631139\r\n89631140\r\n 5405694 \r\n5405695\r\n\r\n"
        "#extra\r\n00064865\r\n!side\r\n89631139\r\n99999999\r\n"
    )
    data = (await _read(client, deck)).json()
    assert {c["passcode"]: c["amount"] for c in data["cards"]} == {
        "89631139": 3, "5405694": 1, "5405695": 1, "64865": 1}
    assert data["unknown"] == ["99999999"]
    assert data["unreadable"] == []


async def test_unreadable_lines_are_reported(client):
    """看不懂的行要告訴使用者，不能悄悄少買；卡號後面的註解不影響"""
    data = (await _read(client, "#main\n89631139 #青眼白龍\n5405694,5405694\n!side\n89631139\n")).json()
    assert {c["passcode"]: c["amount"] for c in data["cards"]} == {"89631139": 2}
    assert data["unreadable"] == ["5405694,5405694"]


@pytest.mark.parametrize("content", ["", "#main\n#extra\n!side\n", "<html>404</html>", "9" * 40, "１２３"])
async def test_file_without_cards_is_rejected(client, content):
    response = await _read(client, content)
    assert response.status_code == 400
    assert "檔案裡沒有卡片" in response.json()["detail"]
