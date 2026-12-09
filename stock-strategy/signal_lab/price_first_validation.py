"""Compare both lists on one archived session using the same slope/volume strategy."""
import argparse
from collections import defaultdict
from datetime import datetime, time
from hashlib import sha256
import json
from math import ceil
from pathlib import Path

from .retest_shadow import PairedReplay
from .strategy_replay import Replay, SessionReader, TAIPEI, _tick_size, canonical_bytes


class VolumeReplay(PairedReplay):
    def __init__(self, names, *, mean_clock_tolerance_ms=0):
        super().__init__(names)
        if mean_clock_tolerance_ms not in (0, 10):
            raise ValueError("Supported VWAP clock tolerances are 0 and 10 milliseconds")
        self.mean_clock_tolerance_seconds = mean_clock_tolerance_ms / 1000
        self.bars = defaultdict(dict)
        self.received = defaultdict(set)

    def event(self, at, kind, quote):
        symbol = quote["stock_id"]
        if kind == "books":
            super().event(at, kind, quote)
            if quote.get("buy_prices") and quote.get("sell_prices"):
                self.received[symbol].add(kind)
            return
        Replay.event(self, at, kind, quote)
        if int(quote["serial_no"]) <= 0 or not "09:00" <= quote["quote_time"] < "13:31":
            return
        volume, price = float(quote["deal_volume"]), float(quote["deal_price"])
        if volume <= 0 or price <= 0:
            return
        self.received[symbol].add(kind)
        stamp = datetime.combine(at.date(), time.fromisoformat(quote["quote_time"]), TAIPEI)
        # Receipt-time bars keep separate freshness flags for rebound volume and the five-minute means.
        bar = self.bars[symbol].setdefault(ceil(at.timestamp() / 30), [0.0, 0.0, True, True])
        bar[0] += volume
        bar[1] += price * volume
        lag = (at - self.pattern_stamp(at, stamp, quote)).total_seconds()
        bar[2] &= 0 <= lag <= 5
        bar[3] &= -self.mean_clock_tolerance_seconds <= lag <= 5

    @staticmethod
    def mean_price(bars, start, stop):
        window = [bars[i] for i in range(start, stop) if i in bars]
        if window and all(bar[3] for bar in window):
            return sum(bar[1] for bar in window) / sum(bar[0] for bar in window)
        return None

    def signal(self, candidate, at, limit):
        if candidate.get("study") != "pullback" or candidate["signal_price"] > 190 or at.time() < time(9, 12):
            return
        symbol, side = candidate["stock_id"], candidate["side"]
        k = int(at.timestamp() / 30)
        bars = self.bars[symbol]
        if not all(i in bars and bars[i][2] for i in (k - 1, k)) or bars[k][0] <= bars[k - 1][0]:
            return
        older = self.mean_price(bars, k - 23, k - 13)
        newer = self.mean_price(bars, k - 13, k - 3)
        long = side == "LONG"
        if older is None or newer is None or (newer - older) * (1 if long else -1) <= 1e-8:
            return
        self.queue_entry(symbol, side, candidate["stock_name"], at)

    def queue_entry(self, symbol, side, name, at):
        long = side == "LONG"
        book = self.engine._states[symbol].latest_book
        ref = book["best_ask" if long else "best_bid"]
        tick = _tick_size(ref - 0.000001 if long else ref)
        row = dict(symbol=symbol, name=name, side=side, signal_at=at.isoformat(),
                   limit=round(ref - tick if long else ref + tick, 2), entered=None, entry=None,
                   exited=None, exit=None, triggered=None, reason=None, net=None)
        self.rows.append(row)
        self.pending[symbol].append((at, 30, row))
        self.exit_quotes.setdefault(symbol, [])


def replay(run, selection, *, mean_clock_tolerance_ms=0):
    watch = json.loads((run / "watchlist.json").read_bytes())
    evidence = json.loads((run.parent.parent / "session_analyses" / run.name / "session_manifest.json").read_bytes())
    manifest = json.loads((run / "run_manifest.json").read_bytes())
    digest = evidence.pop("analysis_hash")
    if (sha256(canonical_bytes(evidence)).hexdigest() != digest or evidence["source_run_id"] != run.name
            or evidence["coverage_status"] != "FULL_SESSION" or not evidence["stream_coverage_pass"]
            or manifest["status"] != "COMPLETE" or manifest["event_counts"]["callback_errors"] != 0
            or not watch.get("stage_a_quotes_enabled", True)):
        raise ValueError("Incomplete or unverified session")
    old = {r["stock_id"] for r in watch["stocks"]}
    new = {r["stock_id"] for r in selection["stocks"]}
    if (selection["setup"] != "PRICE_FIRST_TOP30_RESEARCH" or len(new) != 30 or len(old) != 30
            or any(not 0 < s["prior_close"] <= 190 for s in selection["stocks"])
            or selection["signal_date"] != watch["signal_date"] or watch["signal_date"] >= run.name[:8]
            or selection["baseline_seal_hash"] != watch["stage_a_seal_hash"]):
        raise ValueError("Watchlist identity or date mismatch")
    symbols = old | new
    study, observed = replay_symbols(run, symbols, evidence["source_manifest_hash"],
                                     mean_clock_tolerance_ms=mean_clock_tolerance_ms)
    return dict(run=run.name, analysis_hash=digest, selection_hash=sha256(canonical_bytes(selection)).hexdigest(),
                retained=sorted(old & new), added=sorted(new - old), removed=sorted(old - new),
                missing_streams=sorted(symbols - observed),
                serial_gaps={s: study.vwaps[s].gap_at for s in observed if study.vwaps[s].gap_at},
                rows=study.rows)


def replay_symbols(run, symbols, manifest_hash, *, mean_clock_tolerance_ms=0):
    reader = SessionReader(run, "lots")
    reader.sources = [(s, k) for s, k in reader.sources if s.symbols & symbols]
    for stream, _ in reader.sources:
        stream.symbols &= symbols
    names = {s: reader.names[s] for s in symbols & reader.names.keys() | {"0050"}}
    reader.engine = study = VolumeReplay(names, mean_clock_tolerance_ms=mean_clock_tolerance_ms)
    reader.refresh()
    if not reader.closed or reader.gaps or manifest_hash != reader.manifest_hash:
        raise ValueError("Incomplete quote archive")
    study.finalize()
    observed = {s for s, kinds in study.received.items() if kinds == {"ticks", "books"}}
    return study, observed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("selection", type=Path)
    parser.add_argument("--mean-clock-tolerance-ms", type=int, choices=(0, 10), default=0)
    args = parser.parse_args()
    print(json.dumps(replay(args.run, json.loads(args.selection.read_bytes()),
                            mean_clock_tolerance_ms=args.mean_clock_tolerance_ms), ensure_ascii=False, indent=2))
