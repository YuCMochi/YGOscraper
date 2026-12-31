"""DataCleaner 對每件商品的判斷、原因和提醒"""
import pytest

from app.services.cleaner_service import JUDGED_FILENAME, DataCleaner
from tests.unit.test_cleaner import (
    BASE_CART,
    FIELDNAMES,
    GOOD_ROW,
    _read_output,
    _write_cart,
    _write_csv,
)

VERSIONS = [
    {"card_number": "RC04-JP009", "rarity_id": "4"},
    {"card_number": "RC04-JP009", "rarity_id": "5"},
]


def _row(product_id, title, price="100", card="灰流麗"):
    return {**GOOD_ROW, "product_id": product_id, "product_name": title, "price": price,
            "search_card_name": card}


@pytest.fixture
def judge(tmp_dir):
    """執行清洗，回傳（給計算用的商品, {商品 ID: 判斷結果}）"""

    def run(rows, get_versions=lambda cid: VERSIONS, settings=None):
        cart = {**BASE_CART, "shopping_cart": [
            {"card_name_zh": "灰流麗", "cid": 12950, "target_card_numbers": [
                {"card_number": "RC04-JP009", "rarity_id": "5"}]},
            {"card_name_zh": "增殖的G", "target_card_numbers": ["RC04-JP005"]},
        ]}
        cart["global_settings"] = {**BASE_CART["global_settings"], **(settings or {})}
        _write_cart(str(tmp_dir / "cart.json"), cart)
        _write_csv(str(tmp_dir / "raw.csv"), rows, FIELDNAMES)
        DataCleaner(get_versions).clean(
            str(tmp_dir / "raw.csv"), str(tmp_dir / "cleaned.csv"), str(tmp_dir / "cart.json")
        )
        judged = _read_output(str(tmp_dir / JUDGED_FILENAME))
        return _read_output(str(tmp_dir / "cleaned.csv")), {r["product_id"]: r for r in judged}

    return run


def test_only_matches_are_used_for_the_plan(judge):
    cleaned, judged = judge([
        _row("ok", "RC04-JP009 灰流麗 半鑽"),
        _row("other", "RC04-JP009 灰流麗 金亮"),
        _row("unknown", "RC04-JP009 灰流麗"),
    ])
    assert [r["product_id"] for r in cleaned] == ["ok"]
    assert cleaned[0]["matched_card_number"] == "RC04-JP009"
    assert cleaned[0]["matched_rarity_id"] == "5"
    assert {k: r["verdict"] for k, r in judged.items()} == {
        "ok": "match", "other": "no", "unknown": "unclear"}
    # 使用者要能看圖、開賣場確認
    assert judged["unknown"]["image_url"] == GOOD_ROW["image_url"]
    assert all(r["reason"] for r in judged.values())


def test_excluded_listing_keeps_its_reason(judge):
    row = {**_row("x", "RC04-JP009 灰流麗 半鑽"), "seller_id": "bad"}
    cleaned, judged = judge([row], settings={"global_exclude_seller": ["bad"]})
    assert cleaned == []
    assert judged["x"]["reason"] == "封鎖的賣家"


def test_konami_failure_does_not_stop_cleaning(judge):
    def broken(cid):
        raise ConnectionError("連不上")

    cleaned, _ = judge([_row("ok", "RC04-JP009 灰流麗 半鑽")], get_versions=broken)
    assert [r["product_id"] for r in cleaned] == ["ok"]


def test_name_and_price_warnings(judge):
    rows = [_row(str(i), "RC04-JP009 灰流麗 半鑽") for i in range(4)] + [
        _row("cheap", "RC04-JP009 灰流麗 半鑽", price="10"),
        _row("wrong_name", "RC04-JP009 強欲之壺 半鑽"),
        _row("two_cards", "RC04-JP009 灰流麗 增殖的G 半鑽"),
    ]
    _, judged = judge(rows)
    assert judged["0"]["warnings"] == ""
    assert "中位數 100 元" in judged["cheap"]["warnings"]
    assert "沒有出現卡名" in judged["wrong_name"]["warnings"]
    assert "增殖的G" in judged["two_cards"]["warnings"]


PHOTO, NO_PHOTO = "/a/photo_m.jpg", "/a/lost_m.jpg"


@pytest.mark.parametrize("title, art, image_url, expected", [
    ("PAC1-JP016 灰流麗 半鑽", "原圖", NO_PHOTO, "unclear"),
    ("PAC1-JP016 灰流麗 半鑽", "原圖", PHOTO, "match"),
    ("PAC1-JP016 灰流麗 半鑽 原圖", "原圖", NO_PHOTO, "match"),
    ("PAC1-JP016 灰流麗 半鑽 異圖", "異圖", NO_PHOTO, "match"),
    ("PAC1-JP016 灰流麗 半鑽", "", NO_PHOTO, "match"),  # 不限圖案
    ("PAC1-JP016 灰流麗 亮面", "原圖", NO_PHOTO, "match"),  # 亮面只有一種圖案
])
def test_unmarked_art_needs_a_photo(tmp_dir, title, art, image_url, expected):
    versions = [{"card_number": "PAC1-JP016", "rarity_id": r} for r in ("3", "5", "5")]
    _write_cart(str(tmp_dir / "cart.json"), {**BASE_CART, "shopping_cart": [
        {"card_name_zh": "灰流麗", "cid": 12950, "target_card_numbers": [
            {"card_number": "PAC1-JP016", "rarity_id": r, "art": art} for r in ("3", "5")]},
    ]})
    _write_csv(str(tmp_dir / "raw.csv"), [{**_row("x", title), "image_url": image_url}], FIELDNAMES)
    DataCleaner(lambda cid: versions, find_missing_photos=lambda urls: set(urls) - {PHOTO}).clean(
        str(tmp_dir / "raw.csv"), str(tmp_dir / "cleaned.csv"), str(tmp_dir / "cart.json")
    )
    [judged] = _read_output(str(tmp_dir / JUDGED_FILENAME))
    assert judged["verdict"] == expected
