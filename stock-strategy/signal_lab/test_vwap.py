from datetime import datetime, timedelta
import unittest

from strategy_replay import Replay, TAIPEI


class VWAPTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 3, 9, 4, tzinfo=TAIPEI)
        self.sim = Replay({"6140": "測試", "0050": "基準"}, 1)

    def tick(self, seconds, price, serial, volume=1, delay=0):
        stamp = self.start + timedelta(seconds=seconds)
        self.sim.event(stamp+timedelta(seconds=delay), "ticks", dict(
            stock_id="6140", quote_time=stamp.time().isoformat(), serial_no=serial, in_out_flag="1",
            deal_price=price, deal_volume=volume, buy_price=price-.05, sell_price=price+.05))

    def pattern(self, sign):
        self.tick(0, 40, 1, 1000)
        self.tick(29, 40+sign*.2, 2)
        self.tick(59, 40+sign*.05, 3)
        self.tick(89, 40+sign*.15, 4)
        return self.sim.vwaps["6140"]

    def test_support_signal_uses_current_weighted_average_and_waits_for_book(self):
        series = self.pattern(1)
        due = self.start + timedelta(seconds=90)
        self.assertAlmostEqual(series.average, (40000+40.2+40.05+40.15)/1003)
        book = dict(stock_id="6140",buy_prices=[40.15],sell_prices=[40.2],
                    buy_volumes=[2],sell_volumes=[2])
        self.sim.event(due,"books",book)
        self.sim.decision(due)
        row, = self.sim.rows
        self.assertEqual(row["side"],"LONG")
        self.assertIsNone(row["entry"])
        self.sim.event(due+timedelta(seconds=1),"books",book)
        self.assertEqual(row["entry"],40.2)

    def test_malformed_trade_disables_only_that_symbol(self):
        self.tick(0, 40, 1)
        series = self.sim.vwaps["6140"]
        series.observe(self.start, self.start, dict(quote_time="09:04:00", serial_no=2,
                       deal_price="(unavailable)", deal_volume="10"))
        self.assertFalse(series.valid)
        self.assertEqual(series.gap_at, self.start.isoformat())

    def test_resistance_and_missing_serial(self):
        series = self.pattern(-1)
        self.assertEqual(series.setup(self.start+timedelta(seconds=90)), "SHORT")
        self.tick(91, 39.8, 6)
        self.assertFalse(series.valid)
        self.assertIsNone(series.setup(self.start+timedelta(seconds=120)))

    def test_trade_crossing_line_or_stale_quote_disqualifies(self):
        self.tick(0,40,1,1000)
        self.tick(29,40.2,2)
        self.tick(45,39.95,3)
        self.tick(59,40.05,4)
        self.tick(89,40.15,5)
        series=self.sim.vwaps["6140"]
        self.assertIsNone(series.setup(self.start+timedelta(seconds=90)))
        self.tick(92,40.1,6,delay=9)
        self.assertFalse(series.windows[-1].clean)
