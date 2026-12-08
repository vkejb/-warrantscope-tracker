"""Replay the original Top30 with a five-session direction filter versus 0050."""
import argparse
from datetime import datetime, time
from hashlib import sha256
import json
from pathlib import Path

from stage_a_prospective_watchlist_v01.price_first import load_sealed_snapshot
from .price_first_validation import replay_symbols
from .strategy_replay import TAIPEI, canonical_bytes


def premarket_directions(snapshot, symbols):
    benchmark = snapshot.benchmark
    dates = benchmark.calendar[-6:]
    prices = benchmark.normalized_closes[-6:]
    directions = {s: {"side": "MISSING_DATA", "excess_return": None} for s in symbols}
    if (len(dates) != 6 or any(p is None or p <= 0 for p in prices)
            or len(set(benchmark.segment_ids[-6:])) != 1):
        return directions
    market_growth = prices[-1] / prices[0]
    for stock in snapshot.prepared_stocks:
        if stock.code not in symbols:
            continue
        bars = stock.bars[-6:]
        if [b.date for b in bars] != dates or len(set(stock.segment_ids[-6:])) != 1:
            continue
        excess = bars[-1].close / bars[0].close - market_growth
        side = "NEUTRAL" if abs(excess) <= 1e-12 else ("LONG" if excess > 0 else "SHORT")
        directions[stock.code] = {"side": side, "excess_return": excess}
    return directions


def study(run, audit, seal, calendar=None):
    watch = json.loads((run / "watchlist.json").read_bytes())
    source = json.loads((run.parent.parent / "session_analyses" / run.name / "session_manifest.json").read_bytes())
    manifest = json.loads((run / "run_manifest.json").read_bytes())
    digest = source.pop("analysis_hash")
    snapshot, baseline = load_sealed_snapshot(audit, seal, calendar)
    created = datetime.fromisoformat(watch["created_at"].replace("Z", "+00:00")).astimezone(TAIPEI)
    if (sha256(canonical_bytes(source)).hexdigest() != digest or source["source_run_id"] != run.name
            or source["coverage_status"] != "FULL_SESSION" or not source["stream_coverage_pass"]
            or manifest["status"] != "COMPLETE" or manifest["event_counts"]["callback_errors"]
            or baseline["seal_hash"] != watch["stage_a_seal_hash"] or baseline["signal_date"] != watch["signal_date"]
            or watch["signal_date"] >= run.name[:8] or created.strftime("%Y%m%d") != run.name[:8]
            or created.time() >= time(9) or not watch.get("stage_a_quotes_enabled", True)):
        raise ValueError("Unverified session or pre-open selection")
    ids = {s["stock_id"] for s in watch["stocks"]}
    if len(ids) != 30 or ids != {s["stock_id"] for s in baseline["stocks"]}:
        raise ValueError("Original Top30 mismatch")
    directions = premarket_directions(snapshot, ids)
    engine, observed = replay_symbols(run, ids, source["source_manifest_hash"])
    for r in engine.rows:
        r["premarket_side"] = directions[r["symbol"]]["side"]
        r["retained"] = r["premarket_side"] == r["side"]
    return dict(run=run.name, analysis_hash=digest, seal_hash=baseline["seal_hash"],
                direction_as_of=watch["signal_date"], directions=directions,
                missing_quotes=sorted(ids - observed), serial_gaps={s:engine.vwaps[s].gap_at
                for s in ids if engine.vwaps[s].gap_at}, rows=engine.rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("run", "audit", "seal"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--calendar", type=Path)
    args = parser.parse_args()
    print(json.dumps(study(args.run, args.audit, args.seal, args.calendar), ensure_ascii=False))
