"""version_matcher 的測試：什麼樣的標題和選項，應該判斷成哪一種答案"""
import pytest

from app.services import version_matcher
from app.services.version_matcher import Target, judge_listing

# 節錄自 Konami 官網的灰流麗。同卡號同罕貴度重複，代表有原圖和異圖
VERSIONS = [
    {"card_number": number, "rarity_id": rarity_id}
    for number, rarity_id in [
        ("SD47-JP015", "1"),
        ("TT01-JPA09", "1"), ("TT01-JPB11", "1"),
        ("RC04-JP009", "4"), ("RC04-JP009", "5"), ("RC04-JP009", "15"), ("RC04-JP009", "51"),
        ("PAC1-JP016", "3"), ("PAC1-JP016", "5"), ("PAC1-JP016", "5"),
        ("PAC1-JP016", "36"), ("PAC1-JP016", "36"),
        ("20TH-JPC85", "5"), ("20TH-JPC85", "11"),
        ("RC03-JP010", "5"), ("RC03-JP010", "38"),
    ]
]


def verdict(title, *targets, option="", versions=VERSIONS, card_name="灰流麗"):
    targets = [Target(*target) for target in targets]
    return judge_listing(title, option, card_name, targets, versions).verdict


@pytest.mark.parametrize("title, target, expected", [
    # 只出過一種罕貴度，卡號對就能確定
    ("SD47-JP015 灰流麗", ("SD47-JP015", "1"), "match"),
    # 出過好幾種，要看關鍵字
    ("RC04-JP009 灰流麗 半鑽", ("RC04-JP009", "5"), "match"),
    ("RC04-JP009 灰流麗 SER", ("RC04-JP009", "5"), "match"),
    ("RC04-JP009 灰流麗 半鑽", ("RC04-JP009", "4"), "no"),
    ("RC04-JP009 灰流麗", ("RC04-JP009", "5"), "unclear"),
    ("RC04-JP009 灰流麗 金亮/半鑽", ("RC04-JP009", "5"), "unclear"),
    ("rc04-jp009 灰流麗（25th 金鑽）", ("RC04-JP009", "51"), "match"),
    ("RC04 JP009 灰流麗 半鑽", ("RC04-JP009", "5"), "match"),
    # 較長的詞優先
    ("20TH-JPC85 灰流麗 鑽面金亮", ("20TH-JPC85", "11"), "match"),
    # 這個卡號的金亮只有鑽面金亮；RC03 的黃金只有高級黃金
    ("20TH-JPC85 灰流麗 金亮", ("20TH-JPC85", "11"), "match"),
    ("RC03-JP010 灰流麗 黃金", ("RC03-JP010", "38"), "match"),
    ("20TH-JPC85 灰流麗 金亮彩鑽", ("20TH-JPC85", "11"), "match"),
    # 寫了這個卡號沒出過的罕貴度
    ("RC04-JP009 灰流麗 古文鑽", ("RC04-JP009", "5"), "unclear"),
])
def test_rarity(title, target, expected):
    assert verdict(title, target) == expected


@pytest.mark.parametrize("title, target, expected", [
    ("SD47-JP015 灰流麗 搜:RC04-JP009", ("RC04-JP009", "5"), "no"),
    ("RC04-JP009 灰流麗 金亮 搜:半鑽 SD47-JP015", ("RC04-JP009", "4"), "match"),
    ("PAC1-JP016 灰流麗 亮面 非RC04-JP009 半鑽", ("RC04-JP009", "5"), "no"),
    # 罕貴度能區分是哪一個卡號
    ("SD47-JP015 RC04-JP009 灰流麗 普卡", ("SD47-JP015", "1"), "match"),
    ("SD47-JP015 RC04-JP009 灰流麗 普卡", ("RC04-JP009", "5"), "no"),
    # 別張卡的卡號，可能是一起賣或寫錯
    ("SD47-JP015 SD47-JP016 灰流麗 增殖的G 普卡", ("SD47-JP015", "1"), "unclear"),
])
def test_several_numbers_in_title(title, target, expected):
    assert verdict(title, target) == expected


