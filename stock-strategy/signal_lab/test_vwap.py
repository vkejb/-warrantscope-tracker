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
        row, = [row for row in self.sim.rows if "study" not in row]
        self.assertEqual(row["side"],"LONG")
        self.assertIsNone(row["entry"])
        self.sim.event(due+timedelta(seconds=1),"books",book)
        self.assertEqual(row["entry"],40.2)

    def test_reclaim_requires_two_checks_without_recross_for_both_sides(self):
        for sign, side in ((1,"LONG"),(-1,"SHORT")):
            self.setUp()
            for i,(sec,delta) in enumerate([(0,0),(10,.2),(20,-.1),(29,.1)]):
                self.tick(sec,40+sign*delta,i+1,1000 if i==0 else 1)
            series=self.sim.vwaps["6140"]
            def check(sec):
                return series.reclaim(self.start+timedelta(seconds=sec))
            self.assertIsNone(check(30))
            self.tick(40,40-sign*.1,5)
            self.tick(59,40+sign*.15,6)
            self.assertIsNone(check(60))
            self.tick(89,40+sign*.2,7)
            self.assertEqual(check(90),side)
            self.assertIsNone(check(90))

    def test_recross_does_not_extend_original_deadline(self):
        for i,(sec,price) in enumerate([(0,40),(5,40.1),(10,39.9),(165,40.1),(170,39.9),(179,40.1)]):
            self.tick(sec,price,i+1,1000 if i==0 else 1)
        series=self.sim.vwaps["6140"]
        self.assertIsNone(series.reclaim(self.start+timedelta(seconds=180)))
        self.tick(209,40.2,7)
        self.assertIsNone(series.reclaim(self.start+timedelta(seconds=210)))

    def test_reclaim_can_confirm_exactly_at_deadline(self):
        self.tick(0, 40, 1, 1000)
        self.tick(20, 40.2, 2)
        self.tick(30, 39.9, 3)
        self.tick(179, 40.1, 4)
        series = self.sim.vwaps["6140"]
        self.assertIsNone(series.reclaim(self.start + timedelta(seconds=180)))
        self.tick(209, 40.15, 5)
        self.assertEqual(series.reclaim(self.start + timedelta(seconds=210)), "LONG")

    def test_bounce_after_breaking_origin_does_not_qualify(self):
        for serial, price in enumerate((40, 40.30, 39.95, 40.15), start=1):
            self.tick(30 * serial - 1, price, serial)
        series = self.sim.vwaps["6140"]
        self.assertIsNone(series.pullback(self.start + timedelta(seconds=120)))

    def test_pullback_can_trigger_far_from_vwap_in_either_direction(self):
        for sign, side in ((1,"LONG"),(-1,"SHORT")):
            self.setUp()
            self.tick(0,40,1,10000)
            for i,(sec,delta) in enumerate([(29,1),(59,1.4),(89,1.2),(119,1.3)]):
                self.tick(sec,40+sign*delta,i+2)
            series=self.sim.vwaps["6140"]
            self.assertGreater(abs(series.price-series.average),1)
            self.assertEqual(series.pullback(self.start+timedelta(seconds=120)),side)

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
