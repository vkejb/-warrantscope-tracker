"""Replay opening ranges that tolerate individual invalid trade timestamps."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time
import json
from math import ceil
from pathlib import Path

from .clock_opening_study import ClockOpeningReplay, study
from .strategy_replay import SPEC, TAIPEI, _tick_size


@dataclass
class OpeningBar:
    total: int = 0
    good: int = 0
    raw_low: float = float("inf")
    raw_high: float = 0.0
    low: float = float("inf")
    high: float = 0.0
    close: float = 0.0
    last_at: datetime | None = None

    def add(self, price, stamp, fresh):
        self.total += 1
        self.raw_low = min(self.raw_low, price)
        self.raw_high = max(self.raw_high, price)
        if fresh:
            self.good += 1
            self.low = min(self.low, price)
            self.high = max(self.high, price)
            self.close = price
            self.last_at = stamp

    @property
    def usable(self):
        return self.good >= 2 and 5 * self.good >= 4 * self.total


class FilteredOpeningReplay(ClockOpeningReplay):
    def __init__(self, names, *, recovery=False):
        super().__init__(names, recovery=recovery)
        self.filtered = defaultdict(dict)
        self.continuations = {}
        self.failed_highs = {}
        self.completed = set()

    def event(self, at, kind, quote):
        if (kind == "ticks" and time(9) < at.time() < time(9, 12)
                and "09:00" <= quote["quote_time"] < "13:31" and int(quote["serial_no"]) > 0):
            price = float(quote["deal_price"])
            if price > 0 and float(quote["deal_volume"]) > 0:
                stamp = datetime.combine(at.date(), time.fromisoformat(quote["quote_time"]), TAIPEI)
                stamp = self.pattern_stamp(at, stamp, quote)
                index = ceil(at.timestamp() / 30)
                bar = self.filtered[quote["stock_id"]].setdefault(index, OpeningBar())
                bar.add(price, stamp, 0 <= (at - stamp).total_seconds() <= 5)
        super().event(at, kind, quote)

    def vwap_signals(self, at):
        if not time(9, 5) <= at.time() < time(9, 12):
            return
        now = int(at.timestamp() / 30)
        for symbol, series in self.vwaps.items():
            bars = self.filtered[symbol]
            window = bars.get(now)
            book = self.engine._states[symbol].latest_book
            if (not series.valid or window is None or not window.usable
                    or not 0 <= (at - window.last_at).total_seconds() <= 5
                    or not book or not 0 <= (at - book["time"]).total_seconds()
                    <= SPEC["maximum_book_staleness_seconds"]):
                if self.active_ranges.pop(symbol, None) is not None:
                    self.range_resets[symbol] += 1
                self.continuations.pop(symbol, None)
                self.failed_highs.pop(symbol, None)
                continue
            if symbol not in self.active_ranges:
                prior = [bars.get(k) for k in range(now - 3, now + 1)]
                if any(b is None or not b.usable for b in prior):
                    continue
                low, high = min(b.low for b in prior), max(b.high for b in prior)
                if low != min(b.raw_low for b in prior) or high != max(b.raw_high for b in prior):
                    continue
                self.active_ranges[symbol] = low, high
                self.first_ready.setdefault(symbol, at.isoformat())
                continue
            low, high = self.active_ranges[symbol]
            self.check_continuation(symbol, at, window, low, high)
            self.check_failed_high(symbol, at, window, low, high)

    def check_continuation(self, symbol, at, bar, low, high):
        prior = self.continuations.get(symbol)
        if prior is None:
            if bar.close > high:
                self.continuations[symbol] = "LONG", high
            elif bar.close < low:
                self.continuations[symbol] = "SHORT", low
            return
        side, level = prior
        if (bar.close < level if side == "LONG" else bar.close > level):
            del self.continuations[symbol]
            return
        if side == "LONG":
            confirmed = bar.low <= level + _tick_size(level) and bar.close > level
        else:
            confirmed = bar.high >= level - _tick_size(level - 1e-6) and bar.close < level
        if confirmed:
            self.try_entry(symbol, side, at, bar.close, "filtered_retest", level)

    def check_failed_high(self, symbol, at, bar, low, high):
        phase = self.failed_highs.get(symbol)
        if bar.close > high:
            self.failed_highs[symbol] = "above"
        elif phase == "above" and low <= bar.close < high:
            self.failed_highs[symbol] = "inside"
        elif phase == "inside" and bar.high >= high - _tick_size(high - 1e-6) and bar.close < high:
            self.try_entry(symbol, "SHORT", at, bar.close, "failed_breakout", high)

    def try_entry(self, symbol, side, at, price, mode, level):
        key = symbol, mode
        if key in self.completed:
            return
        self.completed.add(key)
        state = self.engine._states[symbol]
        bid, ask = state.latest_book["best_bid"], state.latest_book["best_ask"]
        spread = (ask - bid) / ((ask + bid) / 2) * 10000
        if price <= 190 and self.accepts_vwap_spread(bid, ask, spread):
            self.queue_entry(symbol, side, state.stock_name, at)
            self.rows[-1].update(mode=mode, opening_level=level)


def replay(run, symbols=None):
    return study(run, symbols, replay_type=FilteredOpeningReplay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--symbols", nargs="+")
    args = parser.parse_args()
    print(json.dumps(replay(args.run, set(args.symbols) if args.symbols else None), ensure_ascii=False))