@pytest.mark.parametrize("title, option, target, expected", [
    # 都是灰流麗的普卡，只是卡號不一定
    ("TT01-JPA09 SD47-JP015 灰流麗 普卡", "", ("SD47-JP015", "1"), "match"),
    ("TT01-JPA09/B11 灰流麗 普卡", "", ("TT01-JPA09", "1"), "match"),
    ("TT01-JPA09 SD47-JP015 灰流麗 普卡", "98分", ("SD47-JP015", "1"), "match"),
    # 混了別張卡，就算標題只寫灰流麗
    ("SD47-JP015 SD47-JP016 灰流麗 普卡", "", ("SD47-JP015", "1"), "unclear"),
    ("TT01-JPA09 SD47-JP015 SD47-JP016 灰流麗 普卡", "", ("SD47-JP015", "1"), "unclear"),
    ("TT01-JPA09 SD47-JP015 LB-12 灰流麗 普卡", "", ("SD47-JP015", "1"), "unclear"),
    # 罕貴度不同，或其中一個卡號沒出過寫的罕貴度
    ("SD47-JP015 RC04-JP009 灰流麗", "", ("SD47-JP015", "1"), "unclear"),
    ("RC04-JP009 PAC1-JP016 灰流麗 金亮/半鑽", "", ("RC04-JP009", "5"), "unclear"),
    ("RC04-JP009 PAC1-JP016 SD47-JP015 灰流麗 半鑽", "", ("RC04-JP009", "5"), "unclear"),
    # 選項指定了卡號
    ("TT01-JPA09 SD47-JP015 灰流麗 普卡", "TT01-JPA09", ("SD47-JP015", "1"), "no"),
    ("TT01-JPA09 SD47-JP015 灰流麗 普卡", "TT01", ("SD47-JP015", "1"), "no"),
    ("灰流麗 普卡", "TT01-JPA09 SD47-JP015", ("SD47-JP015", "1"), "unclear"),
    # 目標卡號只在「搜」後面
    ("TT01-JPA09 TT01-JPB11 灰流麗 普卡 搜:SD47-JP015", "", ("SD47-JP015", "1"), "no"),
    # 圖案：RC04 沒有異圖，寫異圖就是在說 PAC1
    ("RC04-JP009 PAC1-JP016 灰流麗 半鑽 異圖", "", ("RC04-JP009", "5", "原圖"), "unclear"),
    ("RC04-JP009 PAC1-JP016 灰流麗 半鑽 異圖", "", ("RC04-JP009", "5"), "unclear"),
    ("RC04-JP009 PAC1-JP016 灰流麗 半鑽 異圖", "", ("PAC1-JP016", "5", "原圖"), "unclear"),
    ("RC04-JP009 PAC1-JP016 灰流麗 半鑽 異圖", "", ("PAC1-JP016", "5", "異圖"), "match"),
    ("RC04-JP009 PAC1-JP016 灰流麗 半鑽", "", ("PAC1-JP016", "5", "異圖"), "unclear"),
    ("RC04-JP009 PAC1-JP016 灰流麗 半鑽", "", ("PAC1-JP016", "5", "原圖"), "match"),
    # 其他不確定的事仍然優先
    ("TT01-JPA09 SD47-JP015 灰流麗 普卡 隨機出貨", "", ("SD47-JP015", "1"), "unclear"),
])
def test_same_card_with_uncertain_number(title, option, target, expected):
    judgement = judge_listing(title, option, "灰流麗", [Target(*target)], VERSIONS)
    assert judgement.verdict == expected
    assert ("卡號不一定" in judgement.warning) == (expected == "match")


