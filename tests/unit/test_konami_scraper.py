"""
tests/unit/test_konami_scraper.py - KonamiScraper.parse_html unit tests
"""
import pytest

from app.services.konami_scraper import KonamiScraper


def _row(row_class: str, card_number: str, rid: int, short: str, full: str) -> str:
    """產生一列與 Konami 卡片頁面相同結構的 HTML"""
    return f"""
    <div class="{row_class}">
        <div class="inside">
            <div class="time">2026-12-19</div>
            <div class="flex_1 contents " >
                <div class="card_number">
                    {card_number}
                </div>
                <div class="pack_name flex_1" >
                    TEST PACK
                </div>
            </div>
            <div class="icon rarity">
                <div class="lr_icon rid_{rid}" style="color:#cfa15e">
                    <p>{short}</p>
                    <span style="color:#cfa15e; ">
                        {full}
                    </span>
                </div>
            </div><!-- .icon -->
        </div>
    </div>
    """


def _page(*rows: str) -> str:
    return (
        '<!-- ///CardDetail_packlist  --><div id="update_list" class="list">'
        '<div class="t_body">' + "".join(rows) + "</div></div><!-- ///footer -->"
    )


@pytest.mark.parametrize("row_class", ["t_row", "t_row ", "t_row  pack_iid_8"])
def test_parse_html_reads_every_row(row_class):
    """列的 class 後面不論有沒有附加其他 class，都要能解析"""
    html = _page(
        _row(row_class, "MVB1-JP010", 4, "UR", "ウルトラレア仕様"),
        _row(row_class, "MVB1-JP010", 5, "SE", "シークレットレア仕様"),
    )

    assert KonamiScraper().parse_html(html) == [
        {
            "card_number": "MVB1-JP010",
            "pack_name": "TEST PACK",
            "rarity_id": "4",
            "rarity_name": "UR (ウルトラレア仕様)",
        },
        {
            "card_number": "MVB1-JP010",
            "pack_name": "TEST PACK",
            "rarity_id": "5",
            "rarity_name": "SE (シークレットレア仕様)",
        },
    ]


def test_parse_html_empty_page():
    assert KonamiScraper().parse_html("") == []
