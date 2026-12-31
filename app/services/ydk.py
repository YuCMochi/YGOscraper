"""
app/services/ydk.py - 讀取 .ydk 牌組檔
========================================
.ydk 是純文字，每行一張卡的 passcode，用 #main、#extra、!side 分區，例如：

    #main
    14558127
    14558127
    #extra
    ...
"""
from collections import Counter

from app.services.card_db import CardDatabaseService


def read_deck(content: str, card_db: CardDatabaseService) -> dict:
    """
    數出牌組裡每張卡的張數，主牌組、額外牌組和副牌組加在一起。

    牌組裡的異圖只是外觀，不代表要買異圖，所以和原圖算同一張卡。

    Returns:
        {"cards": 卡片和張數 amount, "unknown": 卡庫裡沒有的 passcode}
    Raises:
        ValueError: 檔案裡沒有任何卡片
    """
    lines = (line.strip() for line in content.lstrip("\ufeff").splitlines())
    counts = Counter(int(line) for line in lines if line.isascii() and line.isdigit() and len(line) <= 12)
    if not counts:
        raise ValueError("檔案裡沒有卡片，請確認是不是 .ydk 牌組檔")

    cards: dict[str, dict] = {}
    unknown = []
    for passcode, amount in counts.items():
        card = card_db.get_card(passcode)
        if card and card["is_alt_art"]:
            card = card_db.get_card(int(card["main_passcode"]))
        if not card:
            unknown.append(str(passcode))
            continue
        cards.setdefault(card["passcode"], {**card, "amount": 0})["amount"] += amount
    return {"cards": list(cards.values()), "unknown": unknown}
