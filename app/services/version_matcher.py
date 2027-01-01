"""
app/services/version_matcher.py - 判斷露天商品是不是使用者要的卡片版本
====================================================================
只看標題和選項文字，不看圖片。每件商品（複數選項逐一判斷）得到一個答案：

- match   符合：文字能確定是目標卡號、罕貴度和圖案
- no      不符：文字能確定不是，或賣的不是單張卡
- unclear 無法判斷：文字不夠確定，交給使用者看圖確認

判斷方式：先列出「這件商品可能是哪些（卡號, 罕貴度）」，再和目標比對。
全部都是目標就符合，全部都不是就不符，只有一部分是就無法判斷。
"""
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

MATCH = "match"
NO = "no"
UNCLEAR = "unclear"

# 韓紙是在韓國印刷的日文版，卡號和卡面相同。改成 False 就會把韓紙判為不符
KOREAN_PRINT_MATCHES = True

# 露天賣家的罕貴度俗稱 → Konami 的 rarity_id（對照 frontend/src/constants/rarityTypes.js）。
# 一個俗稱可能指好幾種，依常見程度排列，取該卡號出過的第一種。
_RARITY_WORDS = {
    ("普卡", "N"): ("1", "21"),
    ("銀字", "R"): ("2", "22"),
    ("亮面", "SR"): ("3", "12"),
    ("金亮", "UR"): ("4", "11", "24", "29", "52"),
    ("半鑽", "銀碎", "SE", "SER"): ("5", "43", "50"),
    ("浮雕", "凸版", "立體", "UL", "UTR"): ("6",),
    ("雷射", "HR"): ("7", "33"),
    ("黃金",): ("8", "38", "14"),
    ("普鑽", "普碎鑽", "普碎", "碎鑽", "普卡碎鑽", "鑽面普卡", "P+N"): ("9",),
    ("鑽面金亮", "金亮鑽", "金亮彩鑽", "彩鑽金亮"): ("11",),
    ("鑽面亮面", "亮面彩鑽", "彩鑽亮面"): ("12",),
    ("鑽面雷射",): ("33",),
    ("PR",): ("9", "11", "12"),
    ("黃金半鑽", "黃金碎閃", "GSE", "GSER"): ("14",),
    ("斜鑽", "全鑽", "EXSE", "EXSER", "ESR"): ("15", "32"),
    ("雕鑽", "CR", "COLLECTORS"): ("16",),
    ("古文鑽",): ("26", "29", "30", "31"),
    ("紅鑽", "20SE", "20SER", "20THSE", "20THSER"): ("35", "50"),
    ("白鑽", "銀鑽", "稜鑽", "菱鑽", "PSE", "PSER"): ("36",),
    ("高級黃金", "PGR"): ("38",),
    ("藍鑽", "藍字半鑽"): ("43",),
    ("紅字半鑽",): ("50",),
    ("金鑽", "金碎", "QCSE", "QCSER"): ("51",),
    ("綠鑽",): ("53",),
}
_RARITY_BY_WORD = {word: ids for words, ids in _RARITY_WORDS.items() for word in words}


def _word_pattern(word: str) -> str:
    """英文縮寫前後不能接英數字，避免把「R-ACE」「E・HERO」這類卡名當成罕貴度。"""
    if word.isascii():
        return rf"(?<![A-Z0-9]){re.escape(word)}(?![A-Z0-9\-・·‧])"
    return word


# 較長的詞優先，避免把「鑽面金亮」當成「金亮」
_RARITY = re.compile(
    "|".join(_word_pattern(w) for w in sorted(_RARITY_BY_WORD, key=len, reverse=True))
)

# 簡體字和異體字先換成上面用的寫法
_VARIANTS = str.maketrans(
    {"银": "銀", "体": "體", "钻": "鑽", "鉆": "鑽", "黄": "黃", "异": "異", "图": "圖", "棱": "稜"}
)