@pytest.mark.parametrize("title, option, target, expected", [
    # 系列碼和編號中間只隔罕貴度或空白
    ("RC04 半鑽 JP009 灰流麗", "", ("RC04-JP009", "5"), "match"),
    ("RC04 (25th 金鑽) JP009 灰流麗", "", ("RC04-JP009", "51"), "match"),
    ("RC04 半鑽 JP009 灰流麗", "", ("RC04-JP009", "4"), "no"),
    ("RC04- JP009 灰流麗 半鑽", "", ("RC04-JP009", "5"), "match"),
    ("20TH - JPC85 灰流麗 半鑽", "", ("20TH-JPC85", "5"), "match"),
    ("RC04 灰流麗 RC04 JP009 半鑽", "", ("RC04-JP009", "5"), "match"),
    ("灰流麗", "RC04 半鑽 JP009", ("RC04-JP009", "5"), "match"),
    # 各自成對
    ("RC04 半鑽 JP009 PAC1 半鑽 JP016 灰流麗", "", ("PAC1-JP016", "5"), "match"),
    # 對不起來
    ("RC04 PAC1 半鑽 JP009 JP016 灰流麗", "", ("RC04-JP009", "5"), "unclear"),
    ("RC04 PAC1 半鑽 JP016 灰流麗", "", ("PAC1-JP016", "5"), "unclear"),
    ("RC04 半鑽 JP009 JP016 灰流麗", "", ("RC04-JP009", "5"), "unclear"),
    ("JP009 灰流麗 半鑽 RC04", "", ("RC04-JP009", "5"), "unclear"),
    ("RC04 灰流麗 半鑽 JP009", "", ("RC04-JP009", "5"), "unclear"),
    # 編號是別張卡，或只出現在「搜」「非」後面
    ("RC04 半鑽 JP010 浮幽櫻", "", ("RC04-JP009", "5"), "no"),
    ("SD47-JP015 灰流麗 普卡 搜:RC04 半鑽 JP009", "", ("RC04-JP009", "5"), "no"),
    ("SD47-JP015 灰流麗 普卡 非RC04 半鑽 JP009", "", ("RC04-JP009", "5"), "no"),
    # 已經有完整的卡號
    ("RC04盒 PAC1-JP016 灰流麗 半鑽", "", ("PAC1-JP016", "5"), "match"),
    ("TT01-JPA09.JPB11 灰流麗 普卡", "", ("TT01-JPB11", "1"), "match"),
    ("TT01-JPA09 JPB11 灰流麗 普卡", "", ("TT01-JPB11", "1"), "match"),
])
def test_number_written_in_parts(title, option, target, expected):
    assert verdict(title, target, option=option) == expected


@pytest.mark.parametrize("words, option, expected", [
    ("3張一起賣", "", "no"),
    ("三張一起售", "", "no"),
    ("三張一起！實用魔法！", "", "no"),  # 取自露天商品
    ("(隱普) 三張一起！", "", "no"),
    ("三張一起", "", "no"),
    ("三張一起 1201", "", "no"),
    ("三張一起，現貨", "", "no"),
    ("3張壹套", "", "no"),
    ("3張合售 不拆賣", "", "no"),
    ("3張一標", "", "no"),
    ("一標3張", "", "no"),
    ("一次賣3張", "", "no"),
    ("不單賣", "", "no"),
    ("10張一組", "", "no"),
    ("", "3張合售不拆賣 數量請按3", "no"),
    ("", "半鑽三張", "unclear"),
    # 只是數量，或可以只買一張
    ("庫存3張", "", "match"),
    ("現貨3張", "", "match"),
    ("可買3張", "", "match"),
    ("3張免運", "", "match"),
    ("3張一起寄", "", "match"),
    ("3張一起出貨", "", "match"),
    ("3張一起買免運", "", "match"),
    ("1張", "", "match"),
    ("3張一起賣 可單買", "", "match"),
    ("", "半鑽 庫存3張", "match"),
    ("", "半鑽 1張", "match"),
])
def test_several_copies_sold_together(words, option, expected):
    assert verdict(f"RC04-JP009 灰流麗 半鑽 {words}", ("RC04-JP009", "5"), option=option) == expected


def test_one_of_each_number_is_not_a_single_card():
    title = "TT01-JPA09 SD47-JP015 灰流麗 普卡 各一張"
    assert verdict(title, ("SD47-JP015", "1")) == "unclear"


