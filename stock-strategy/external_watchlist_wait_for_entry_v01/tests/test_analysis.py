from datetime import datetime, timedelta
import unittest
from zoneinfo import ZoneInfo

from external_watchlist_decision_v02.backtest import CostModel
from external_watchlist_wait_for_entry_v01.analysis import EventSeries, WaitForEntryConfig, _simulate_trade


TAIPEI = ZoneInfo("Asia/Taipei")


def book(at, bid, ask):
    return {"received_at": at.isoformat(), "buy_prices": [str(bid)], "sell_prices": [str(ask)]}


class WaitForEntryTests(unittest.TestCase):
    def test_entry_respects_two_second_latency(self):
        trigger = datetime(2026, 11, 18, 9, 20, tzinfo=TAIPEI)
        series = EventSeries([
            book(trigger + timedelta(seconds=1), 100, 100.5),
            book(trigger + timedelta(seconds=2), 100.5, 101),
            book(trigger + timedelta(seconds=3), 101, 101.5),
            book(trigger.replace(hour=10, minute=29), 102, 102.5),
        ], books=True)
        result = _simulate_trade(side="LONG", trigger_time=trigger, stop_price=99.5, books=series,
                                 costs=CostModel(), config=WaitForEntryConfig())
        self.assertEqual(result["entry_time"], (trigger + timedelta(seconds=2)).isoformat())

    def test_structural_stop_precedes_later_target(self):
        trigger = datetime(2026, 11, 18, 9, 20, tzinfo=TAIPEI)
        series = EventSeries([
            book(trigger + timedelta(seconds=2), 100, 100.5),
            book(trigger + timedelta(minutes=1), 98.5, 99),
            book(trigger + timedelta(minutes=2), 105, 105.5),
            book(trigger.replace(hour=10, minute=29), 105, 105.5),
        ], books=True)
        result = _simulate_trade(side="LONG", trigger_time=trigger, stop_price=99, books=series,
                                 costs=CostModel(), config=WaitForEntryConfig())
        self.assertEqual(result["exit_reason"], "STRUCTURAL_STOP")
        self.assertLess(result["mfe_net_return"], 0.01)

    def test_short_uses_bid_entry_and_ask_exit(self):
        trigger = datetime(2026, 11, 18, 9, 20, tzinfo=TAIPEI)
        series = EventSeries([
            book(trigger + timedelta(seconds=2), 100, 100.5),
            book(trigger + timedelta(minutes=1), 98, 98.5),
            book(trigger.replace(hour=10, minute=29), 98, 98.5),
        ], books=True)
        result = _simulate_trade(side="SHORT", trigger_time=trigger, stop_price=101, books=series,
                                 costs=CostModel(), config=WaitForEntryConfig())
        self.assertAlmostEqual(result["entry_price"], 99.95)


if __name__ == "__main__":
    unittest.main()