# 完整卡號，例如 RC04-JP009、20TH-JPC94、BLMR-EN084。前面可以直接黏著另一個卡號
_NUMBER = re.compile(r"(?<![A-Z])([A-Z0-9]{2,5})-([A-Z]{2}[A-Z]{0,2}\d{1,3})(?!\d)")
# 連字號漏打或旁邊多了空白的日文卡號，例如「RC04 JP009」「PAC1- JP028」「QCAC/JP005」
_NUMBER_NO_HYPHEN = re.compile(
    r"(?<![A-Z0-9\-])(?=\d*[A-Z])([A-Z0-9]{3,5})(?:[ _/]?|\s?-\s?)(JP[A-Z]{0,2}\d{2,3})(?!\d)"
)
# 沒有和系列碼連在一起的編號，例如「RC04 金亮 JP009」的「JP009」
_LOOSE_SERIAL = re.compile(r"(?<![A-Z0-9\-])JP[A-Z]{0,2}\d{2,3}(?!\d)")
# 沒有語言代碼的舊卡號，例如「DL2-050」「PE-30」「EX-R05」
_OLD_NUMBER = re.compile(r"(?<![A-Z0-9\-])[A-Z0-9]{2,4}-[A-Z]?\d{2,3}(?![A-Z0-9])")
# 卡號後面的省略寫法，例如「TT01-JPA09/B11/C04」「TT01-JPA09.JPB11」「DUNE-JP058/059」
_SHORTHAND_LETTER = re.compile(r"\s?([./、,&+\s])\s?(JP)?([A-Z]\d{2})(?![A-Z0-9])")
_SHORTHAND_DIGITS = re.compile(
    r"\s?([./、,&+]|\s(?=\s?JP))\s?(JP)?(\d{3})(?![A-Z0-9元張枚入分%])"
)

_COMPLETE_NUMBERS = re.compile(rf"{_NUMBER.pattern}(?:[\s./、,&+]+{_LOOSE_SERIAL.pattern})*")

# 賣家用「搜:卡號」讓其他版本或周邊商品也能被搜到，標記之後的卡號不是商品本身
_SEARCH_TAG = re.compile(r"(?:收尋|搜+(?:尋|索)?)(?:\s*:|\s*(?=[(A-Z0-9]))")
_NUMBER_AHEAD = r"(?=[A-Z0-9]{2,5}(?:-[A-Z]{2}|[^A-Z0-9]{0,8}JP[A-Z]{0,2}\d))"
# 「非RC04-JP009」「非:RC04-JP009」「非正刻 RC04-JP009」：賣家明講不是這張。
# 中間不能是任意文字，「非亞英 RC04-JP009」賣的就是 RC04-JP009
_NEGATED_NUMBER = re.compile(
    rf"(?:非|不是)\s*(?:[正副新舊]刻)?\s*:?\s*(?:{_NUMBER_AHEAD}|(?=[A-Z0-9]{{2,5}}-[A-Z0-9]))"
)
# 「同人卡=PAC1-JP034」「BLMR-EN084=PHRA-JP045」：等號後面是對應的卡號，不一定是商品本身
_REFERENCE_TAG = re.compile(rf"=\s*{_NUMBER_AHEAD}")

_ACCESSORY_WORDS = (
    "(?:卡套|牌套|保護套|卡冊|卡簿|卡盒|牌盒|收納盒|桌墊|卡墊|牌墊|卡擋|隔板|內頁|卡貼|壓克力|立牌)"
)
_ACCESSORY = re.compile(_ACCESSORY_WORDS)
# 「附卡套」「帶卡套」是賣卡片，不是賣卡套
_ACCESSORY_INCLUDED = re.compile(r"[附送帶贈含無]\S{0,4}?" + _ACCESSORY_WORDS)
_NOT_REAL_CARD = re.compile(r"同人|自製|自制|DIY|手工|代打|超大卡")

