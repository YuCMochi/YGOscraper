"""
tests/unit/test_calculator.py - PurchaseOptimizer unit tests

Tests call _solve() directly with in-memory data to avoid external I/O.
Output files (log + JSON) are written to a tmp_dir fixture.
"""
import json

import pulp
import pytest

from app.services.calculator_service import PurchaseOptimizer


def _make_listing(product_id, card_name, seller_id, price, stock):
    return {
        "listing_id": product_id,
        "search_card_name": card_name,
        "seller_id": seller_id,
        "price": price,
        "stock_qty": stock,
        "product_id": str(product_id),
        "product_name": f"{card_name} item",
        "post_time": "2024-01-01",
        "image_url": "",
    }


@pytest.fixture
def optimizer():
    return PurchaseOptimizer()


class TestSingleSellerOptimal:
    def test_single_seller_best_solution(self, optimizer, tmp_dir):
        """4.1 市場只有一個賣家且庫存足夠時，結果只使用該賣家"""
        data = [_make_listing(0, "青眼白龍", "seller_A", 200, 3)]
        needed = {"青眼白龍": 1}
        log_path = str(tmp_dir / "test.log")
        json_path = str(tmp_dir / "result.json")

        result = optimizer._solve(data, needed, 60, 0, log_path, json_path)

        assert "seller_A" in result["sellers"]
        assert result["summary"]["sellers_count"] == 1
        assert result["summary"]["grand_total"] == 200 + 60  # price + 1 shipping


class TestMultiSellerOptimal:
    def test_multi_seller_best_solution(self, optimizer, tmp_dir):
        """4.2 多賣家：選出含運費的最低組合"""
        # seller_A: 青眼白龍 500元, seller_B: 青眼白龍 100元
        # 兩家都需運費60元，所以 seller_B 總價 160 < seller_A 總價 560
        data = [
            _make_listing(0, "青眼白龍", "seller_A", 500, 5),
            _make_listing(1, "青眼白龍", "seller_B", 100, 5),
        ]
        needed = {"青眼白龍": 1}
        log_path = str(tmp_dir / "test.log")
        json_path = str(tmp_dir / "result.json")

        result = optimizer._solve(data, needed, 60, 0, log_path, json_path)

        assert "seller_B" in result["sellers"]
        assert "seller_A" not in result["sellers"]
        assert result["summary"]["grand_total"] == 100 + 60

    def test_cross_seller_is_cheaper(self, optimizer, tmp_dir):
        """4.2 跨賣家組合更便宜時選跨賣家"""
        # 青眼白龍只有 seller_A 有（200元）
        # 黑魔術師只有 seller_B 有（100元）
        # 兩家各一運費：60 * 2 = 120
        data = [
            _make_listing(0, "青眼白龍", "seller_A", 200, 1),
            _make_listing(1, "黑魔術師", "seller_B", 100, 1),
        ]
        needed = {"青眼白龍": 1, "黑魔術師": 1}
        log_path = str(tmp_dir / "test.log")
        json_path = str(tmp_dir / "result.json")

        result = optimizer._solve(data, needed, 60, 0, log_path, json_path)

        assert result["summary"]["sellers_count"] == 2
        assert result["summary"]["grand_total"] == 200 + 100 + 60 * 2


class TestMissingCards:
    def _solve(self, optimizer, tmp_dir, data, needed, min_purchase=0):
        return optimizer._solve(
            data, needed, 60, min_purchase, str(tmp_dir / "a.log"), str(tmp_dir / "a.json")
        )

    def test_insufficient_stock_buys_what_is_available(self, optimizer, tmp_dir):
        """4.3 庫存不足時有幾張買幾張，其他卡照算"""
        data = [
            _make_listing(0, "青眼白龍", "seller_A", 200, 1),
            _make_listing(1, "黑魔術師", "seller_B", 100, 1),
        ]
        result = self._solve(optimizer, tmp_dir, data, {"青眼白龍": 3, "黑魔術師": 1})

        assert result["missing_cards"] == [
            {"card_name_zh": "青眼白龍", "required": 3, "missing": 2, "out_of_stock": 2,
             "below_min_purchase": 0, "has_listing": True, "unclear_listings": 0, "not_choice_listings": 0,
             "unknown_choice_listings": 0}
        ]
        assert result["summary"]["grand_total"] == 200 + 60 + 100 + 60

    def test_card_with_no_listing(self, optimizer, tmp_dir):
        data = [_make_listing(0, "黑魔術師", "seller_B", 100, 1)]
        result = self._solve(optimizer, tmp_dir, data, {"青眼白龍": 1, "黑魔術師": 1})

        (card,) = result["missing_cards"]
        assert (card["card_name_zh"], card["missing"], card["has_listing"]) == ("青眼白龍", 1, False)
        assert result["summary"]["grand_total"] == 160

    def test_min_purchase_blocks_only_one_card(self, optimizer, tmp_dir):
        """唯一的賣家湊不到低消時，只缺那張卡"""
        data = [
            _make_listing(0, "青眼白龍", "seller_A", 50, 5),
            _make_listing(1, "黑魔術師", "seller_B", 150, 5),
        ]
        result = self._solve(
            optimizer, tmp_dir, data, {"青眼白龍": 1, "黑魔術師": 1}, min_purchase=100
        )

        assert result["missing_cards"] == [
            {"card_name_zh": "青眼白龍", "required": 1, "missing": 1, "out_of_stock": 0,
             "below_min_purchase": 1, "has_listing": True, "unclear_listings": 0, "not_choice_listings": 0,
             "unknown_choice_listings": 0}
        ]
        assert result["summary"]["grand_total"] == 210

    def test_both_reasons_are_counted_separately(self, optimizer, tmp_dir):
        """需要 3 張、市場只有 2 張，其中 1 張的賣家湊不到低消"""
        data = [
            _make_listing(0, "青眼白龍", "seller_A", 150, 1),
            _make_listing(1, "青眼白龍", "seller_B", 50, 1),
        ]
        result = self._solve(optimizer, tmp_dir, data, {"青眼白龍": 3}, min_purchase=100)

        (card,) = result["missing_cards"]
        assert (card["missing"], card["out_of_stock"], card["below_min_purchase"]) == (2, 1, 1)
        assert result["summary"]["grand_total"] == 210

    def test_nothing_available(self, optimizer, tmp_dir):
        result = self._solve(optimizer, tmp_dir, [], {"青眼白龍": 2})

        assert result["sellers"] == {}
        assert result["missing_cards"][0]["missing"] == 2
        assert result["summary"]["grand_total"] == 0

    def test_complete_plan_has_no_missing_cards(self, optimizer, tmp_dir):
        data = [_make_listing(0, "青眼白龍", "seller_A", 200, 3)]
        assert self._solve(optimizer, tmp_dir, data, {"青眼白龍": 3})["missing_cards"] == []


