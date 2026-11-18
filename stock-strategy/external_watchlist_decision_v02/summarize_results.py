from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_csv(path: Path, rows: list[dict], fields: list[str] | None = None) -> None:
    fields = fields or sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def summarize(output: Path) -> dict:
    coverage = list(csv.DictReader((output / "coverage.csv").open()))
    decisions = [json.loads(line) for line in (output / "decisions.jsonl").read_text().splitlines() if line.strip()]
    pool_rows = list(csv.DictReader((output / "pool_comparison.csv").open()))
    comparator_trades = list(csv.DictReader((output / "comparator_trades.csv").open()))
    metrics = json.loads((output / "research_metrics.json").read_text())

    checkpoint_rows = []
    for row in decisions:
        features = row.get("features", {})
        checkpoint_rows.append({
            "date": row["date"], "stock_id": row["stock_id"], "stock_name": row.get("stock_name", ""),
            "checkpoint": row["checkpoint"][11:19], "decision": row["decision"],
            "candidate_direction": row["candidate_direction"], "executable": row["executable"],
            "priority_selected": row.get("priority_selected", False),
            "short_eligibility": row["short_eligibility"], "quality_score": row.get("quality_score", ""),
            "last_price": features.get("last_price", ""), "relative_strength": features.get("relative_strength", ""),
            "vwap_edge": features.get("vwap_edge", ""), "momentum_3m": features.get("momentum_3m", ""),
            "opening_range_position": features.get("opening_range_position", ""),
            "spread_bps": features.get("spread_bps", ""), "noise_ratio": features.get("noise_ratio", ""),
            "long_stop_pct": features.get("long_stop_pct", ""), "short_stop_pct": features.get("short_stop_pct", ""),
            "reasons": "|".join(row.get("reasons", [])),
        })
    _write_csv(output / "checkpoint_decisions.csv", checkpoint_rows)

    daily_rows = []
    for day in sorted({row["date"] for row in coverage}):
        rows = [row for row in coverage if row["date"] == day]
        complete = sum(row["coverage"] == "COMPLETE" for row in rows)
        daily_rows.append({
            "date": day, "candidate_count": len(rows), "complete_count": complete,
            "missing_count": len(rows) - complete, "coverage_rate": complete / len(rows),
            "full_session_available": not all(row["reason"] == "NO_FULL_SESSION_RUN" for row in rows),
        })
    _write_csv(output / "daily_coverage.csv", daily_rows)

    checkpoint_summary = []
    for checkpoint in ("09:05:00", "09:10:00", "09:15:00"):
        rows = [row for row in checkpoint_rows if row["checkpoint"] == checkpoint]
        decision_counts = Counter(row["decision"] for row in rows)
        direction_counts = Counter(row["candidate_direction"] for row in rows)
        checkpoint_summary.append({
            "checkpoint": checkpoint, "row_count": len(rows),
            **{f"decision_{key}": decision_counts.get(key, 0) for key in ("LONG", "SHORT", "WAIT", "NO_TRADE", "MISSING_DATA")},
            "direction_long": direction_counts.get("LONG", 0),
            "direction_short": direction_counts.get("SHORT", 0),
            "direction_none": direction_counts.get("NONE", 0),
        })
    _write_csv(output / "checkpoint_summary.csv", checkpoint_summary)

    aggregate_rows = []
    for pool in ("EXTERNAL_10", "STAGE_A_TOP30", "ACTIVE_TURNOVER_TOP30"):
        rows = [row for row in pool_rows if row["pool"] == pool]
        trades = [row for row in comparator_trades if row["pool"] == pool and row["status"] == "SIMULATED"]
        input_count = sum(int(row["input_count"]) for row in rows)
        ready_count = sum(int(row["analysis_ready_count"]) for row in rows)
        net_returns = [float(row["net_return"]) for row in trades]
        aggregate_rows.append({
            "pool": pool,
            "comparison_status": "NOT_COMPARABLE_COVERAGE_MISMATCH",
            "calendar_day_count": len(rows),
            "full_session_day_count": sum(row["comparison_status"] != "NOT_COMPARABLE_NO_FULL_SESSION" for row in rows),
            "fully_covered_day_count": sum(row["comparison_status"] == "COMPARABLE" for row in rows),
            "input_count": input_count, "analysis_ready_count": ready_count,
            "analysis_ready_rate": ready_count / input_count if input_count else "",
            "executable_count": sum(int(row["executable_count"]) for row in rows),
            "selected_count": sum(int(row["selected_count"]) for row in rows),
            "simulated_count": len(trades),
            "mean_net_return": sum(net_returns) / len(net_returns) if net_returns else "",
            "positive_net_rate": sum(value > 0 for value in net_returns) / len(net_returns) if net_returns else "",
        })
    _write_csv(output / "pool_comparison_aggregate.csv", aggregate_rows)

    reason_counts = Counter()
    for row in coverage:
        if row["coverage"] == "COMPLETE":
            continue
        reason = row["reason"]
        if reason == "NO_FULL_SESSION_RUN":
            reason_counts["NO_FULL_SESSION_RUN"] += 1
        elif "NO_VALID_TICKS_RECEIVED_0900_1030" in reason:
            reason_counts["NO_ARCHIVED_QUOTES_FOR_SYMBOL"] += 1
        else:
            reason_counts["CHECKPOINT_DATA_GATE_FAILED"] += 1

    case_4916 = [
        row for row in checkpoint_rows if row["date"] == "20261118" and row["stock_id"] == "4916"
    ]
    final = {
        "status": "COMPLETE_WITH_DATA_LIMITATIONS",
        "input_validation": json.loads((output / "input_validation.json").read_text()),
        "coverage": {
            "complete_count": sum(row["coverage"] == "COMPLETE" for row in coverage),
            "total_count": len(coverage),
            "coverage_rate": sum(row["coverage"] == "COMPLETE" for row in coverage) / len(coverage),
            "missing_reason_counts": dict(sorted(reason_counts.items())),
            "daily": daily_rows,
        },
        "checkpoint_summary": checkpoint_summary,
        "research_metrics": metrics,
        "pool_comparison": aggregate_rows,
        "pool_comparison_conclusion": "NOT_COMPARABLE_COVERAGE_MISMATCH",
        "case_20261118_4916": case_4916,
        "definitions": {
            "wrong_direction": "09:15 candidate direction has negative signed return to last valid trade received within 120 seconds before 10:30",
            "wrong_direction_intercepted": "wrong_direction and executable_0915 is false",
            "direction_flip": "candidate_direction changes LONG<->SHORT between adjacent 09:05/09:10/09:15 observations",
            "no_entry_rate": "analysis-ready 09:15 rows not executable divided by analysis-ready 09:15 rows",
            "active_pool": "top 30 prior-session turnover ranks stored in the run watchlist before the session",
        },
        "actual_orders": 0, "actual_fills": 0, "broker_order_calls": 0,
    }
    final_path = output / "final_summary.json"
    final_path.write_text(json.dumps(final, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    summary_path = output / "summary.json"
    summary = json.loads(summary_path.read_text())
    summary.update({
        "comparator_status": final["pool_comparison_conclusion"],
        "extended_metrics": metrics,
        "final_summary": final_path.name,
    })
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest_path = output / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest.update(summary)
    manifest["artifacts"] = {
        path.name: _sha(path) for path in sorted(output.iterdir())
        if path.is_file() and path.name != manifest_path.name
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return final


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    final = summarize(args.output)
    print(json.dumps(final, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
