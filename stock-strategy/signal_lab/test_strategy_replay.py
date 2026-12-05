import unittest
from unittest.mock import patch
from datetime import datetime, timedelta

from strategy_replay import Replay, TAIPEI


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.at = datetime(2026,12,1,9,30,tzinfo=TAIPEI)
        self.r = Replay({"X":"測試","0050":"基準"},1)

    def signal(self, side, limit):
        self.r.signal(dict(stock_id="X",stock_name="測試",side=side,score=.8,
                           spread_bps=10,volume_delta=.7), self.at,limit)

    def book(self, sec, bid, ask, qty=1):
        self.r.event(self.at+timedelta(seconds=sec),"books",dict(
            stock_id="X",buy_prices=[bid],buy_volumes=[qty],
            sell_prices=[ask],sell_volumes=[qty]))

    def test_only_challenger_excludes_bullish_and_missing_context_shorts(self):
        c = dict(stock_id="X", stock_name="測試", side="SHORT", entry_price=99.9,
                 score=.8, spread_bps=10, volume_delta=-.7, gate_reason="BASE_SIGNAL_CONFIRMED")
        with patch.object(self.r.engine, "choose_entry"):
            for i, regime in enumerate(["BULLISH", "NEUTRAL", "BEARISH", None]):
                self.r.engine.last_entry_diagnostics = {"candidates": [c], "market_context": {"market_regime": regime}}
                self.r.decision(self.at+timedelta(seconds=30*i))
        self.assertEqual(len(self.r.rows), 4)
        self.assertEqual(self.r.challenger_entries, {("X",row["signal_at"]) for row in self.r.rows[1:3]})

    def test_long_requires_a_new_base_episode_to_retry_and_reserves_once(self):
        c = dict(stock_id="X", side="LONG", gate_reason="MARKET_GATE_PASSED",
                 relative_strength_5m=0.02)
        decisions = [[c], [c], [], [c], [], [c]]
        with patch.object(self.r.engine, "choose_entry"), patch("strategy_replay.evaluate_volume_gate",
                side_effect=[{"passed": False}, {"passed": True}]) as gate:
            for i, candidates in enumerate(decisions):
                self.r.engine.last_entry_diagnostics = {"candidates": candidates}
                self.r.decision(self.at + timedelta(seconds=i * 30))
        self.assertEqual(gate.call_count, 2)
        self.assertEqual(self.r.counts["first_volume_rejected"], 1)
        self.assertEqual(self.r.counts["retry_long_candidates"], 1)
        due, candidate = self.r.ready_checks[0]
        self.assertTrue(candidate["retry"])
        self.assertEqual(due, self.at + timedelta(seconds=270))

    def test_independent_lots_next_book_and_no_five_minute_exit(self):
        self.signal("LONG", 251)
        self.signal("LONG", 251)
        self.book(0,249,250)
        self.book(1,249,250,0)
        self.book(2,249,250)
        self.book(303,249,250)
        for r,p in self.r.active["X"]:
            self.assertEqual(p.quantity,1000)
            self.assertEqual(r["entry"],250)
            self.assertIsNone(r["triggered"])
        self.book(304,246,247)
        self.assertTrue(all(r["reason"]=="STOP_LOSS" and r["net"] is None for r in self.r.rows))
        self.book(305,246,247)
        self.assertTrue(all(r["net"] < -3500 for r in self.r.rows))

    def test_short_stop_covers_at_ask(self):
        self.signal("SHORT",99)
        self.book(1,100,100.5)
        self.book(2,103.5,104)
        self.book(3,103,103.5)
        row, = self.r.rows
        self.assertEqual((row["entry"],row["reason"],row["exit"]),(100,"STOP_LOSS",103.5))

    def test_no_entry_quote_at_limit(self):
        self.signal("LONG",100)
        self.book(2,100,101)
        self.book(6,99,100)
        self.assertEqual(self.r.rows[0]["status"],"缺進場五檔")
        self.assertIsNone(self.r.rows[0]["net"])

    def test_force_flat_without_quote_retains_missing_result(self):
        self.signal("LONG",100)
        self.book(1,99.9,100)
        self.r.decision(self.at.replace(hour=13,minute=23))
        row, = self.r.rows
        self.assertEqual(row["reason"], "HARD_EXIT_MARKET_FALLBACK")
        self.book(14390,99.9,100)
        self.assertIsNone(row["exit"])

    def test_hard_exit_and_missing_new_quote(self):
        self.signal("LONG",100)
        self.book(1,99.9,100)
        self.book(13800,99.9,100)
        row, = self.r.rows
        self.assertEqual(row["reason"],"HARD_EXIT")
        self.assertIsNone(row["exit"])
        self.book(13801,99.9,100)
        self.assertLess(row["net"],0)


if __name__=="__main__":
    unittest.main()
