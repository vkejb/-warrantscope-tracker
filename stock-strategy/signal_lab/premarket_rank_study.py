"""Post-close research on rankings of the recorded pre-open expanded pool."""
import argparse
from datetime import datetime, time
import hashlib
import json
from pathlib import Path
from statistics import mean

from stage_a_prospective_watchlist_v01.price_first import load_sealed_snapshot
from .price_first_validation import replay_symbols
from .strategy_replay import TAIPEI, canonical_bytes


def rankings(snapshot, universe):
    values = {}
    sessions = snapshot.benchmark.calendar[-21:]
    for stock in snapshot.prepared_stocks:
        if stock.code not in universe:
            continue
        bars = stock.bars[-21:]
        if (len(bars) != 21 or [b.date for b in bars] != sessions
                or bars[-1].close > 190 or any(b.volume <= 0 or b.close <= 0 for b in bars)):
            continue
        latest = bars[-1]
        # Daily cash turnover proxy uses close times shares, consistently across days.
        impact = mean(abs(b.close / a.close - 1) / (b.volume * b.close)
                      for a, b in zip(bars, bars[1:]))
        values[stock.code] = (latest.volume * latest.close,
                              latest.volume / mean(b.volume for b in bars[:-1]), impact)
    if len(values) < 30:
        return {}
    return {name: sorted(values, key=lambda s: (direction * values[s][i], s))[:30]
            for i, (name, direction) in enumerate([("turnover", -1), ("relative_volume", -1),
                                                    ("low_impact", 1)])}


def study(run, audit, seal, calendar=None):
    watch = json.loads((run / "watchlist.json").read_bytes())
    source = json.loads((run.parent.parent / "session_analyses" / run.name / "session_manifest.json").read_bytes())
    manifest = json.loads((run / "run_manifest.json").read_bytes())
    digest = source.pop("analysis_hash")
    created = datetime.fromisoformat(watch["created_at"].replace("Z", "+00:00")).astimezone(TAIPEI)
    if (hashlib.sha256(canonical_bytes(source)).hexdigest() != digest or source["source_run_id"] != run.name
            or source["coverage_status"] != "FULL_SESSION" or not source["stream_coverage_pass"]
            or source["source_manifest_hash"] != manifest["manifest_hash"]
            or manifest["status"] != "COMPLETE" or manifest["event_counts"]["callback_errors"]
            or hashlib.sha256((run / "watchlist.json").read_bytes()).hexdigest() != manifest["artifacts"]["watchlist.json"]
            or created.strftime("%Y%m%d") != run.name[:8] or created.time() >= time(9)
            or not watch.get("stage_a_quotes_enabled", True)):
        raise ValueError("Unverified archived session or pre-open pool")
    expanded = watch.get("expanded_shadow_universe", {})
    day = watch["signal_date"]
    if not expanded.get("stocks"):
        return dict(run=run.name, status="NO_EXPANDED_POOL")
    snapshot, baseline = load_sealed_snapshot(audit, seal, calendar)
    if (day != expanded["signal_date"] or day != baseline["signal_date"] or day >= run.name[:8]
            or baseline["seal_hash"] != watch["stage_a_seal_hash"]):
        raise ValueError("Input date or seal mismatch")
    groups = rankings(snapshot, {s["stock_id"] for s in expanded["stocks"]})
    if not groups:
        return dict(run=run.name, status="INSUFFICIENT_ELIGIBLE_STOCKS")
    groups["original"] = [s["stock_id"] for s in watch["stocks"]]
    symbols = set().union(*groups.values())
    engine, observed = replay_symbols(run, symbols, manifest["manifest_hash"])
    return dict(run=run.name, status="REPLAY", input_hash=snapshot.input_manifest_hash,
                analysis_hash=digest, lists=groups, missing=sorted(symbols - observed),
                serial_gaps={s: engine.vwaps[s].gap_at for s in observed if engine.vwaps[s].gap_at},
                rows=engine.rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("run", "audit", "seal"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--calendar", type=Path)
    opts = parser.parse_args()
    print(json.dumps(study(opts.run, opts.audit, opts.seal, opts.calendar), ensure_ascii=False))
