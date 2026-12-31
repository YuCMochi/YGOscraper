"""商品圖的網址，以及分辨商品圖和露天的預設圖"""
import io
import time

import pytest
import requests

from app.services import ruten_photo
from app.services.ruten_photo import check_photos, photo_url

DEFAULT_PICTURE = {"X-Fallback": "/images/no-product.png"}


def _response(headers=None, status=200):
    response = requests.Response()
    response.status_code = status
    response.headers.update(headers or {})
    response.raw = io.BytesIO()
    return response


@pytest.mark.parametrize("path, expected", [
    ("/g2/6/1_m.jpg", "https://gcs.rimg.com.tw/g2/6/1_m.jpg"),
    ("/s6/6f6/1_m.jpg", "https://a.rimg.com.tw/s6/6f6/1_m.jpg"),
    ("/c1/cdc/1_m.jpg", "https://a.rimg.com.tw/c1/cdc/1_m.jpg"),
    ("https://a.rimg.com.tw/s6/1.jpg", "https://a.rimg.com.tw/s6/1.jpg"),
    ("", ""),
])
def test_each_path_uses_the_host_that_has_it(path, expected):
    assert photo_url(path) == expected


def test_only_default_pictures_are_missing(monkeypatch):
    # 只有正確的主機有圖，其他一律給預設圖，和露天的行為相同
    stored = {"https://a.rimg.com.tw/s6/1.jpg", "https://gcs.rimg.com.tw/g2/1.jpg"}
    monkeypatch.setattr(
        ruten_photo.requests, "get",
        lambda url, **kwargs: _response({} if url in stored else DEFAULT_PICTURE),
    )
    urls = ["/s6/1.jpg", "/g2/1.jpg", "/s6/lost.jpg", "/g2/lost.jpg", ""]
    assert check_photos(urls) == ({"/s6/lost.jpg", "/g2/lost.jpg", ""}, set())


def test_404_is_missing(monkeypatch):
    monkeypatch.setattr(ruten_photo.requests, "get", lambda url, **kw: _response(status=404))
    assert check_photos(["/g2/1.jpg"]) == ({"/g2/1.jpg"}, set())


def test_failed_checks_are_unknown(monkeypatch):
    def fail(url, **kwargs):
        if "timeout" in url:
            raise requests.Timeout("逾時")
        return _response(status=503)

    monkeypatch.setattr(ruten_photo.requests, "get", fail)
    urls = {"/g2/timeout.jpg", "/g2/503.jpg"}
    assert check_photos(urls) == (set(), urls)


def test_total_waiting_time_is_limited(monkeypatch):
    def slow(url, **kwargs):
        time.sleep(0.3)
        return _response(DEFAULT_PICTURE)

    monkeypatch.setattr(ruten_photo.requests, "get", slow)
    monkeypatch.setattr(ruten_photo, "TOTAL_TIMEOUT", 0.05)
    start = time.monotonic()
    urls = {f"/g2/{i}.jpg" for i in range(50)}
    assert check_photos(urls) == (set(), urls)
    assert time.monotonic() - start < 0.25
