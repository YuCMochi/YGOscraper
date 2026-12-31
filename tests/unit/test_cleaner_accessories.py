"""tests/unit/test_cleaner_accessories.py - 周邊商品與無法寄送商品的過濾"""
import pytest

from app.services.cleaner_service import DataCleaner
from tests.unit.test_cleaner import (
    BASE_CART,
    FIELDNAMES,
    GOOD_ROW,
    _read_output,
    _write_cart,
    _write_csv,
)


@pytest.fixture
def setup(tmp_dir):
    return tuple(str(tmp_dir / name) for name in ("input.csv", "output.csv", "cart.json"))


@pytest.mark.parametrize("title, option, kept", [
    ("遊戲王 SDK-001 青眼白龍", "", True),
    ("SDK-001 青眼白龍，帶卡套", "", True),
    ("青眼白龍 SDK-001 (金亮) 搜:御三家 LB-01 起始盒", "", True),
    ("搜尋不到請私訊 SDK-001 青眼白龍", "", True),
    ("SDK-001 青眼白龍 搜:LB-01", "金亮", True),
    ("青眼白龍 各版本 搜:LB-01", "SDK-001 金亮", True),
    ("LPST-JP003 青眼白龍 (半鑽) 搜:SDK-001", "", False),
    ("CF01-JP149 鐵獸鳥 搜搜SDK-001", "", False),
    ("青眼白龍 卡套 100枚入", "", False),
    ("SDK-001 青眼白龍 卡套 全新", "", False),
    ("SDK-001 青眼白龍", "卡套 5 張一組", False),
])
def test_accessories_and_search_tags(setup, title, option, kept):
    """周邊商品、只在「搜:」後出現卡號的商品要排除"""
    input_csv, output_csv, cart_path = setup
    _write_cart(cart_path, BASE_CART)
    name = f"{title} [{option}]" if option else title
    row = {**GOOD_ROW, "product_name": name, "option_name": option}
    _write_csv(input_csv, [row], FIELDNAMES + ["option_name"])

    DataCleaner().clean(input_csv, output_csv, cart_path)

    assert bool(_read_output(output_csv)) == kept


@pytest.mark.parametrize("methods, kept", [("{}", False), ("", True), ('{"SEVEN": 60}', True)])
def test_undeliverable_filtered(setup, methods, kept):
    input_csv, output_csv, cart_path = setup
    _write_cart(cart_path, BASE_CART)
    _write_csv(input_csv, [{**GOOD_ROW, "shipping_methods": methods}],
               FIELDNAMES + ["shipping_methods"])

    DataCleaner().clean(input_csv, output_csv, cart_path)

    assert bool(_read_output(output_csv)) == kept
