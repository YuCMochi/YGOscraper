"""
tests/api/test_cards.py - 卡片 API：Konami 正常、斷線、改格式時使用者看到什麼
"""
import httpx
import pytest
import requests

from app.routers import cards
from app.services.konami_scraper_service import KonamiScraperService
from server import app

CARD = {
    "passcode": "89631139", "name": "青眼白龍", "cid": "4007", "cid_guessed": False, "type": 17, "atk": 3000, "def": 2500,
    "level": 8, "race": 8192, "attribute": 16, "desc": "",
}
CARD_PAGE = """
<!-- ///CardDetail_packlist  --><div id="update_list" class="list"><div class="t_body">
<div class="t_row  pack_iid_1"><div class="inside">
<div class="card_number">DABL-JP035</div><div class="pack_name flex_1" >PACK</div>
<div class="icon rarity"><div class="lr_icon rid_5"><p>SE</p><span>シークレット</span></div>
</div><!-- .icon --></div></div></div></div><!-- ///footer -->
"""


class FakeDb:
    def __init__(self, card):
        self.card, self.ready = card, True

    def is_ready(self):
        return self.ready

    def search(self, query):
        return []

    def get_card(self, passcode):
        return self.card if str(passcode) == self.card["passcode"] else None

    def known_cids(self):
        return set()


@pytest.fixture
def konami(tmp_dir, monkeypatch):
    """page 是 Konami 要回傳的網頁；None 代表斷線"""
    monkeypatch.setattr("app.services.konami_scraper.time.sleep", lambda s: None)
    service = KonamiScraperService(str(tmp_dir / "cache"))
    monkeypatch.setattr(cards, "_konami", service)
    state = type("Konami", (), {"page": CARD_PAGE})()

    def get(url, **kwargs):
        if state.page is None:
            raise requests.ConnectionError("offline")
        response = requests.Response()
        response.status_code, response._content = 200, state.page.encode()
        response.encoding = "utf-8"
        return response

    monkeypatch.setattr(service._scraper.session, "get", get)
    return state


@pytest.fixture
async def client():
    app.state.card_db = FakeDb(CARD)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


URL = "/api/cards/89631139/card-numbers"
EXPECTED = [{"card_number": "DABL-JP035", "rarity_id": "5", "pack_name": "PACK"}]


@pytest.mark.parametrize("failure", [None, "<html>維護中</html>", '<div id="update_list" class="card_number">'])
async def test_failure_after_success_uses_dated_cache(client, konami, failure):
    fresh = (await client.get(URL)).json()
    assert fresh == {"cid": "4007", "cid_guessed": False, "card_numbers": EXPECTED, "cached_at": None}

    konami.page = failure
    cached = (await client.get(URL)).json()
    assert cached["card_numbers"] == EXPECTED
    assert cached["cached_at"]


@pytest.mark.parametrize(
    "failure, message", [(None, "連不上 Konami"), ("<html>維護中</html>", "格式變了")]
)
async def test_failure_without_cache_is_an_error_not_an_empty_list(client, konami, failure, message):
    konami.page = failure
    response = await client.get(URL)
    assert response.status_code == 502
    assert message in response.json()["detail"]


async def test_new_card_konami_does_not_have(client, konami):
    app.state.card_db.card = {**CARD, "cid": None}
    konami.page = "<li>検索結果</li>"
    assert (await client.get(URL)).json() == {"cid": None, "cid_guessed": False, "card_numbers": [], "cached_at": None}


async def test_search_before_card_db_is_ready_is_not_an_empty_result(client):
    app.state.card_db.ready = False
    response = await client.get("/api/cards/search", params={"q": "青眼"})
    assert response.status_code == 503
    assert "還沒下載完成" in response.json()["detail"]