_SEVERAL = r"(?:[2-9]|\d{2,}|[二兩三四五六七八九十])\s*張"
# 「庫存3張」「可買3張」「3張免運」只是數量，不算整組。
# 「三張一起！」後面沒接別的字就是一起賣，「3張一起寄」「3張一起出貨」不是
_BUNDLE = re.compile(
    rf"{_SEVERAL}\s*(?:[一1壹]?\s*[組套份標]|一起(?:[賣售]|出(?!貨)|(?![一-鿿]))|合[售賣])"
    rf"|(?:[一1每]\s*[組標]|[一1]次[賣售出])\s*{_SEVERAL}"
    r"|不(?:可|能)?[拆單]\s*[賣售]|[一1整全]\s*套(?!牌)|套裝|整組"
)
_SOLD_SINGLY = re.compile(r"單張|單買|(?<![不可能])單[賣售]|(?<!不)可(?:拆|單[賣售])")
# 整副預組、整盒或整包的商品。標題常會列出裡面有哪些卡號
# 宣傳卡的「含紙袋未拆」「含書未拆」是在說包裝，賣的仍是單卡
_SEALED = re.compile(r"(?<!紙袋)(?<!書)(?<!雜誌)未(?:拆|開封)|原封|原盒")
_WHOLE_BOX = re.compile(r"(?<![A-Z0-9])[一1整]\s*[盒箱]")
# 「闇之牌組破壞病毒」「牌組封鎖」是卡名，賣家也會寫成「闇的牌組破壞病毒」
_DECK_OR_PACK = re.compile(
    r"套牌|預組|補充包|單包|散包|(?<!額外)(?<!主要)牌組(?!破壞|封鎖)|STRUCTURE DECK"
)
# 禮盒可能是整盒，也可能是在說單卡的出處
_GIFT_BOX = re.compile(r"禮盒")
_LUCKY_BAG = re.compile(r"福袋")
# 「套牌拆出」「單卡」是從裡面拿出來單賣的
_TAKEN_OUT = re.compile(r"單卡|散卡|(?<![未不])拆(?:出|卡|賣|售|下)")
_MULTIPLE_COPIES = re.compile(r"(?<![A-Z0-9])[X×*]\s*[2-9](?!\d)")
# 選項叫「半鑽三張」時，價格是三張的。寫在標題的張數多半是庫存，不能這樣判斷
_COPIES_IN_OPTION = re.compile(rf"(?<!庫存)(?<!現貨)(?<!剩)(?<!剩下)(?<!可買)(?<!限購)(?<!限){_SEVERAL}")
_ONE_OF_EACH = re.compile(r"各\s*[一1]\s*張")
_RANDOM = re.compile(r"(?<!卡況)(?<!品相)隨機|各版本|不挑版本|版本不拘|不指定")

_FOREIGN = re.compile(r"亞英|美英|歐英|英文|英版|簡中|簡體|国行|國行|繁中|韓文")
_NOT_FOREIGN = re.compile(rf"非(?:{_FOREIGN.pattern})")
_JAPANESE = re.compile(r"日紙|日版|日文|日製|日本|\(日\)")
_KOREAN_PRINT = re.compile(r"韓紙|韓質|韓製|韓版|\(韓\)")

_ALTERNATE_ART = re.compile(r"異圖|異畫")
_ORIGINAL_ART = re.compile(r"原圖|正圖")


@dataclass(frozen=True)
class Target:
    """使用者要的一個版本。rarity_id 或 art 是空字串代表不限。"""

    card_number: str
    rarity_id: str = ""
    art: str = ""  # "原圖"、"異圖" 或 ""


@dataclass(frozen=True)
class Judgement:
    verdict: str
    reason: str
    card_number: str = ""  # 確定是哪個版本時才有值
    rarity_id: str = ""
    # 標題沒寫是哪種圖案，依賣家習慣當成原圖。使用者要能看圖確認，沒有商品圖就不能算符合
    assumes_original_art: bool = False
    # 符合，但還有使用者該先確認的事
    warning: str = ""


def normalize(text: str) -> str:
    """全形轉半形、英文轉大寫、統一異體字。"""
    return unicodedata.normalize("NFKC", text).upper().translate(_VARIANTS)


def _contains_number(number: str, text: str) -> bool:
    """卡號前面不能接英文字母、後面不能接數字，避免「SD5」比對到「YSD5」。"""
    return re.search(rf"(?<![A-Z]){re.escape(number)}(?!\d)", text) is not None


