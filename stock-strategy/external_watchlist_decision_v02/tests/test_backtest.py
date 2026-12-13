from cost_model_v01.confirmed_v1.profile import MAIN

from datetime import datetime, timedelta, timezone
import unittest

from external_watchlist_decision_v02.backtest import CostModel, simulate_0915_to_1030


class BacktestTest(unittest.TestCase):
    def test_long_charges_spread_slippage_fees_and_tax(self):
        checkpoint = datetime(2026, 11, 18, 1, 15, tzinfo=timezone.utc)
        books = [
            {"received_at": (checkpoint + timedelta(seconds=3)).isoformat(), "buy_prices": ["99.9"], "sell_prices": ["100"]},
            {"received_at": datetime(2026, 11, 18, 2, 30, tzinfo=timezone.utc).isoformat(), "buy_prices": ["101"], "sell_prices": ["101.1"]},
        ]
        result = simulate_0915_to_1030(side="LONG", checkpoint=checkpoint, books=books, costs=CostModel())
        self.assertEqual(result["status"], "SIMULATED")
        self.assertLess(result["net_return"], result["gross_return"])
        self.assertAlmostEqual(result["commission_rate_total"], float(MAIN.buy_rate + MAIN.sell_rate))

    def test_missing_exit_book_does_not_invent_fill(self):
        checkpoint = datetime(2026, 11, 18, 1, 15, tzinfo=timezone.utc)
        result = simulate_0915_to_1030(
            side="SHORT", checkpoint=checkpoint,
            books=[{"received_at": (checkpoint + timedelta(seconds=3)).isoformat(), "buy_prices": ["99.9"], "sell_prices": ["100"]}],
        )
        self.assertEqual(result["status"], "MISSING_DATA")


if __name__ == "__main__":
    unittest.main()
