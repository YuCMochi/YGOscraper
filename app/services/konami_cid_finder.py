"""
app/services/konami_cid_finder.py - 從 Konami 官網找出新卡的 CID
==================================================================
編號表更新得比卡片資料慢，剛出的卡常常沒有 CID。Konami 官網又沒有繁體中文，
不能直接用卡名搜尋，所以改成比對卡片內容：

1. 用種類、屬性、攻守在 Konami 搜尋，去掉已經知道是哪張卡的 CID
2. 種族、等級、融合或連結等種類也要完全相同
3. 比較卡名和效果文字裡共同的漢字與數字，夠像、而且明顯比第二名像，才算找到

寧可找不到讓使用者自己輸入，也不要配到別張卡。

門檻的依據（2026-12-31 實測）：拿 1,200 張已知 CID 的卡比對，領先第二名 0.05 以上時
沒有配錯。怪獸有多項數值一起把關，所以相似度門檻比魔法、陷阱低。
"""
import re
import unicodedata
from collections import Counter
from typing import Optional

from bs4 import BeautifulSoup

MIN_SIMILARITY_MONSTER = 0.30
MIN_SIMILARITY_SPELL_TRAP = 0.40
MIN_LEAD = 0.05

TYPE_SPELL = 0x2
TYPE_TRAP = 0x4
TYPE_LINK = 0x4000000

# cards.cdb 的屬性旗標 → (Konami 搜尋參數, 頁面上的名稱)
_ATTRIBUTES = {
    0x01: ("15", "地属性"), 0x02: ("13", "水属性"), 0x04: ("14", "炎属性"),
    0x08: ("16", "風属性"), 0x10: ("11", "光属性"), 0x20: ("12", "闇属性"),
    0x40: ("17", "神属性"),
}
# cards.cdb 的魔法、陷阱種類旗標 → (Konami 搜尋參數, 頁面上的名稱)
_SPELL_TRAP_KINDS = {
    0x80: ("26", "儀式"), 0x10000: ("25", "速攻"), 0x20000: ("24", "永続"),
    0x40000: ("23", "装備"), 0x80000: ("22", "フィールド"), 0x100000: ("21", "カウンター"),
}
_NORMAL_KIND = ("20", "")
# cards.cdb 的怪獸種類旗標 → 頁面上的名稱
_MONSTER_KINDS = {
    0x40: "融合", 0x80: "儀式", 0x2000: "シンクロ", 0x800000: "エクシーズ",
    0x1000000: "ペンデュラム", TYPE_LINK: "リンク",
}
# 依照 cards.cdb 種族旗標的順序（0x1, 0x2, 0x4, ...）
_RACES = (
    "戦士族 魔法使い族 天使族 悪魔族 アンデット族 機械族 水族 炎族 岩石族 鳥獣族 植物族 "
    "昆虫族 雷族 ドラゴン族 獣族 獣戦士族 恐竜族 魚族 海竜族 爬虫類族 サイキック族 "
    "幻神獣族 創造神族 幻竜族 サイバース族 幻想魔族"
).split()


def _spell_trap_kind(card_type: int) -> tuple[str, str]:
    return next((v for flag, v in _SPELL_TRAP_KINDS.items() if card_type & flag), _NORMAL_KIND)


def search_params(card: dict) -> dict:
    """產生 Konami 搜尋頁的參數，新卡排在最前面。"""
    params = {"ope": 1, "sess": 1, "stype": 1, "rp": 100, "sort": 21, "request_locale": "ja"}
    if card["type"] & (TYPE_SPELL | TYPE_TRAP):
        params["ctype"] = 2 if card["type"] & TYPE_SPELL else 3
        params["effe"] = _spell_trap_kind(card["type"])[0]
        return params

    params["ctype"] = 1
    if card["attribute"] in _ATTRIBUTES:
        params["attr"] = _ATTRIBUTES[card["attribute"]][0]
    # 負數代表「?」，沒辦法當搜尋條件，留給後面的數值比對
    if card["atk"] >= 0:
        params["atkfr"] = params["atkto"] = card["atk"]
    if card["def"] >= 0 and not card["type"] & TYPE_LINK:
        params["deffr"] = params["defto"] = card["def"]
    return params


