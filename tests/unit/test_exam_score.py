"""卡片判斷準確度評分的測試"""
import copy
import json

import pytest

from exam import score as exam_score
from exam.score import DEFAULT_EXAM, judge, score


def test_mixed_results_match_hand_calculation():
    results = (
        [("match", "match")] * 6
        + [("match", "no")]
        + [("match", "unclear")] * 3
        + [("no", "match")]
        + [("no", "no")] * 5
        + [("no", "unclear")] * 2
        + [("unclear", "match"), ("unclear", "unclear")]
    )
    assert score(results) == pytest.approx(
        {
            "precision": 6 / 8,
            "wrongly_removed": 1 / 10,
            "correct_undecided": 3 / 10,
            "undecided": 6 / 20,
        }
    )


def test_conclusion_shows_correct_cards_left_undecided(monkeypatch, capsys):
    questions = json.loads(DEFAULT_EXAM.read_text(encoding="utf-8"))
    correct = [q["id"] for q in questions if q["verdict"] == "match"]
    monkeypatch.setattr(
        exam_score, "judge", lambda q: "match" if q["id"] == correct[0] else "unclear"
    )
    monkeypatch.setattr("sys.argv", ["score"])
    exam_score.main()
    conclusion = capsys.readouterr().out.strip().splitlines()[-1]
    assert f"{(len(correct) - 1) / len(correct):.1%} 被答成無法判斷" in conclusion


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
    # 目前沒有「看不出來」的題目，Mochi 判斷後都有了答案
    assert {q["verdict"] for q in questions} == {"match", "no"}
