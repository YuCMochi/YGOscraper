"""
exam/score.py - 卡片判斷準確度評分
==================================
把考卷裡的每件商品交給 DataCleaner 判斷，再和標註答案比對。

使用方法（在專案根目錄執行）：
    python -m exam.score              # 開發用 200 題
    python -m exam.score 其他考卷.json
"""
import csv
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from app.services.cleaner_service import JUDGED_FILENAME, DataCleaner

DEFAULT_EXAM = Path(__file__).parent / "listings.json"
# 每張卡出過的（卡號, rarity_id），2026-12-31 用 app 的 Konami 爬蟲抓的。
# 存成檔案，評分時就不用連線，每次成績也相同
VERSIONS = json.loads((Path(__file__).parent / "versions.json").read_text(encoding="utf-8"))
PRECISION_MIN = 0.98
WRONGLY_REMOVED_MAX = 0.05


def judge(question: dict) -> str:
    """回傳程式對這一題的判斷：match（符合）、no（不符）或 unclear（無法判斷）。"""
    target = question["target"]
    cart = {
        "shopping_cart": [
            {
                "card_name_zh": target["card"],
                "cid": 1,  # 版本固定從 versions.json 讀，編號不影響結果
                "target_card_numbers": [
                    {
                        "card_number": target["card_number"],
                        "rarity_id": target["rarity_id"],
                        "art": target.get("art"),
                    }
                ],
            }
        ]
    }
    versions = [
        {"card_number": number, "rarity_id": rarity_id}
        for number, rarity_id in VERSIONS[target["card"]]
    ]
    row = {"search_card_name": target["card"], **question["listing"]}

    with tempfile.TemporaryDirectory() as folder:
        cart_path, raw_path, cleaned_path = (
            Path(folder) / name for name in ("cart.json", "raw.csv", "cleaned.csv")
        )
        cart_path.write_text(json.dumps(cart, ensure_ascii=False), encoding="utf-8")
        with open(raw_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=row)
            writer.writeheader()
            writer.writerow(row)
        cleaner = DataCleaner(get_versions=lambda cid: versions)
        cleaner.clean(str(raw_path), str(cleaned_path), str(cart_path))
        with open(Path(folder) / JUDGED_FILENAME, encoding="utf-8", newline="") as f:
            [judged] = csv.DictReader(f)
        return judged["verdict"]


def score(results: list[tuple[str, str]]) -> dict:
    """
    計算成績。results 是 (標註答案, 程式判斷) 的列表。

    標註為「看不出來」的商品如果被程式標成符合，算推薦錯誤，因為沒有依據。
    分母是 0 時，該項成績是 None。
    """

    def ratio(part: int, whole: int) -> float | None:
        return part / whole if whole else None

    truths_of_recommended = [truth for truth, guess in results if guess == "match"]
    guesses_of_correct = [guess for truth, guess in results if truth == "match"]
    return {
        "precision": ratio(truths_of_recommended.count("match"), len(truths_of_recommended)),
        "wrongly_removed": ratio(guesses_of_correct.count("no"), len(guesses_of_correct)),
        "correct_undecided": ratio(guesses_of_correct.count("unclear"), len(guesses_of_correct)),
        "undecided": ratio(sum(guess == "unclear" for _, guess in results), len(results)),
    }


def main() -> int:
    exam_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_EXAM
    questions = json.loads(exam_path.read_text(encoding="utf-8"))

    results = []
    by_scenario = defaultdict(list)
    mistakes = []
    for question in questions:
        truth, guess = question["verdict"], judge(question)
        results.append((truth, guess))
        by_scenario[question["scenario"]].append((truth, guess))
        if guess == "match" and truth != "match" or guess == "no" and truth == "match":
            mistakes.append((question, truth, guess))

    def percent(value: float | None) -> str:
        return "無資料" if value is None else f"{value:.1%}"

    print("錯誤的題目（標註答案 -> 程式判斷）：")
    for question, truth, guess in mistakes:
        target = question["target"]
        print(
            f"  {question['id']} {truth} -> {guess}  "
            f"目標 {target['card_number']} {target['rarity']} {target['art'] or ''}  "
            f"{question['listing']['product_name']}"
        )

    print(f"\n{'推薦正確率':　<8}{'誤刪率':　<6}{'對的卡無法判斷':　<9}{'無法判斷':　<6}題數  情境")
    for scenario, group in [*by_scenario.items(), ("全部", results)]:
        s = score(group)
        print(
            f"{percent(s['precision']):<14}{percent(s['wrongly_removed']):<10}"
            f"{percent(s['correct_undecided']):<16}"
            f"{percent(s['undecided']):<12}{len(group):<5} {scenario}"
        )

    total = score(results)
    passed = (
        total["precision"] is not None
        and total["wrongly_removed"] is not None
        and total["precision"] >= PRECISION_MIN
        and total["wrongly_removed"] <= WRONGLY_REMOVED_MAX
    )
    print(
        f"\n{'合格' if passed else '不合格'}"
        f"（推薦正確率要 {PRECISION_MIN:.0%} 以上，誤刪率要 {WRONGLY_REMOVED_MAX:.0%} 以下）。"
        f"對的卡有 {percent(total['correct_undecided'])} 被答成無法判斷，這一項沒有門檻。"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