def _pair_loose_parts(text: str, known: set[str]) -> tuple[set[str], set[str]]:
    """
    處理系列碼和編號分開寫的卡號，例如「RC04 金亮 JP009」。只認 known 裡有的系列碼。

    Returns:
        （中間只隔罕貴度或空白的卡號, 對不起來時所有可能的卡號）
    """
    packs = {n.split("-")[0] for n in known if "-JP" in n}
    if not packs:
        return set(), set()
    # 完整的卡號和它後面的省略寫法已經確定，不參與配對
    text = _COMPLETE_NUMBERS.sub("#", text)
    pack_pattern = "|".join(map(re.escape, sorted(packs)))
    parts = sorted(
        [
            *re.finditer(rf"(?<![A-Z0-9\-])(?:{pack_pattern})(?![A-Z0-9])", text),
            *_LOOSE_SERIAL.finditer(text),
        ],
        key=lambda m: m.start(),
    )
    # 同一個系列碼寫兩次，以靠近編號的為準
    parts = [
        m for i, m in enumerate(parts)
        if i + 1 == len(parts) or m.group() != parts[i + 1].group()
    ]
    is_pack = [m.group() in packs for m in parts]
    paired = set()
    # 正常是一個系列碼接一個編號，依序出現
    matched = is_pack == [True, False] * (len(parts) // 2)
    if matched:
        for pack, serial in zip(parts[::2], parts[1::2], strict=True):
            between = _RARITY.sub("", text[pack.end():serial.start()])
            if re.sub(r"2[05]TH|[\W_]", "", between):
                matched = False
                break
            paired.add(f"{pack.group()}-{serial.group()}")
    if matched:
        return paired, set()
    serials = {m.group() for m, pack in zip(parts, is_pack, strict=True) if not pack}
    return set(), {
        f"{m.group()}-{serial}"
        for m, pack in zip(parts, is_pack, strict=True) if pack
        for serial in serials
    }


def _find_numbers(text: str, known: set[str]) -> set[str]:
    """找出文字裡的所有卡號。known 用來認出「PE-30」這類沒有固定格式的舊卡號。"""
    found = {number for number in known if _contains_number(number, text)}
    for pattern in (_NUMBER, _NUMBER_NO_HYPHEN):
        for match in pattern.finditer(text):
            pack, serial = match.groups()
            found.add(f"{pack}-{serial}")
            # 「TT01-JPA09/B11」只換最後三碼，前面的「JP」沿用
            shorthand = _SHORTHAND_LETTER if serial[-3].isalpha() else _SHORTHAND_DIGITS
            position = match.end()
            while extra := shorthand.match(text, position):
                separator, prefix, tail = extra.groups()
                full = f"{pack}-{serial[:-3]}{tail}"
                # 只隔空白的可能是賣家自己的編號，確定是這張卡的卡號才算
                if prefix or not separator.isspace() or full in known:
                    found.add(full)
                position = extra.end()
    found |= _pair_loose_parts(text, known)[0]
    # 使用者手動輸入「SD5」這種不完整的卡號時，「SD5-JP001」就是它，不是另一個卡號
    return {n for n in found if not any(n.startswith(f"{part}-") for part in known)}


def _narrow_by_option(numbers: set[str], option: str) -> set[str]:
    """選項只寫卡號的一部分（例如「RC04」「JP009」「B11」）時，用它縮小標題列出的卡號。"""
    tokens = set(re.findall(r"[A-Z0-9]+", option)) - {"20TH", "25TH"}
    narrowed = set()
    for number in numbers:
        pack, _, serial = number.partition("-")
        if tokens & {pack, serial, serial[2:]}:
            narrowed.add(number)
    return narrowed or numbers


def _find_rarities(text: str) -> list[tuple[str, ...]]:
    """文字提到的罕貴度，每個俗稱對應一組可能的 rarity_id。"""
    without_numbers = _NUMBER.sub(" ", text)
    return [_RARITY_BY_WORD[m.group()] for m in _RARITY.finditer(without_numbers)]


def _judge_goods(text: str) -> Judgement | None:
    """賣的不是單張的真卡時回傳判斷，否則回傳 None。"""
    if _ACCESSORY.search(_ACCESSORY_INCLUDED.sub("", text)):
        return Judgement(NO, "賣的是周邊，不是卡片")
    if _NOT_REAL_CARD.search(text):
        return Judgement(NO, "同人卡、自製卡或超大卡")
    if _BUNDLE.search(text) and not _SOLD_SINGLY.search(text):
        return Judgement(NO, "整組販售")
    return None


def _judge_sealed_product(text: str) -> Judgement | None:
    """賣的是整副預組、整盒或整包時回傳判斷，否則回傳 None。"""
    if _LUCKY_BAG.search(text):
        return Judgement(UNCLEAR, "福袋，不確定會拿到哪一張")
    if _SOLD_SINGLY.search(text) or _TAKEN_OUT.search(text):
        return None
    sealed, deck = _SEALED.search(text), _DECK_OR_PACK.search(text)
    if _WHOLE_BOX.search(text) or sealed and deck:
        return Judgement(NO, "賣的是整副預組、整盒或整包，不是單張卡")
    # 有些賣家賣單卡也會寫「套牌」，說明卡片來自預組。寫了罕貴度才像是單卡
    if (sealed or deck or _GIFT_BOX.search(text)) and not _find_rarities(text):
        return Judgement(UNCLEAR, "可能賣的是整副預組或整包，不是單張卡")
    return None


def _judge_language(option: str, text: str, option_decides: bool) -> Judgement | None:
    """不是日文版時回傳判斷，否則回傳 None。"""
    if option_decides or _JAPANESE.search(option):
        text = option
    text = _NOT_FOREIGN.sub("", text)
    if _FOREIGN.search(text):
        if _JAPANESE.search(text):
            return Judgement(UNCLEAR, "同時寫了日文版和其他語言")
        return Judgement(NO, "不是日文版")
    if not KOREAN_PRINT_MATCHES and _KOREAN_PRINT.search(text):
        if _JAPANESE.search(text) and not _KOREAN_PRINT.search(option):
            return Judgement(UNCLEAR, "同時寫了日紙和韓紙")
        return Judgement(NO, "韓紙")
    return None


def _possible_versions(
    numbers: set[str],
    rarities: list[tuple[str, ...]],
    targets: list[Target],
    known: dict[str, Counter],
) -> set[tuple[str, str]]:
    """
    這件商品可能是哪些（卡號, 罕貴度）。罕貴度是空字串代表無從得知。

    知道卡號出過哪些罕貴度時，只在那幾種裡比對，不可能的俗稱會被忽略。
    """
    possible = set()
    for number in numbers:
        if number in known:
            printed = known[number]
            if rarities:
                printed = {next((r for r in ids if r in printed), None) for ids in rarities} - {None}
            possible |= {(number, rarity_id) for rarity_id in printed}
        elif rarities and any(t.card_number == number for t in targets):
            # 查不到版本：俗稱只取最常見的意思。目標是較少見的意思時，不能確定
            wanted = {t.rarity_id for t in targets if t.card_number == number}
            for ids in rarities:
                possible.add((number, ids[0]))
                possible |= {(number, rarity_id) for rarity_id in wanted & set(ids)}
        else:
            possible.add((number, ""))
    return possible


def _is_wanted(version: tuple[str, str], targets: list[Target]) -> bool | None:
    """這個版本是不是目標。罕貴度無從得知時回傳 None。"""
    number, rarity_id = version
    wanted = {t.rarity_id for t in targets if t.card_number == number}
    if not wanted:
        return False
    if "" in wanted:
        return True
    return rarity_id in wanted if rarity_id else None


def _judge_art(arts: set[str], text: str) -> Judgement | None:
    """圖案不是目標、或不能確定時回傳判斷，符合時回傳 None。"""
    alternate, original = _ALTERNATE_ART.search(text), _ORIGINAL_ART.search(text)
    if alternate and original:
        return Judgement(UNCLEAR, "同時寫了原圖和異圖")
    if alternate:
        return None if "異圖" in arts else Judgement(NO, "是異圖，目標是原圖")
    # 賣家通常會特別標明異圖，沒寫就當成原圖。但要的是異圖時不直接刪掉，以免賣家漏寫
    if "原圖" in arts:
        return None
    if original:
        return Judgement(NO, "是原圖，目標是異圖")
    return Judgement(UNCLEAR, "沒有寫是不是異圖")


def _judge_uncertain_number(
    numbers: set[str],
    possible: set[tuple[str, str]],
    targets: list[Target],
    known: dict[str, Counter],
    title: str,
    art_text: str,
) -> Judgement:
    """
    標題列了好幾個卡號，只有一部分是目標時的判斷。

    全部都是同一張卡、同一種罕貴度，圖案也符合時，算符合並提醒卡號不一定。
    """
    unclear = Judgement(UNCLEAR, "列了好幾個卡號，不確定是哪一個")
    # known 是這張卡在 Konami 的所有卡號，不在裡面的就是別張卡
    same_card = numbers | set(_OLD_NUMBER.findall(title)) <= set(known)
    same_rarity = (
        len({rarity_id for _, rarity_id in possible}) == 1
        and {number for number, _ in possible} == numbers
    )
    if not (same_card and same_rarity) or _ONE_OF_EACH.search(title):
        return unclear

    assumes_original_art = False
    for number, rarity_id in possible:
        arts = {
            t.art for t in targets if t.card_number == number and t.rarity_id in ("", rarity_id)
        }
        only_one_art = known[number][rarity_id] == 1
        # 目標沒有異圖，標題寫的異圖就是在說另一個卡號
        if arts and only_one_art and _ALTERNATE_ART.search(art_text):
            return unclear
        if not arts or "" in arts or only_one_art:
            continue
        if _judge_art(arts, art_text):
            return unclear
        elif arts == {"原圖"} and not _ORIGINAL_ART.search(art_text):
            assumes_original_art = True
    return Judgement(
        MATCH,
        "列了好幾個卡號，都是同一張卡、同一種罕貴度",
        assumes_original_art=assumes_original_art,
        warning=f"卡號不一定，標題列了 {'、'.join(sorted(numbers))}",
    )


def judge_listing(
    title: str,
    option: str,
    card_name: str,
    targets: list[Target],
    versions: list[dict],
) -> Judgement:
    """
    判斷一件商品是不是目標版本。

    Args:
        title: 商品標題，不含選項
        option: 選項名稱，沒有選項時是空字串
        card_name: 目標卡名，用來避免把卡名裡的字當成罕貴度
        targets: 使用者可接受的版本，至少一個
        versions: 這張卡出過的所有版本（card_number、rarity_id）。同卡號同罕貴度
            重複出現，代表有兩種以上的圖案。查不到時傳空列表
    """
    targets = [Target(normalize(t.card_number), t.rarity_id, t.art) for t in targets]
    target_numbers = {t.card_number for t in targets}
    known: dict[str, Counter] = {}
    for version in versions:
        known.setdefault(normalize(version["card_number"]), Counter())[version["rarity_id"]] += 1

    name = normalize(card_name)
    option = normalize(option)
    title = _NEGATED_NUMBER.split(_SEARCH_TAG.split(normalize(title), maxsplit=1)[0])[0]
    title, *references = _REFERENCE_TAG.split(title)
    text = f"{title} {option}"

    if judgement := _judge_goods(text):
        return judgement

    recognizable = target_numbers | set(known)
    option_numbers = _find_numbers(option, recognizable)
    # 選項自己就說明賣的是什麼時，不看標題。先去掉卡名，避免把卡名裡的「牌組」當成商品
    goods_option = option.replace(name, " ")
    option_decides_goods = option_numbers or any(
        pattern.search(goods_option)
        for pattern in (_WHOLE_BOX, _DECK_OR_PACK, _GIFT_BOX, _LUCKY_BAG)
    )
    sealed_product = _judge_sealed_product(
        goods_option if option_decides_goods else text.replace(name, " ")
    )
    if sealed_product and sealed_product.verdict == NO:
        return sealed_product
    numbers = option_numbers or _narrow_by_option(_find_numbers(title, recognizable), option)
    if all("-JP" in number for number in target_numbers):
        if judgement := _judge_language(option, text, bool(option_numbers)):
            return judgement
    # 「RC04 SD47 金亮 JP009」：系列碼和編號分開寫，看不出怎麼配
    complete = {"-".join(m.groups()) for m in _NUMBER.finditer(option if option_numbers else title)}
    unpaired = _pair_loose_parts(option if option_numbers else title, recognizable)[1]
    if unpaired & target_numbers and not complete & target_numbers:
        return Judgement(UNCLEAR, "系列碼和編號分開寫，看不出是哪一個卡號")
    if not numbers & target_numbers:
        if not option_numbers and _find_numbers(" ".join(references), recognizable) & target_numbers:
            return Judgement(UNCLEAR, "目標卡號只出現在等號後面，不確定是不是商品本身")
        return Judgement(NO, "不是目標卡號")

    option_rarities = _find_rarities(option.replace(name, " "))
    rarities = option_rarities or _find_rarities(title.replace(name, " "))
    possible = _possible_versions(numbers, rarities, targets, known)
    if not possible:
        return Judgement(UNCLEAR, "寫的罕貴度和卡號對不起來")
    wanted = {_is_wanted(version, targets) for version in possible}
    if wanted == {False}:
        return Judgement(NO, "罕貴度或卡號不是目標")
    if sealed_product:
        return sealed_product
    uncertain_number = wanted != {True} and len({number for number, _ in possible}) > 1
    if uncertain_number and option_numbers:
        return Judgement(UNCLEAR, "選項列了好幾個卡號，不確定是哪一個")
    if wanted != {True} and not uncertain_number:
        return Judgement(UNCLEAR, "看不出是哪一種罕貴度")
    # 「青眼白龍 各版本 [SDK-001]」：選項寫了版本，就不是隨機出貨
    if _RANDOM.search(option if option_numbers or option_rarities else text):
        return Judgement(UNCLEAR, "版本隨機出貨")
    if _MULTIPLE_COPIES.search(text) or _COPIES_IN_OPTION.search(option):
        return Judgement(UNCLEAR, "可能一次賣好幾張")

    art_text = option if _ALTERNATE_ART.search(option) or _ORIGINAL_ART.search(option) else title
    if uncertain_number:
        return _judge_uncertain_number(numbers, possible, targets, known, title, art_text)

    assumes_original_art = False
    for number, rarity_id in sorted(possible):
        arts = {
            t.art
            for t in targets
            if t.card_number == number and t.rarity_id in ("", rarity_id)
        }
        only_one_art = known.get(number, Counter())[rarity_id] == 1
        if "" not in arts and not only_one_art:
            if judgement := _judge_art(arts, art_text):
                return judgement
            # 原圖和異圖都接受時，是哪一種都沒關係
            if arts == {"原圖"} and not _ORIGINAL_ART.search(art_text):
                assumes_original_art = True

    if len(possible) > 1:
        return Judgement(
            MATCH, "可能的版本都是目標", assumes_original_art=assumes_original_art
        )
    [(number, rarity_id)] = possible
    return Judgement(MATCH, "卡號和罕貴度都符合", number, rarity_id, assumes_original_art)


def is_ruled_out_by_title(title: str, targets: list[Target]) -> bool:
    """
    沒有選項的商品，光看標題能不能確定不符，不需要再查詳情。

    標題任何地方（包括「搜:」「=」後面）出現目標卡號就不算確定。沒有出現時，
    judge_listing 的結果和卡片出過哪些版本無關，所以不必先查版本。
    """
    numbers = {normalize(t.card_number) for t in targets}
    if _find_numbers(normalize(title), numbers) & numbers:
        return False
    return judge_listing(title, "", "", targets, []).verdict == NO