@pytest.mark.parametrize("negation", [
    "非TT01-JPA09", "非:TT01-JPA09", "非：TT01-JPA09", "（非正刻 TT01-JPA09）", "非副刻:TT01-JPA09",
    "不是TT01-JPA09",
])
def test_negated_number_is_not_what_is_sold(negation):
    title = f"SD47-JP015 灰流麗 普卡 {negation}"
    assert verdict(title, ("TT01-JPA09", "1")) == "no"
    # 前面的卡號才是商品，而且很確定，不用提醒
    judgement = judge_listing(title, "", "灰流麗", [Target("SD47-JP015", "1")], VERSIONS)
    assert (judgement.verdict, judgement.warning) == ("match", "")


def test_negated_language_is_not_a_negated_number():
    assert verdict("灰流麗 普卡 非亞英 SD47-JP015", ("SD47-JP015", "1")) == "match"


def test_uncertain_number_needs_card_data():
    """查不到版本資料時，沒辦法確認是不是同一張卡"""
    title = "TT01-JPA09 SD47-JP015 灰流麗 普卡"
    assert verdict(title, ("SD47-JP015", "1"), versions=[]) == "unclear"


def test_uncertain_number_without_art_wording_needs_a_photo():
    title = "RC04-JP009 PAC1-JP016 灰流麗 半鑽"
    target = Target("PAC1-JP016", "5", "原圖")
    assert judge_listing(title, "", "灰流麗", [target], VERSIONS).assumes_original_art


@pytest.mark.parametrize("option, target, expected", [
    ("SD47-JP015 普卡", ("SD47-JP015", "1"), "match"),
    ("SD47-JP015 普卡", ("RC04-JP009", "5"), "no"),
    ("RC04 半鑽", ("RC04-JP009", "5"), "match"),
    ("半鑽", ("RC04-JP009", "5"), "unclear"),  # PAC1 也有半鑽
    ("SD47-JP016 增殖的G", ("SD47-JP015", "1"), "no"),
    ("98分", ("RC04-JP009", "5"), "unclear"),
])
def test_option_overrides_title(option, target, expected):
    title = "SD47-JP015 RC04-JP009 PAC1-JP016 灰流麗 普卡/半鑽 各版本"
    assert verdict(title, target, option=option) == expected


@pytest.mark.parametrize("title_words, option, target, expected", [
    # 標題寫半鑽，但選到的是金亮
    ("半鑽", "金亮", "5", "no"),
    ("半鑽", "金亮", "4", "match"),
    # 標題列出所有罕貴度，由選項決定是哪一種
    ("金亮 半鑽", "金亮", "4", "match"),
    ("金亮 半鑽", "金亮", "5", "no"),
    ("金亮 半鑽", "半鑽", "5", "match"),
    ("金亮 半鑽", "半鑽", "4", "no"),
])
def test_option_rarity_overrides_title(title_words, option, target, expected):
    title = f"RC04-JP009 灰流麗 {title_words}"
    assert verdict(title, ("RC04-JP009", target), option=option) == expected


@pytest.mark.parametrize("words, rarity_id", [
    ("普卡", "1"), ("普鑽", "9"), ("普卡碎鑽", "9"), ("半鑽", "5"), ("紅字半鑽", "50"),
])
def test_number_with_similar_rarity_names(words, rarity_id):
    """23PP-JP020 有普卡和普鑽、半鑽和紅字半鑽，俗稱很像但是不同版本"""
    versions = [{"card_number": "23PP-JP020", "rarity_id": r} for r in ("1", "3", "5", "9", "50")]
    for target in ("1", "3", "5", "9", "50"):
        expected = "match" if target == rarity_id else "no"
        assert verdict(f"23PP-JP020 閃刀姬-零 {words}", ("23PP-JP020", target),
                       versions=versions, card_name="閃刀姬-零") == expected


def test_any_accepted_version_is_enough():
    title = "TT01-JPA09 SD47-JP015 灰流麗 普卡"
    targets = [Target("TT01-JPA09", "1"), Target("SD47-JP015", "1")]
    judgement = judge_listing(title, "", "灰流麗", targets, VERSIONS)
    # 兩個卡號都可以，就不用提醒
    assert (judgement.verdict, judgement.warning) == ("match", "")


