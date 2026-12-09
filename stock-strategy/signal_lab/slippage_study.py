"""Read-only comparison of one-tick entry slippage and a VWAP-level alternative."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from .price_first_validation import VolumeReplay
from .strategy_replay import SessionReader, SPEC, _tick_size, canonical_bytes

MODES = ("original", "slippage", "vwap_level", "combined", "one_tick_spread", "one_tick_spread_slippage")


class SlippageReplay(VolumeReplay):
    def __init__(self, names, *, audit_depth=False):
        super().__init__(names, mean_clock_tolerance_ms=10)
        self.audit_depth = audit_depth
        self.depth = {s: Counter() for s in names}
        self.decisions = []
        self.range = {}

    def event(self, at, kind, quote):
        super().event(at, kind, quote)
        if not self.audit_depth or not "09:00" <= at.strftime("%H:%M") < "13:25":
            return
        symbol = quote["stock_id"]
        if kind == "ticks":
            price = float(quote["deal_price"])
            if int(quote["serial_no"]) > 0 and price > 0 and float(quote["deal_volume"]) > 0:
                low, high = self.range.get(symbol, (price, price))
                self.range[symbol] = min(low, price), max(high, price)
            return
        counts = self.depth[symbol]
        bid, ask = float(quote["buy_prices"][0]), float(quote["sell_prices"][0])
        if not (isfinite(bid) and isfinite(ask) and 0 < bid <= ask
                and all(self.engine.exit_price_is_valid(symbol, p, at) for p in (bid, ask))):
            counts["invalid_or_one_sided"] += 1
            return
        counts["two_sided"] += 1
        if min(float(quote["buy_volumes"][0]), float(quote["sell_volumes"][0])) >= 1:
            counts["one_lot_each"] += 1
        if round(ask - bid, 2) <= _tick_size(bid):
            counts["within_one_tick"] += 1
        if (ask - bid) / ((ask + bid) / 2) * 10000 <= SPEC["maximum_spread_bps"]:
            counts["within_strategy_spread"] += 1

    def accepts_vwap_spread(self, bid, ask, spread):
        return super().accepts_vwap_spread(bid, ask, spread) or 0 < bid <= ask and round(ask - bid, 2) <= _tick_size(bid)

    @staticmethod
    def mean(bars, start, stop, freshness):
        window = [bars[i] for i in range(start, stop) if i in bars]
        if window and all(b[freshness] for b in window):
            return sum(b[1] for b in window) / sum(b[0] for b in window)
        return None

    def signal(self, candidate, at, limit):
        if candidate.get("study") != "pullback" or candidate["signal_price"] > 190:
            return
        symbol, side = candidate["stock_id"], candidate["side"]
        signal_price = candidate["signal_price"]
        long = side == "LONG"
        direction = 1 if long else -1
        k = int(at.timestamp() / 30)
        bars = self.bars[symbol]
        volume = all(i in bars and bars[i][2] for i in (k - 1, k)) and bars[k][0] > bars[k - 1][0]
        strict = [self.mean(bars, a, b, 2) for a, b in ((k - 23, k - 13), (k - 13, k - 3))]
        tolerant = [self.mean(bars, a, b, 3) for a, b in ((k - 23, k - 13), (k - 13, k - 3))]
        enough_history = at.strftime("%H:%M") >= "09:12"
        original = (enough_history and volume and None not in strict
                    and direction * (strict[1] - strict[0]) > 1e-8)
        vwap_level = (enough_history and volume and None not in tolerant
                      and all(direction * (signal_price - p) > 1e-8 for p in tolerant))
        book = self.engine._states[symbol].latest_book
        bid, ask = book["best_bid"], book["best_ask"]
        spread = (ask - bid) / ((ask + bid) / 2) * 10000
        ordinary_spread = super().accepts_vwap_spread(bid, ask, spread)
        if self.audit_depth:
            self.decisions.append(dict(symbol=symbol, at=at.isoformat(), side=side, price=signal_price,
                                       volume=volume, strict_means=strict, tolerant_means=tolerant,
                                       original=original and ordinary_spread, vwap_level=vwap_level and ordinary_spread,
                                       spread_bps=spread))
        ref = book["best_ask" if long else "best_bid"]
        passive = round(ref - direction * _tick_size(ref - 1e-6 if long else ref), 2)
        aggressive = round(ref + direction * _tick_size(ref if long else ref - 1e-6), 2)
        eligibility = (original and ordinary_spread, original and ordinary_spread,
                       vwap_level and ordinary_spread, vwap_level and ordinary_spread, original, original)
        for mode, eligible, cap in zip(MODES, eligibility, (passive, aggressive) * 3):
            if not eligible:
                continue
            row = dict(symbol=symbol, name=candidate["stock_name"], side=side, mode=mode,
                       signal_at=at.isoformat(), limit=cap, checkpoint_opposite_price=ref,
                       entered=None, entry=None, exited=None, exit=None, triggered=None, reason=None, net=None)
            self.rows.append(row)
            self.pending[symbol].append((at, 30, row))
            self.exit_quotes.setdefault(symbol, [])


def study(run, symbols=None):
    watch = json.loads((run / "watchlist.json").read_bytes())
    manifest = json.loads((run / "run_manifest.json").read_bytes())
    analysis = run.parent.parent / "session_analyses" / run.name / "session_manifest.json"
    source = json.loads(analysis.read_bytes())
    digest = source.pop("analysis_hash")
    if (sha256(canonical_bytes(source)).hexdigest() != digest or source["source_run_id"] != run.name
            or source["source_manifest_hash"] != manifest["manifest_hash"]
            or source["coverage_status"] != "FULL_SESSION" or not source["stream_coverage_pass"]
            or manifest["status"] != "COMPLETE" or manifest["event_counts"]["callback_errors"]):
        raise ValueError("Unverified or incomplete session")
    audit_depth = symbols is not None
    symbols = symbols or {s["stock_id"] for s in watch["stocks"]}
    reader = SessionReader(run, "lots")
    reader.sources = [(s, k) for s, k in reader.sources if s.symbols & symbols]
    for stream, _ in reader.sources:
        stream.symbols &= symbols
    names = {s: reader.names[s] for s in symbols & reader.names.keys() | {"0050"}}
    reader.engine = replay = SlippageReplay(names, audit_depth=audit_depth)
    reader.refresh()
    if not reader.closed or reader.gaps or reader.manifest_hash != manifest["manifest_hash"]:
        raise ValueError("Incomplete stock replay")
    replay.finalize()
    return dict(run=run.name, analysis_hash=digest, rows=replay.rows,
                missing=sorted(s for s in symbols if replay.received[s] != {"ticks", "books"}),
                gaps={s: v.gap_at for s, v in replay.vwaps.items() if v.gap_at},
                decisions=replay.decisions, depth=replay.depth if audit_depth else {}, ranges=replay.range)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--symbols", nargs="+")
    args = parser.parse_args()
    print(json.dumps(study(args.run, set(args.symbols) if args.symbols else None), ensure_ascii=False))