class TestMinPurchaseLimit:
    def test_min_purchase_limit_respected(self, optimizer, tmp_dir):
        """4.4 設定最低消費門檻時，每個選中的賣家都達到門檻"""
        # seller_A: 青眼白龍 50元（低於 min_purchase 100）
        # seller_B: 青眼白龍 150元（高於 min_purchase 100）
        # 在 min_purchase=100 的情況下，solver 只能選 seller_B
        data = [
            _make_listing(0, "青眼白龍", "seller_A", 50, 5),
            _make_listing(1, "青眼白龍", "seller_B", 150, 5),
        ]
        needed = {"青眼白龍": 1}
        log_path = str(tmp_dir / "test.log")
        json_path = str(tmp_dir / "result.json")

        result = optimizer._solve(data, needed, 60, 100, log_path, json_path)

        # 因為最低消費100，seller_A(50元) 不符合 → 選 seller_B
        assert "seller_B" in result["sellers"]
        assert "seller_A" not in result["sellers"]


class TestSolverOutcome:
    """求解器沒有給出完美答案時的處理"""

    def _solve(self, optimizer, tmp_dir, min_purchase=0):
        data = [_make_listing(0, "青眼白龍", "seller_A", 200, 5)]
        return optimizer._solve(
            data, {"青眼白龍": 3}, 60, min_purchase, str(tmp_dir / "a.log"), str(tmp_dir / "a.json")
        )

    def test_timeout_is_not_reported_as_cheapest(self, optimizer, tmp_dir, monkeypatch):
        """逾時但已有暫時答案時，PuLP 的 status 是 Optimal，只有 sol_status 不同"""
        class TimedOut(pulp.HiGHS):
            def actualSolve(self, lp):
                super().actualSolve(lp)
                lp.assignStatus(pulp.LpStatusOptimal, pulp.LpSolutionIntegerFeasible)
                return pulp.LpStatusOptimal

        monkeypatch.setattr(pulp, "HiGHS", TimedOut)
        with pytest.raises(RuntimeError, match="計算逾時"):
            self._solve(optimizer, tmp_dir)

    def test_quantity_slightly_below_integer(self, optimizer, tmp_dir, monkeypatch):
        """求解器把 3 張算成 2.9999999 時，不能變成買 2 張"""
        class Imprecise(pulp.HiGHS):
            def actualSolve(self, lp):
                status = super().actualSolve(lp)
                for var in lp.variables():
                    var.varValue -= 1e-7
                return status

        monkeypatch.setattr(pulp, "HiGHS", Imprecise)
        result = self._solve(optimizer, tmp_dir)
        assert result["sellers"]["seller_A"]["items"][0]["buy_qty"] == 3
        assert result["summary"]["grand_total"] == 660


class TestDuplicateCartItems:
    def test_duplicate_items_are_summed(self, optimizer, tmp_dir):
        """#34 同一張卡在購物車有多筆時，需求數量要相加"""
        cart_path = tmp_dir / "cart.json"
        cart_path.write_text(json.dumps({"shopping_cart": [
            {"card_name_zh": "青眼白龍", "required_amount": 2},
            {"card_name_zh": "黑魔術師", "required_amount": 1},
            {"card_name_zh": "青眼白龍", "required_amount": 1},
        ]}), encoding="utf-8")

        needed, _, _ = optimizer._load_shopping_cart(str(cart_path))

        assert needed == {"青眼白龍": 3, "黑魔術師": 1}