@pytest.mark.parametrize("title, art, expected", [
    ("PAC1-JP016 灰流麗 半鑽 異圖", "異圖", "match"),
    ("PAC1-JP016 灰流麗 半鑽 異圖", "原圖", "no"),
    ("PAC1-JP016 灰流麗 半鑽 異圖", "", "match"),
    ("PAC1-JP016 灰流麗 半鑽", "原圖", "match"),
    ("PAC1-JP016 灰流麗 半鑽", "異圖", "unclear"),
    ("PAC1-JP016 灰流麗 半鑽 原圖/異圖", "原圖", "unclear"),
])
def test_art(title, art, expected):
    assert verdict(title, ("PAC1-JP016", "5", art)) == expected


def test_art_is_ignored_when_only_one_was_printed():
    assert verdict("RC04-JP009 灰流麗 半鑽 異圖", ("RC04-JP009", "5", "原圖")) == "match"


@pytest.mark.parametrize("title, expected", [
    ("亞英 RC04-AE009 灰流麗 半鑽 RC04-JP009", "no"),
    ("RC04-JP009 灰流麗 半鑽 簡中", "no"),
    ("RC04-JP009 灰流麗 半鑽 日紙 非亞英", "match"),
    ("RC04-JP009 灰流麗 半鑽 三張一組", "no"),
    ("RC04-JP009 灰流麗 半鑽 三張一組，可單買", "match"),
    ("RC04-JP009 灰流麗 半鑽 x3", "unclear"),
    ("RC04-JP009 灰流麗 半鑽 同人卡", "no"),
    ("RC04-JP009 灰流麗 半鑽 附卡套", "match"),
    ("RC04-JP009 灰流麗 半鑽 版本隨機", "unclear"),
    ("RC04-JP009 灰流麗 半鑽 卡況隨機", "match"),
    ("灰流麗 半鑽 =RC04-JP009", "unclear"),
])
def test_language_and_what_is_sold(title, expected):
    assert verdict(title, ("RC04-JP009", "5")) == expected


@pytest.mark.parametrize("title, option, accepted, expected", [
    ("韓紙 RC04-JP009 灰流麗 半鑽", "", True, "match"),
    ("韓紙 RC04-JP009 灰流麗 半鑽", "", False, "no"),
    ("RC04-JP009 灰流麗 半鑽 日紙/韓紙", "日紙", False, "match"),
    ("RC04-JP009 灰流麗 半鑽 日紙/韓紙", "韓紙", False, "no"),
    ("RC04-JP009 灰流麗 半鑽 日紙/韓紙", "", False, "unclear"),
])
def test_korean_print_can_be_switched(monkeypatch, title, option, accepted, expected):
    monkeypatch.setattr(version_matcher, "KOREAN_PRINT_MATCHES", accepted)
    assert verdict(title, ("RC04-JP009", "5"), option=option) == expected


@pytest.mark.parametrize("title, target, expected", [
    ("RC04-JP009 灰流麗 半鑽", ("RC04-JP009", "5"), "match"),
    ("RC04-JP009 灰流麗 半鑽", ("RC04-JP009", "4"), "no"),
    ("RC04-JP009 灰流麗", ("RC04-JP009", "5"), "unclear"),
    ("RC04-JP009 灰流麗", ("RC04-JP009", ""), "match"),
    ("20TH-JPC85 灰流麗 金亮", ("20TH-JPC85", "11"), "unclear"),
])
def test_unknown_versions_fall_back_to_title(title, target, expected):
    """查不到 Konami 資料，或卡號是使用者手動輸入時"""
    assert verdict(title, target, versions=[]) == expected


def test_card_name_is_not_read_as_rarity():
    versions = [
        {"card_number": "SR08-JP001", "rarity_id": "1"},
        {"card_number": "SR08-JP001", "rarity_id": "8"},
    ]
    title = "SR08-JP001 黃金卿 黃金國巫妖 普卡"
    target = ("SR08-JP001", "1")
    assert verdict(title, target, versions=versions, card_name="黃金卿 黃金國巫妖") == "match"


