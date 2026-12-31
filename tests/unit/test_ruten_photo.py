"""has_photo：分辨露天的商品圖和預設圖"""
import io

import pytest
import requests

from app.services import ruten_photo
from app.services.ruten_photo import has_photo


def _respond(monkeypatch, headers, status=200):
    requested = []

    def get(url, **kwargs):
        requested.append(url)
        response = requests.Response()
        response.status_code = status
        response.headers.update(headers)
        response.raw = io.BytesIO()
        return response

    monkeypatch.setattr(ruten_photo.requests, "get", get)
    return requested


@pytest.mark.parametrize("headers, status, expected", [
    ({"Content-Type": "image/jpeg"}, 200, True),
    ({"Content-Type": "image/png", "X-Fallback": "/images/no-product.png"}, 200, False),
    ({}, 404, False),
])
def test_default_picture_is_not_a_photo(monkeypatch, headers, status, expected):
    _respond(monkeypatch, headers, status)
    assert has_photo("/s6/1_m.jpg") is expected


@pytest.mark.parametrize("image_url", ["/s6/1_m.jpg", "https://gcs.rimg.com.tw/s6/1_m.jpg"])
def test_accepts_path_and_full_url(monkeypatch, image_url):
    requested = _respond(monkeypatch, {})
    has_photo(image_url)
    assert requested == ["https://gcs.rimg.com.tw/s6/1_m.jpg"]


def test_connection_failure_does_not_reject_listing(monkeypatch):
    def fail(url, **kwargs):
        raise requests.ConnectionError("連不上")

    monkeypatch.setattr(ruten_photo.requests, "get", fail)
    assert has_photo("/s6/1_m.jpg") is True
    assert has_photo("") is False
