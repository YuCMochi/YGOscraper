"""tests/unit/test_ruten_scraper.py - 露天商品資料解析（資料取自 2026-12-31 實際回應）"""
import json

import pytest

from app.services.ruten_scraper import RutenScraper


@pytest.fixture
def scraper(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # __init__ 會在工作目錄建立 product_images
    return RutenScraper()


def _prod(**kw):
    return {"ProdId": "1", "ProdName": "DABL-JP035", "SellerId": "s", "PriceRange": [5, 5],
            "StockQty": 189, "SoldQty": 186, "SpecActive": "N", "ShippingCost": 56, **kw}


def test_stock_fallback_subtracts_sold_only_without_options(scraper):
    assert scraper._extract_product_data(_prod())["stock_qty"] == 3
    with_options = _prod(StockQty=6, SoldQty=20, SpecActive="R")
    assert scraper._extract_product_data(with_options)["stock_qty"] == 6


def test_detail_overrides_stock_and_shipping(scraper):
    product = scraper._extract_product_data(_prod(StockQty=6, SoldQty=20))
    scraper._apply_item_detail(
        product, {"num": 6, "available": True, "deliver_way": {"SEVEN": 66, "POST": 40, "SELF": 0}}
    )
    assert product["stock_qty"] == 6
    assert product["shipping_cost"] == 40
    assert json.loads(product["shipping_methods"]) == {"SEVEN": 66, "POST": 40}


def test_unavailable_item_has_no_stock(scraper):
    product = scraper._extract_product_data(_prod())
    scraper._apply_item_detail(product, {"num": 5, "available": False})
    assert product["stock_qty"] == 0
    assert product["shipping_methods"] == ""


def test_two_level_options_expand_only_leaves(scraper):
    parent = scraper._extract_product_data(_prod())
    def spec(parent_id, name, num, price, childs):
        return {"parent_id": parent_id, "spec_name": name, "spec_num": num,
                "spec_price": price, "spec_status": "Y", "childs": childs}
    variants = scraper._expand_variants(parent, {"spec_info": {"specs": {
        "a": spec("0", "卡套", 0, 66, {"b": []}),
        "b": spec("a", "5 張一組", 6, 66, []),
    }}})
    assert [(v["product_id"], v["option_name"], v["stock_qty"]) for v in variants] == [
        ("1_b", "卡套 5 張一組", 6)
    ]
    assert scraper._expand_variants(parent, {"spec_info": []}) == []


def test_image_url_is_complete(scraper):
    """畫面直接用這個網址顯示商品圖"""
    row = scraper._extract_product_data({"ProdId": "1", "Image": "/s6/6f6/1_m.jpg"})
    assert row["image_url"] == "https://a.rimg.com.tw/s6/6f6/1_m.jpg"