@pytest.mark.parametrize("title, option, expected", [
    # 整副、整盒、整包，標題照樣列出裡面的卡號（寫法取自露天商品）
    ("SD47 青眼的光臨 套牌 (全新未拆封) SD47-JP015", "", "no"),
    ("SD47 青眼的光臨 預組 全新未開封 SD47-JP015 普卡", "", "no"),
    ("SD47 起始牌組 原盒 SD47-JP015", "", "no"),
    ("SD47-JP015 SD47 一盒", "", "no"),
    ("全新品 韓紙 公司貨 SD47 套牌 SD47-JP015", "", "unclear"),
    ("已拆封 注意內缺SD47-JP015 灰流麗 SD47 套牌", "", "unclear"),
    ("SD47 青眼的光臨 全新未拆封 SD47-JP015", "", "unclear"),
    # 能確定不是目標時，仍然是不符
    ("SD47 青眼的光臨 全新未拆封 搜:SD47-JP015", "", "no"),
    # 從套牌拆出的單卡
    ("SD47-JP015 灰流麗 韓紙 套牌 普卡", "", "match"),
    ("SD47-JP015 灰流麗 套牌拆出", "", "match"),
    ("SD47-JP015 灰流麗 預組單卡 全新", "", "match"),
    ("SD47-JP015 灰流麗 ＊拆封即入套＊", "", "match"),
    ("SD47-JP015 灰流麗 額外牌組 備牌", "", "match"),
    ("SD47-JP015 灰流麗 普卡 補充包 SD47", "", "match"),
    # 福袋和禮盒，標題也會列出裡面的卡
    ("福袋 內含 SD47-JP015 灰流麗", "", "unclear"),
    ("福袋 隨機一張 單卡 SD47-JP015 灰流麗 普卡", "", "unclear"),
    ("DIMENSION BOX 次元禮盒 (全新公司貨) SD47-JP015", "", "unclear"),
    ("15周 禮盒 SD47-JP015 灰流麗 普卡", "", "match"),
    # 宣傳卡的包裝
    ("SD47-JP015 灰流麗 含紙袋未拆全新", "", "match"),
    ("SD47-JP015 灰流麗 含書未拆", "", "match"),
    # 同一個賣場可以選單卡或整盒
    ("SD47 套牌 全新未拆封 / 單卡", "SD47-JP015 普卡", "match"),
    ("SD47 青眼的光臨 套牌 全新未拆封", "SD47-JP015", "match"),
    ("SD47-JP015 灰流麗 普卡", "整盒", "no"),
    ("SD47-JP015 灰流麗 普卡", "套牌全新未拆", "no"),
])
def test_decks_and_boxes_are_not_single_cards(title, option, expected):
    assert verdict(title, ("SD47-JP015", "1"), option=option) == expected


@pytest.mark.parametrize("card_name, title", [
    ("影之牌組破壞病毒", "SR06-JP034 影之牌組破壞病毒"),
    ("影之牌組破壞病毒", "SR06-JP034 影的牌組破壞病毒"),  # 賣家的俗寫
    ("影之牌組破壞病毒", "SR06-JP034 影之牌組破壞病毒 未拆封 普卡"),
    ("影之牌組破壞病毒", "SR06-JP034 影的牌組破壞病毒 未拆封 普卡"),
    ("牌組封鎖", "SR06-JP034 牌組封鎖 全新"),
])
def test_card_name_with_deck_in_it(card_name, title):
    versions = [{"card_number": "SR06-JP034", "rarity_id": "1"}]
    assert verdict(title, ("SR06-JP034", "1"), versions=versions, card_name=card_name) == "match"
    # 整副預組仍然認得出來
    deck = f"SR06 闇黑的咒縛 套牌 全新未拆封 {title}"
    assert verdict(deck, ("SR06-JP034", "1"), versions=versions, card_name=card_name) == "no"
