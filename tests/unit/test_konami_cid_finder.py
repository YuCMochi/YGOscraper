"""
tests/unit/test_konami_cid_finder.py - 用卡片內容找 Konami 編號

fixtures/konami_search.html 是真實搜尋結果的幾列，卡片資料取自 cards.cdb。
"""
import pytest

from app.services.konami_cid_finder import parse_search_results, pick_cid, search_params
from tests.conftest import FIXTURES_DIR

CYBERSE_CODE = {  # 對應 22706
    "name": "電子界代碼魔術師", "type": 161, "atk": 2500, "def": 2000, "level": 7,
    "race": 0x1000000, "attribute": 32,
    "desc": "藉由「電腦網儀式」降臨\n這個卡名的①②效果1回合各能使用1次。\n①：將我方場上的連結怪獸作為電子界族連結怪獸的連結素材的場合，手牌的此卡也能作為連結素材。\n②：此卡從手牌、場上送去墓地的場合可以發動。從牌組將1隻電子界族怪獸送去墓地。儀式召喚的此卡被送去墓地的場合，也能不從牌組送去墓地而是特殊召喚。這個回合，我方除了電子界族怪獸以外不能特殊召喚。",
}
ODD_EYES = {  # 對應 22702，靈擺怪獸的 level 高位元是靈擺刻度
    "name": "四天之龍 異色眼靈擺龍", "type": 16777249, "atk": 2500, "def": 2000, "level": 67371015,
    "race": 8192, "attribute": 32,
    "desc": "【靈擺效果】\n這個卡名的靈擺效果1回合只能使用1次。\n①：我方主要階段可以發動。此卡破壞，從牌組將1隻攻擊力1500以下的靈擺怪獸加入手牌。這個回合我方只要沒有靈擺召喚成功，就不能發動場上的怪獸的效果。\n【怪獸效果】\n這個卡名的②怪獸效果1回合只能使用1次。\n①：靈擺召喚的此卡得到以下效果。\n●只要我方的靈擺區域有2張卡存在，此卡的攻擊力上升那些靈擺刻度的差額×300。\n●此卡的戰鬥產生給對手的戰鬥傷害變成2倍。\n②：怪獸區域的此卡被戰鬥、效果破壞的場合可以發動。此卡加入手牌。此卡被對手破壞的場合，隨後可以將此卡特殊召喚。",
}


@pytest.fixture
def results():
    return parse_search_results((FIXTURES_DIR / "konami_search.html").read_text(encoding="utf-8"))


def test_parses_every_card_kind(results):
    stats = {r["cid"]: r["stats"] for r in results}
    assert len(stats) == 7
    assert stats["22706"] == ("闇属性", "サイバース族", "7", {"儀式"}, "2500", "2000")
    assert stats["22702"] == ("闇属性", "ドラゴン族", "7", {"ペンデュラム"}, "2500", "2000")
    assert stats["23872"] == ("魔法", "フィールド")
    assert stats["23552"] == ("魔法", "永続")
    assert stats["23025"] == ("罠", "")


@pytest.mark.parametrize("card, cid", [(CYBERSE_CODE, "22706"), (ODD_EYES, "22702")])
def test_finds_new_monsters(results, card, cid):
    assert pick_cid(card, results, set()) == cid


def test_never_returns_a_cid_that_belongs_to_another_card(results):
    assert pick_cid(CYBERSE_CODE, results, {"22706"}) is None


def test_different_stats_are_rejected(results):
    assert pick_cid({**CYBERSE_CODE, "atk": 2400}, results, set()) is None
    fusion = {**CYBERSE_CODE, "type": 0x61}
    assert pick_cid(fusion, results, set()) is None


def test_different_text_is_rejected(results):
    """數值剛好相同但內容無關的卡，寧可說找不到"""
    stranger = {**CYBERSE_CODE, "name": "無關的卡", "desc": "支付800基本分發動。"}
    assert pick_cid(stranger, results, set()) is None


def test_ambiguous_candidates_are_rejected(results):
    twin = next({**r, "cid": "99999"} for r in results if r["cid"] == "22706")
    assert pick_cid(CYBERSE_CODE, [*results, twin], set()) is None


def test_unknown_attack_and_link_defense_are_not_search_conditions():
    params = search_params({**CYBERSE_CODE, "type": 0x4000021, "atk": -2, "def": 5})
    assert not {"atkfr", "deffr"} & set(params)
