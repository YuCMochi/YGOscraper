"""卡片判斷準確度評分的測試"""
import copy
import json

from exam.score import DEFAULT_EXAM, judge, score


def test_unclear_listing_recommended_counts_as_wrong():
    results = [("match", "match"), ("unclear", "match"), ("no", "match"), ("no", "no")]
    assert score(results)["precision"] == 1 / 3


def test_undecided_correct_card_is_not_counted_as_removed():
    results = [("match", "no"), ("match", "unclear"), ("match", "match"), ("match", "match")]
    s = score(results)
    assert s["wrongly_removed"] == 1 / 4
    assert s["undecided"] == 1 / 4


def test_nothing_recommended_has_no_precision():
    assert score([("no", "no")])["precision"] is None


def test_judge_uses_the_real_cleaner():
    question = {
        "target": {"card": "灰流麗", "card_number": "RC04-JP009", "rarity_id": "5"},
        "listing": {
            "product_id": "1",
            "product_name": "遊戲王 RC04-JP009 灰流麗 半鑽",
            "seller_id": "s",
            "price": 100,
            "alt_price": False,
            "image_url": "",
        },
    }
    assert judge(question) == "match"

    other_card = copy.deepcopy(question)
    other_card["listing"]["product_name"] = "遊戲王 RC04-JP005 增殖的G 半鑽"
    assert judge(other_card) == "no"


def test_exam_has_200_distinct_labelled_listings():
    questions = json.loads(DEFAULT_EXAM.read_text(encoding="utf-8"))
    assert len({q["listing"]["product_id"] for q in questions}) == 200
    assert {q["verdict"] for q in questions} == {"match", "no", "unclear"}
