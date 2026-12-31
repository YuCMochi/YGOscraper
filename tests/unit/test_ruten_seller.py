"""tests/unit/test_ruten_seller.py - 用連結找賣家（回應格式取自 2026-12-31 實際資料，賣家是假的）"""
import pytest
import requests

from app.services import ruten_seller

STORE = {"status": "success", "data": {"store_name": "測試卡舖", "user_id": "12345"}}
ITEM = {"status": "success", "data": [{"ctrl_rowid": "12345", "store_name": "測試卡舖"}]}


@pytest.fixture
def ruten(monkeypatch):
    """假的露天。responses 是 {路徑: (狀態碼, 內容)}，沒有列出的路徑視為連不上"""
    responses = {}

    def get(url, **kwargs):
        path = url.split("/api/")[1]
        if path not in responses:
            raise requests.ConnectionError(path)
        response = requests.Response()
        response.status_code, body = responses[path]
        response._content = requests.compat.json.dumps(body).encode()
        return response

    monkeypatch.setattr(ruten_seller.requests, "get", get)
    return responses


@pytest.mark.parametrize("text", [
    "https://www.ruten.com.tw/store/test.card-01/",
    "www.ruten.com.tw/store/test.card-01?p=2",
    "https://www.ruten.com.tw/user/index00.php?s=test.card-01&d=1",
    "推薦這家 https://www.ruten.com.tw/store/test.card-01/ 很便宜",
    " test.card-01 ",
])
def test_store_link_or_account(ruten, text):
    ruten["users/v1/index.php/test.card-01/storeinfo"] = (200, STORE)
    assert ruten_seller.lookup(text) == {"seller_id": "12345", "store_name": "測試卡舖"}


@pytest.mark.parametrize("text", [
    "https://www.ruten.com.tw/item/show?22000000000001",
    "https://www.ruten.com.tw/item/22000000000001/",
    "https://www.ruten.com.tw/item/show?utm_source=line&22000000000001",
    "https://m.ruten.com.tw/goods/show.php?g=22000000000001",
])
def test_item_link(ruten, text):
    ruten["items/v2/list?gno=22000000000001&level=simple"] = (200, ITEM)
    assert ruten_seller.lookup(text) == {"seller_id": "12345", "store_name": "測試卡舖"}


def test_seller_without_store_name(ruten):
    ruten["users/v1/index.php/noname/storeinfo"] = (
        200, {"status": "success", "data": {"store_name": None, "user_id": "12345"}})
    assert ruten_seller.lookup("noname") == {"seller_id": "12345", "store_name": ""}


def test_seller_id_does_not_need_network(ruten):
    assert ruten_seller.lookup("12345") == {"seller_id": "12345", "store_name": ""}


@pytest.mark.parametrize("text", [
    "", "測試卡舖", "https://example.com/store/abc", "https://www.ruten.com.tw/",
    "https://www.ruten.com.tw/find/?q=x&s=abc",
    "https://www.ruten.com.tw.example.com/store/abc", "a/../b",
])
def test_unreadable_input_never_reaches_ruten(ruten, text):
    with pytest.raises(ruten_seller.SellerNotFoundError, match="看不懂"):
        ruten_seller.lookup(text)


def test_not_found_and_broken_ruten_are_different_errors(ruten):
    ruten["users/v1/index.php/nobody/storeinfo"] = (400, {"status": "fail", "data": {"code": 3}})
    ruten["items/v2/list?gno=22000000000009&level=simple"] = (200, {"status": "success", "data": []})
    for text in ("nobody", "https://www.ruten.com.tw/item/show?22000000000009"):
        with pytest.raises(ruten_seller.SellerNotFoundError, match="找不到"):
            ruten_seller.lookup(text)

    ruten["users/v1/index.php/changed/storeinfo"] = (200, {"status": "success", "data": {}})
    ruten["users/v1/index.php/down/storeinfo"] = (503, {})
    for text in ("changed", "down", "offline"):
        with pytest.raises(ruten_seller.RutenUnavailableError):
            ruten_seller.lookup(text)
