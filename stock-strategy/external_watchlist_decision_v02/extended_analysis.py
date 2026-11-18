from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import time
from pathlib import Path

from .backtest import CostModel, simulate_0915_to_1030
from .decision_engine import evaluate_checkpoint
from .research import (
    CHECKPOINTS,
    TRADING_DATES,
    _checkpoint,
    _full_session_run,
    _read_jsonl_gz,
    _received_local,
    load_watchlist,
)


def _write_csv(path: Path, rows: list[dict], fallback: list[str]) -> None:
    fields = sorted({key for row in rows for key in row}) or fallback
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _needed_window(row: dict) -> bool:
    stamp = str(row.get("received_at", ""))
    return len(stamp) >= 19 and stamp[11:19] <= "02:30:00"


def _load_events(run: Path, wanted: set[str]) -> tuple[dict[str, list[dict]], dict[str, list[dict]], list[dict]]:
    ticks: dict[str, list[dict]] = defaultdict(list)
    books: dict[str, list[dict]] = defaultdict(list)
    for row in _read_jsonl_gz(run / "expanded_ticks.jsonl.gz"):
        stock_id = str(row.get("stock_id"))
        if stock_id in wanted and _needed_window(row):
            ticks[stock_id].append(row)
    for row in _read_jsonl_gz(run / "expanded_books.jsonl.gz"):
        stock_id = str(row.get("stock_id"))
        if stock_id in wanted and _needed_window(row):
            books[stock_id].append(row)
    missing_ticks = {stock_id for stock_id in wanted if not ticks.get(stock_id)}
    missing_books = {stock_id for stock_id in wanted if not books.get(stock_id)}
    if missing_ticks:
        for row in _read_jsonl_gz(run / "ticks.jsonl.gz"):
            stock_id = str(row.get("stock_id"))
            if stock_id in missing_ticks and _needed_window(row):
                ticks[stock_id].append(row)
    if missing_books:
        for row in _read_jsonl_gz(run / "books.jsonl.gz"):
            stock_id = str(row.get("stock_id"))
            if stock_id in missing_books and _needed_window(row):
                books[stock_id].append(row)
    benchmark = [
        row for row in _read_jsonl_gz(run / "market_context_ticks.jsonl.gz")
        if str(row.get("stock_id")) == "0050" and _needed_window(row)
    ]
    return ticks, books, benchmark


def _pool_members(run: Path, external: list[dict]) -> dict[str, list[dict]]:
    data = json.loads((run / "watchlist.json").read_text())
    stage = data.get("stocks", [])[:30]
    active = sorted(
        data.get("expanded_shadow_universe", {}).get("stocks", []),
        key=lambda row: int(row.get("rank", 999999)),
    )[:30]
    return {
        "EXTERNAL_10": external,
        "STAGE_A_TOP30": [
            {"stock_id": str(row["stock_id"]), "stock_name": row.get("stock_name", ""), "short_eligibility": "UNKNOWN"}
            for row in stage
        ],
        "ACTIVE_TURNOVER_TOP30": [
            {"stock_id": str(row["stock_id"]), "stock_name": row.get("stock_name", ""), "short_eligibility": "UNKNOWN"}
            for row in active
        ],
    }


def _exit_price(ticks: list[dict], session: str) -> tuple[float | None, str]:
    cutoff = _checkpoint(session, "10:30:00")
    eligible = []
    for row in ticks:
        received = _received_local(row)
        try:
            price = float(row.get("deal_price", 0) or 0)
        except (TypeError, ValueError):
            continue
        if cutoff.replace(minute=28) <= received <= cutoff and price > 0:
            eligible.append((received, price))
    if not eligible:
        return None, ""
    received, price = max(eligible)
    return price, received.isoformat()


