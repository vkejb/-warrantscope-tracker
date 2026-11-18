from datetime import datetime, timedelta, timezone
import unittest

from external_watchlist_decision_v02.decision_engine import DecisionConfig, evaluate_checkpoint


class DecisionEngineTest(unittest.TestCase):
    def setUp(self):
        self.checkpoint = datetime(2026, 11, 18, 1, 15, tzinfo=timezone.utc)

    def ticks(self, stock_id, start, step, count=10):
        base = self.checkpoint - timedelta(minutes=9, seconds=5)
        return [
            {
                "stock_id": stock_id,
                "received_at": (base + timedelta(minutes=i)).isoformat(),
                "quote_time": f"09:{5+i:02d}:00.000",
                "deal_price": str(start + step * i),
                "deal_volume": "10",
            }
            for i in range(count)
        ]

    def books(self, stock_id, bid=109.8, ask=110.0):
        return [{
            "stock_id": stock_id,
            "received_at": (self.checkpoint - timedelta(seconds=2)).isoformat(),
            "buy_prices": [str(bid)],
            "sell_prices": [str(ask)],
        }]

    def test_missing_data_fails_closed(self):
        result = evaluate_checkpoint(
            stock_id="1234", checkpoint=self.checkpoint, stock_ticks=[], stock_books=[],
            benchmark_ticks=[], short_eligibility="UNKNOWN",
        )
        self.assertEqual(result["decision"], "MISSING_DATA")
        self.assertFalse(result["executable"])

    def test_received_after_checkpoint_is_not_used(self):
        stock = self.ticks("1234", 100, 0.2)
        stock.append({
            "stock_id": "1234", "received_at": (self.checkpoint + timedelta(seconds=1)).isoformat(),
            "quote_time": "09:14:59.000", "deal_price": "50", "deal_volume": "10",
        })
        result = evaluate_checkpoint(
            stock_id="1234", checkpoint=self.checkpoint, stock_ticks=stock,
            stock_books=self.books("1234", 101.7, 101.8),
            benchmark_ticks=self.ticks("0050", 100, 0.0), short_eligibility="ELIGIBLE",
            config=DecisionConfig(max_noise_ratio=1.0),
        )
        self.assertGreater(result["features"]["last_price"], 100)

    def test_unknown_short_eligibility_blocks_execution(self):
        result = evaluate_checkpoint(
            stock_id="1234", checkpoint=self.checkpoint,
            stock_ticks=self.ticks("1234", 110, -0.2),
            stock_books=self.books("1234", 108.1, 108.2),
            benchmark_ticks=self.ticks("0050", 100, 0.0), short_eligibility="UNKNOWN",
            config=DecisionConfig(max_noise_ratio=1.0),
        )
        self.assertEqual(result["candidate_direction"], "SHORT")
        self.assertEqual(result["decision"], "WAIT")
        self.assertFalse(result["executable"])

    def test_wide_spread_is_no_trade(self):
        result = evaluate_checkpoint(
            stock_id="1234", checkpoint=self.checkpoint,
            stock_ticks=self.ticks("1234", 100, 0.2),
            stock_books=self.books("1234", 101.0, 102.0),
            benchmark_ticks=self.ticks("0050", 100, 0.0), short_eligibility="ELIGIBLE",
            config=DecisionConfig(max_noise_ratio=1.0),
        )
        self.assertEqual(result["decision"], "NO_TRADE")


if __name__ == "__main__":
    unittest.main()