def _card_stats(card: dict) -> tuple:
    if card["type"] & (TYPE_SPELL | TYPE_TRAP):
        return ("魔法" if card["type"] & TYPE_SPELL else "罠", _spell_trap_kind(card["type"])[1])

    race_index = card["race"].bit_length() - 1
    return (
        _ATTRIBUTES.get(card["attribute"], ("", ""))[1],
        _RACES[race_index] if 0 <= race_index < len(_RACES) else "",
        str(card["level"] & 0xFF),
        frozenset(name for flag, name in _MONSTER_KINDS.items() if card["type"] & flag),
        "?" if card["atk"] < 0 else str(card["atk"]),
        "-" if card["type"] & TYPE_LINK else "?" if card["def"] < 0 else str(card["def"]),
    )


def parse_search_results(html: str) -> list[dict]:
    """把搜尋結果頁轉成 [{"cid", "stats", "text"}]，stats 的格式和 _card_stats 相同。"""

    def text_of(row, selector: str) -> str:
        element = row.select_one(selector)
        return "".join(element.stripped_strings) if element else ""

    results = []
    for row in BeautifulSoup(html, "html.parser").select("#card_list div.t_row"):
        cid = row.select_one("input.cid")
        if not cid:
            continue
        attribute = text_of(row, ".box_card_attribute")
        if attribute in ("魔法", "罠"):
            stats = (attribute, text_of(row, ".box_card_effect"))
        else:
            species, *kinds = re.split(
                r"\s*／\s*", text_of(row, ".card_info_species_and_other_item").strip("【】 \n\t")
            )
            level = text_of(row, ".box_card_level_rank") or text_of(row, ".box_card_linkmarker")
            stats = (
                attribute,
                species.strip(),
                re.sub(r"\D", "", level) or "0",
                frozenset(kinds) & frozenset(_MONSTER_KINDS.values()),
                text_of(row, ".atk_power").removeprefix("攻撃力").strip().replace("？", "?"),
                text_of(row, ".def_power").removeprefix("守備力").strip().replace("？", "?"),
            )
        text = "".join(
            text_of(row, selector)
            for selector in (".card_name", ".box_card_pen_effect", ".box_card_text")
        ).replace("<br>", "")
        results.append({"cid": cid["value"], "stats": stats, "text": text})
    return results


def _features(text: str) -> Counter:
    """取出中日文共通的部分：漢字和數字（①②③ 這類編號不算）"""
    text = unicodedata.normalize("NFKC", re.sub("[①-⑳]", " ", text))
    return Counter(re.findall(r"\d+|[\u4e00-\u9fff]", text))


def _similarity(a: str, b: str) -> float:
    """兩段文字共同特徵的比例（Dice 係數），0 到 1"""
    fa, fb = _features(a), _features(b)
    total = fa.total() + fb.total()
    return 2 * (fa & fb).total() / total if total else 0.0


def pick_cid(card: dict, results: list[dict], known_cids: set[str]) -> Optional[str]:
    """從搜尋結果挑出這張卡的 CID，沒有把握時回傳 None。"""
    stats = _card_stats(card)
    scored = sorted(
        (
            (_similarity(card["name"] + card["desc"], r["text"]), r["cid"])
            for r in results
            if r["cid"] not in known_cids and r["stats"] == stats
        ),
        reverse=True,
    )
    if not scored:
        return None

    is_spell_trap = card["type"] & (TYPE_SPELL | TYPE_TRAP)
    best_score, best_cid = scored[0]
    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    if best_score < (MIN_SIMILARITY_SPELL_TRAP if is_spell_trap else MIN_SIMILARITY_MONSTER):
        return None
    return best_cid if best_score - runner_up >= MIN_LEAD else None