def run_extended(*, watchlist_path: Path, archive_root: Path, base_output: Path) -> dict:
    watchlist = load_watchlist(watchlist_path)
    by_date: dict[str, list[dict]] = defaultdict(list)
    for row in watchlist:
        by_date[row["date"]].append(row)
    external_decisions = [json.loads(line) for line in (base_output / "decisions.jsonl").read_text().splitlines() if line.strip()]
    external_by_key = {(row["date"], row["stock_id"], row["checkpoint"]): row for row in external_decisions}

    comparator_decisions: list[dict] = []
    comparator_trades: list[dict] = []
    comparison_rows: list[dict] = []
    outcome_rows: list[dict] = []

    for session in TRADING_DATES:
        run = _full_session_run(archive_root / "runs", session)
        if run is None:
            for pool, count in (("EXTERNAL_10", 10), ("STAGE_A_TOP30", 30), ("ACTIVE_TURNOVER_TOP30", 30)):
                comparison_rows.append({
                    "date": session, "pool": pool, "input_count": count,
                    "comparison_status": "NOT_COMPARABLE_NO_FULL_SESSION",
                    "analysis_ready_count": 0, "analysis_ready_rate": "",
                    "executable_count": 0, "selected_count": 0, "simulated_count": 0,
                    "mean_net_return": "", "positive_net_rate": "",
                })
            continue
        pools = _pool_members(run, by_date[session])
        wanted = {row["stock_id"] for members in pools.values() for row in members}
        ticks, books, benchmark = _load_events(run, wanted)
        checkpoint = _checkpoint(session, "09:15:00")

        for pool, members in pools.items():
            pool_rows = []
            for member in members:
                decision = evaluate_checkpoint(
                    stock_id=member["stock_id"], checkpoint=checkpoint,
                    stock_ticks=ticks.get(member["stock_id"], []),
                    stock_books=books.get(member["stock_id"], []),
                    benchmark_ticks=benchmark,
                    short_eligibility=member.get("short_eligibility", "UNKNOWN"),
                )
                record = {"date": session, "pool": pool, "stock_name": member.get("stock_name", ""), **decision}
                pool_rows.append(record)
            eligible = sorted(
                (row for row in pool_rows if row["executable"]),
                key=lambda row: row["quality_score"], reverse=True,
            )
            selected_ids = {row["stock_id"] for row in eligible[:3]}
            pool_trades = []
            for row in pool_rows:
                row["priority_selected"] = row["stock_id"] in selected_ids
                comparator_decisions.append(row)
                if row["priority_selected"]:
                    simulation = simulate_0915_to_1030(
                        side=row["decision"], checkpoint=checkpoint,
                        books=books.get(row["stock_id"], []), costs=CostModel(),
                    )
                    trade = {"date": session, "pool": pool, "stock_id": row["stock_id"], **simulation}
                    comparator_trades.append(trade)
                    pool_trades.append(trade)
            ready = sum(row["decision"] != "MISSING_DATA" for row in pool_rows)
            simulated = [row for row in pool_trades if row.get("status") == "SIMULATED"]
            comparison_rows.append({
                "date": session, "pool": pool, "input_count": len(members),
                "comparison_status": "COMPARABLE" if ready == len(members) else "PARTIAL_DATA_NOT_FAIR",
                "analysis_ready_count": ready,
                "analysis_ready_rate": ready / len(members) if members else "",
                "executable_count": len(eligible), "selected_count": len(selected_ids),
                "simulated_count": len(simulated),
                "mean_net_return": sum(row["net_return"] for row in simulated) / len(simulated) if simulated else "",
                "positive_net_rate": sum(row["net_return"] > 0 for row in simulated) / len(simulated) if simulated else "",
            })

        for member in by_date[session]:
            key = (session, member["stock_id"], checkpoint.isoformat())
            decision = external_by_key[key]
            exit_price, exit_time = _exit_price(ticks.get(member["stock_id"], []), session)
            entry_price = decision.get("features", {}).get("last_price")
            direction = decision.get("candidate_direction")
            directional_return = None
            wrong = None
            if entry_price and exit_price and direction in {"LONG", "SHORT"}:
                raw_return = exit_price / entry_price - 1.0
                directional_return = raw_return if direction == "LONG" else -raw_return
                wrong = directional_return < 0
            outcome_rows.append({
                "date": session, "stock_id": member["stock_id"], "stock_name": member["stock_name"],
                "decision_0915": decision["decision"], "candidate_direction_0915": direction,
                "executable_0915": decision["executable"], "priority_selected_0915": decision.get("priority_selected", False),
                "entry_reference_price_0915": entry_price or "", "exit_reference_price_1030": exit_price or "",
                "exit_reference_received_at": exit_time, "directional_return_to_1030": directional_return if directional_return is not None else "",
                "wrong_direction": wrong if wrong is not None else "",
                "wrong_direction_intercepted": (wrong and not decision["executable"]) if wrong is not None else "",
            })

    flips = 0
    candidates_with_flip = 0
    for item in watchlist:
        directions = []
        for checkpoint_value in CHECKPOINTS:
            key = (item["date"], item["stock_id"], _checkpoint(item["date"], checkpoint_value).isoformat())
            direction = external_by_key[key]["candidate_direction"]
            if direction in {"LONG", "SHORT"}:
                directions.append(direction)
        item_flips = sum(left != right for left, right in zip(directions, directions[1:]))
        flips += item_flips
        candidates_with_flip += item_flips > 0

    ready_outcomes = [row for row in outcome_rows if row["wrong_direction"] != ""]
    wrong_rows = [row for row in ready_outcomes if row["wrong_direction"]]
    executable = [row for row in outcome_rows if row["executable_0915"]]
    selected = [row for row in outcome_rows if row["priority_selected_0915"]]
    simulated_external = [
        row for row in comparator_trades
        if row["pool"] == "EXTERNAL_10" and row.get("status") == "SIMULATED"
    ]
    selected_missing = [
        row for row in comparator_trades
        if row["pool"] == "EXTERNAL_10" and row.get("status") != "SIMULATED"
    ]
    decisions_0915 = [row for row in external_decisions if row["checkpoint"].endswith("09:15:00+08:00")]
    analysis_ready = [row for row in decisions_0915 if row["decision"] != "MISSING_DATA"]
    metrics = {
        "direction_flip_count": flips,
        "candidates_with_direction_flip": candidates_with_flip,
        "direction_outcome_evaluable_count": len(ready_outcomes),
        "wrong_direction_count": len(wrong_rows),
        "wrong_direction_intercepted_count": sum(row["wrong_direction_intercepted"] is True for row in wrong_rows),
        "wrong_direction_interception_rate": (
            sum(row["wrong_direction_intercepted"] is True for row in wrong_rows) / len(wrong_rows) if wrong_rows else None
        ),
        "analysis_ready_0915_count": len(analysis_ready),
        "missing_data_0915_count": len(decisions_0915) - len(analysis_ready),
        "executable_opportunity_count": len(executable),
        "selected_opportunity_count": len(selected),
        "no_entry_count": len(analysis_ready) - len(executable),
        "no_entry_rate": (len(analysis_ready) - len(executable)) / len(analysis_ready) if analysis_ready else None,
        "selected_simulated_count": len(simulated_external),
        "selected_unfilled_count": len(selected_missing),
        "selected_unfilled_rate": len(selected_missing) / len(selected) if selected else None,
        "mean_net_return": (
            sum(row["net_return"] for row in simulated_external) / len(simulated_external) if simulated_external else None
        ),
        "positive_net_rate": (
            sum(row["net_return"] > 0 for row in simulated_external) / len(simulated_external) if simulated_external else None
        ),
        "actual_orders": 0,
        "actual_fills": 0,
        "broker_order_calls": 0,
    }

    _write_csv(base_output / "pool_comparison.csv", comparison_rows, ["date", "pool", "comparison_status"])
    _write_csv(base_output / "comparator_trades.csv", comparator_trades, ["date", "pool", "status"])
    _write_csv(base_output / "candidate_outcomes.csv", outcome_rows, ["date", "stock_id"])
    with (base_output / "comparator_decisions.jsonl").open("w", encoding="utf-8") as handle:
        for row in comparator_decisions:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    (base_output / "research_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--base-output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_extended(
        watchlist_path=args.watchlist, archive_root=args.archive_root, base_output=args.base_output,
    ), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
