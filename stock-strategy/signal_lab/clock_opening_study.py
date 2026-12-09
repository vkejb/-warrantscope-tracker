"""Read-only replay of clock correction and early opening-range retests."""
import argparse
from collections import defaultdict
from datetime import datetime, time, timedelta
from hashlib import sha256
import json
from math import ceil
from pathlib import Path

from .price_first_validation import VolumeReplay
from .strategy_replay import SessionReader, SPEC, TAIPEI, _tick_size, canonical_bytes


class ClockOpeningReplay(VolumeReplay):
    def __init__(self, names):
        super().__init__(names)
        self.offsets = defaultdict(dict)
        self.clock_adjustments = defaultdict(int)
        self.opening_bars = defaultdict(dict)
        self.breakouts = {}

    def pattern_stamp(self, at, stamp, quote):
        symbol = quote["stock_id"]
        bucket = int(at.timestamp() // 30)
        count, earliest = self.offsets[symbol].get(bucket - 1, (0, 0))
        if count >= 3 and (at - stamp).total_seconds() < 0:
            return stamp + timedelta(seconds=earliest)
        return stamp

    def event(self, at, kind, quote):
        super().event(at, kind, quote)
        if kind != "ticks" or int(quote["serial_no"]) <= 0 or not "09:00" <= quote["quote_time"] < "13:31":
            return
        symbol = quote["stock_id"]
        price = float(quote["deal_price"])
        if price <= 0 or float(quote["deal_volume"]) <= 0:
            return
        stamp = datetime.combine(at.date(), time.fromisoformat(quote["quote_time"]), TAIPEI)
        raw_lag = (at - stamp).total_seconds()
        corrected_lag = (at - self.pattern_stamp(at, stamp, quote)).total_seconds()
        fresh = 0 <= corrected_lag <= 5 and raw_lag <= 5
        if fresh and raw_lag < 0:
            self.clock_adjustments[symbol] += 1
        if time(9) <= at.time() <= time(9, 5):
            window = ceil(at.timestamp() / 30)
            bar = self.opening_bars[symbol].setdefault(window, [price, price, True])
            bar[0] = min(bar[0], price)
            bar[1] = max(bar[1], price)
            bar[2] &= fresh
        if -0.150 <= raw_lag < 0:
            bucket = int(at.timestamp() // 30)
            recent = self.offsets[symbol]
            count, earliest = recent.get(bucket, (0, 0))
            recent[bucket] = count + 1, min(earliest, raw_lag)
            for stale in tuple(recent):
                if stale < bucket - 1:
                    del recent[stale]

    def vwap_signals(self, at):
        before = len(self.rows)
        super().vwap_signals(at)
        for row in self.rows[before:]:
            row["mode"] = "clock"
        if not time(9, 5, 30) <= at.time() < time(9, 12):
            return
        opening_end = int(at.replace(hour=9, minute=5, second=0, microsecond=0).timestamp() / 30)
        now = int(at.timestamp() / 30)
        for symbol, series in self.vwaps.items():
            if not series.valid or not series.windows or symbol.startswith("00"):
                continue
            window = series.windows[-1]
            if window.end != now or not window.clean or not 0 <= (at - series.stamp).total_seconds() <= 5:
                continue
            bars = self.opening_bars[symbol]
            initial = [bars.get(k) for k in range(opening_end - 9, opening_end + 1)]
            if any(b is None or not b[2] for b in initial):
                continue
            low, high = min(b[0] for b in initial), max(b[1] for b in initial)
            prior = self.breakouts.get(symbol)
            if prior is None:
                if window.close > high or window.close < low:
                    self.breakouts[symbol] = ("LONG", high) if window.close > high else ("SHORT", low)
                continue
            side, level = prior
            if side == "DONE":
                continue
            long = side == "LONG"
            if (window.close < level if long else window.close > level):
                del self.breakouts[symbol]
                continue
            touched = window.low <= level + _tick_size(level) if long else window.high >= level - _tick_size(level - 1e-6)
            if not touched or window.close == level:
                continue
            self.breakouts[symbol] = ("DONE", level)
            book = self.engine._states[symbol].latest_book
            if (series.price > 190 or not book
                    or not 0 <= (at - book["time"]).total_seconds() <= SPEC["maximum_book_staleness_seconds"]):
                continue
            bid, ask = book["best_bid"], book["best_ask"]
            spread = (ask - bid) / ((ask + bid) / 2) * 10000
            if self.accepts_vwap_spread(bid, ask, spread):
                self.queue_entry(symbol, side, self.engine._states[symbol].stock_name, at)
                self.rows[-1].update(mode="opening", opening_level=level)


def study(run, symbols=None):
    watch = json.loads((run / "watchlist.json").read_bytes())
    manifest = json.loads((run / "run_manifest.json").read_bytes())
    source = json.loads((run.parent.parent / "session_analyses" / run.name / "session_manifest.json").read_bytes())
    digest = source.pop("analysis_hash")
    if (sha256(canonical_bytes(source)).hexdigest() != digest or source["source_run_id"] != run.name
            or source["source_manifest_hash"] != manifest["manifest_hash"]
            or source["coverage_status"] != "FULL_SESSION" or not source["stream_coverage_pass"]
            or manifest["status"] != "COMPLETE" or manifest["event_counts"]["callback_errors"]):
        raise ValueError("Unverified or incomplete session")
    symbols = symbols or {s["stock_id"] for s in watch["stocks"]}
    reader = SessionReader(run, "lots")
    reader.sources = [(s, k) for s, k in reader.sources if s.symbols & symbols]
    for stream, _ in reader.sources:
        stream.symbols &= symbols
    names = {s: reader.names[s] for s in symbols & reader.names.keys() | {"0050"}}
    reader.engine = replay = ClockOpeningReplay(names)
    reader.refresh()
    if not reader.closed or reader.gaps or reader.manifest_hash != manifest["manifest_hash"]:
        raise ValueError("Incomplete stock replay")
    replay.finalize()
    return dict(run=run.name, analysis_hash=digest, rows=replay.rows,
                missing=sorted(s for s in symbols if replay.received[s] != {"ticks", "books"}),
                gaps={s: v.gap_at for s, v in replay.vwaps.items() if v.gap_at},
                adjusted_ticks=replay.clock_adjustments)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--symbols", nargs="+")
    args = parser.parse_args()
    print(json.dumps(study(args.run, set(args.symbols) if args.symbols else None), ensure_ascii=False))
