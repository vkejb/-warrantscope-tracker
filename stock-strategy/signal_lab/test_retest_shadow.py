from datetime import datetime, timedelta
import unittest

from signal_lab.retest_shadow import PairedReplay, TAIPEI, qualifies


class RetestTests(unittest.TestCase):
    def test_flow_and_nearest_known_resistance(self):
        now = 3600
        trade = dict(volume=5, flag="1", price=100, bid=100, ask=100.5)
        history = [(m * 60, dict(trade, price=p)) for m, p in ((51, 100), (52, 102), (53, 100))]
        recent = [(now - i, trade) for i in range(12, 0, -1)]
        self.assertTrue(qualifies(history + recent, now, "LONG", 100))
        closer = [(m * 60, dict(trade, price=p)) for m, p in ((54, 100), (55, 100.5), (56, 100))]
        self.assertFalse(qualifies(history + closer + recent, now, "LONG", 100))
        self.assertFalse(qualifies(history + recent, now, "SHORT", 100))

    def test_fill_requires_later_opposing_quote_before_expiry(self):
        start = datetime(2026, 12, 3, 9, 30, tzinfo=TAIPEI)
        book = dict(buy_prices=[49.9], sell_prices=[50], buy_volumes=[1], sell_volumes=[1])
        for seconds, filled in [(0, False), (30, True), (30.1, False)]:
            with self.subTest(seconds=seconds):
                study = PairedReplay({"6140": "test", "0050": "benchmark"})
                row = dict(side="LONG", name="test", limit=50, entry=None)
                study.pending["6140"].append((start, 30, row))
                study.fills("6140", start + timedelta(seconds=seconds), book)
                self.assertEqual(row["entry"] is not None, filled)
