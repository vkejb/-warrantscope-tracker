from datetime import datetime, timedelta
import unittest
from zoneinfo import ZoneInfo

from external_watchlist_decision_v02.backtest import CostModel
from external_watchlist_decision_v02.rejection_analysis import _legal_stock_price, _net_path, _tick_size


TAIPEI = ZoneInfo("Asia/Taipei")


def book(at: datetime, bid: float, ask: float) -> dict:
    return {
        "received_at": at.isoformat(),
        "buy_prices": [str(bid)],
        "sell_prices": [str(ask)],
    }


class RejectionAnalysisTests(unittest.TestCase):
    def test_ordinary_stock_tick_boundaries(self):
        self.assertEqual([_tick_size(x) for x in (9.99, 10, 50, 100, 500, 1000)], [0.01, 0.05, 0.1, 0.5, 1.0, 5.0])
        self.assertTrue(_legal_stock_price("49.95"))
        self.assertTrue(_legal_stock_price("100.0"))
        self.assertFalse(_legal_stock_price("100.1"))

    def test_long_path_uses_ask_for_entry_and_bid_for_exit(self):
        checkpoint = datetime(2026, 11, 18, 9, 15, tzinfo=TAIPEI)
        rows = [
            book(checkpoint + timedelta(seconds=2), 99.5, 100.0),
            book(checkpoint + timedelta(minutes=1), 101.5, 102.0),
            book(checkpoint.replace(hour=10, minute=29), 100.5, 101.0),
        ]
        result = _net_path(direction="LONG", checkpoint=checkpoint, books=rows, costs=CostModel())
        self.assertTrue(result["market_executable"])
        self.assertAlmostEqual(result["entry_price_after_slippage"], 100.05)
        self.assertGreater(result["mfe_net_return"], result["final_net_return"])

    def test_first_barrier_follows_observed_sequence(self):
        checkpoint = datetime(2026, 11, 18, 9, 15, tzinfo=TAIPEI)
        rows = [
            book(checkpoint + timedelta(seconds=2), 99.5, 100.0),
            book(checkpoint + timedelta(minutes=1), 98.0, 98.5),
            book(checkpoint + timedelta(minutes=2), 102.0, 102.5),
            book(checkpoint.replace(hour=10, minute=29), 102.0, 102.5),
        ]
        result = _net_path(direction="LONG", checkpoint=checkpoint, books=rows, costs=CostModel())
        self.assertEqual(result["first_fixed_barrier"], "STOP_LOSS_FIRST")


if __name__ == "__main__":
    unittest.main()
