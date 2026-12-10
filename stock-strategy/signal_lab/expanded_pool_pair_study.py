"""Compare the production paper strategy across sealed pools at one lot."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import fields, replace
from datetime import datetime
from functools import partial
from hashlib import sha256
import json
from pathlib import Path

from expanded_shadow_universe_v01.paper import load_expanded_candidates
from paper_shadow_v01.runner import _load_market_context, _replay_paper_track, _verify_published, load_session
from yuanta_live_runtime_v01.strategy import LiveDirectionEngine, LiveSignal
from yuanta_intraday_shadow_v01.collector import canonical_bytes
from yuanta_intraday_shadow_v01.direction_follow_backtest import _projected_net_pnl
from yuanta_intraday_shadow_v01.exploratory_backtest import _tick_size
from yuanta_intraday_shadow_v01.live_parity_backtest import _validate_full_session_coverage


class OneLotEngine(LiveDirectionEngine):
    def choose_entry(self, decision, *, allow_short):
        candidate = super().choose_entry(decision, allow_short=allow_short)
        return replace(candidate, quantity=1000) if candidate is not None else None


class PublishedEntryEngine(OneLotEngine):
    def __init__(self, *args, trade, **kwargs):
        super().__init__(*args, **kwargs)
        values = {f.name: trade[f.name] for f in fields(LiveSignal) if f.name in trade}
        values.update(quantity=1000, decision_time=datetime.fromisoformat(trade["entry_time"]))
        self.signal = LiveSignal(**values)

    def choose_entry(self, decision, *, allow_short):
        return self.signal if self.signal.decision_time == decision else None


def compare(task):
    collector, project, row, fixed = task
    day = row["date"]
    run = collector / "runs" / row["run_id"]
    source = json.loads((run / "run_manifest.json").read_bytes())
    session_path = collector / "session_analyses" / run.name / "session_manifest.json"
    session = json.loads(session_path.read_bytes())
    analysis_hash = session.pop("analysis_hash")
    if (sha256(canonical_bytes(session)).hexdigest() != analysis_hash
            or session["source_run_id"] != run.name
            or session["source_manifest_hash"] != source["manifest_hash"]
            or not session["stream_coverage_pass"] or session["coverage_status"] != "FULL_SESSION"
            or source["status"] != "COMPLETE" or source["event_counts"]["callback_errors"]
            or any(source.get(k) != 0 for k in ("actual_orders", "actual_fills", "broker_order_calls"))):
        raise ValueError(f"Unverified session {day}")

    watch = json.loads((run / "watchlist.json").read_bytes())
    primary_symbols = {s["stock_id"] for s in watch["stocks"]}
    expanded_symbols = {s["stock_id"] for s in watch["expanded_shadow_universe"]["stocks"]}
    if len(primary_symbols) != 30 or watch.get("stage_a_quotes_enabled") is False:
        raise ValueError(f"Invalid primary watchlist {day}")
    published = {}
    for arm, module, field in (("primary", "paper_shadow_v01", "paper_run_id"),
                               ("expanded", "expanded_shadow_universe_v01", "expanded_paper_run_id")):
        folder = project / module / "runtime" / "days" / day / row[field]
        manifest = _verify_published(folder)
        if (manifest["source_run_id"] != run.name or manifest["source_manifest_hash"] != source["manifest_hash"]
                or manifest["session_analysis_hash"] != analysis_hash
                or manifest.get("actual_orders") != 0 or manifest.get("actual_fills") != 0):
            raise ValueError(f"Unverified paper report {arm} on {day}")
        trades = [json.loads(line) for line in (folder / "paper_trades.jsonl").read_text().splitlines()]
        published[arm] = next((t for t in trades if t["strategy_variant"] == "PRODUCTION_ANTI_CHASE"), None)

    primary, coverage = load_session([run])
    _validate_full_session_coverage(coverage)
    market = _load_market_context(run, source)
    selected = {t["stock_id"] for t in published.values() if t}
    subset = selected | primary_symbols if fixed else None
    expanded, _ = load_expanded_candidates(run, symbols=subset)
    expected_expanded = expanded_symbols & subset if subset is not None else expanded_symbols
    missing = {
        name: sorted(s for s in expected if not all(data.get(s, {}).get(k) for k in ("ticks", "books")))
        for name, data, expected in (
            ("primary", primary, primary_symbols),
            ("expanded", expanded, expected_expanded),
        )
    }

    def replay(candidates, engine_factory=OneLotEngine):
        result = _replay_paper_track(candidates, market, coverage, engine_factory=engine_factory)
        trade = result["trade"]
        output = {"reason": result["reason"], "trade": trade}
        if trade:
            exit_price = trade["exit_price"]
            price = round(exit_price - _tick_size(exit_price - 1e-6), 2)
            output["exit_one_tick_worse"] = _projected_net_pnl("LONG", trade["entry_price"], price, 1000)[3]
        return output

    def replay_pool(candidates, arm):
        if not fixed:
            return replay(candidates)
        trade = published[arm]
        if trade is None:
            return {"reason": "NO_PUBLISHED_TRADE", "trade": None}
        symbol = trade["stock_id"]
        return replay({symbol: candidates[symbol]}, partial(PublishedEntryEngine, trade=trade))

    arms = {
        "primary": replay_pool(primary, "primary"),
        "expanded": replay_pool(expanded, "expanded"),
        "overlap_expanded": replay({s: d for s, d in expanded.items() if s in primary_symbols}),
    }
    entry_fields = ("stock_id", "entry_time", "entry_price")
    entry_matches = {}
    for arm, old in published.items():
        current = arms[arm]["trade"]
        entry_matches[arm] = (
            all(current[k] == old[k] for k in entry_fields)
            if old and current else old is None and current is None
        )
    return dict(date=day, run=run.name, analysis_hash=analysis_hash, arms=arms, published=published,
                missing=missing, primary_symbols=sorted(primary_symbols), entry_matches=entry_matches)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path("."))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--fixed", action="store_true", help="Preserve published entries and replay exits at one lot")
    args = parser.parse_args()
    collector = args.project / "yuanta_intraday_shadow_v01" / "runtime"
    days = {}
    for line in (collector / "automatic_runs.jsonl").read_text().splitlines():
        row = json.loads(line)
        if (row.get("coverage") == "FULL_SESSION" and row.get("paper_run_id") and row.get("expanded_paper_run_id")
                and "20261006" <= row["date"] <= "20261210"):
            days[row["date"]] = row
    with ProcessPoolExecutor(args.workers) as pool:
        tasks = [(collector, args.project, days[day], args.fixed) for day in sorted(days)]
        futures = [pool.submit(compare, task) for task in tasks]
        for future in as_completed(futures):
            print(json.dumps(future.result(), ensure_ascii=False), flush=True)
