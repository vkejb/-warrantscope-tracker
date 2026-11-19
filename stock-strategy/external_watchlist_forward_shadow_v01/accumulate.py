from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .runner import _hash_json, _sha, _write_csv

TAIPEI = ZoneInfo("Asia/Taipei")


def _returns(path: Path, *, status_field: str, simulated_value: str) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    output = []
    for row in rows:
        if row.get(status_field) == simulated_value and row.get("net_return") not in {None, ""}:
            output.append(row)
    return output


def accumulate(runtime_root: Path, output_root: Path) -> tuple[Path, dict]:
    discovered = []
    for report_path in sorted(runtime_root.glob("20*/**/daily_report.json")):
        run_dir = report_path.parent
        manifest_path = run_dir / "run_manifest.json"
        if not manifest_path.exists():
            continue
        report = json.loads(report_path.read_text())
        manifest = json.loads(manifest_path.read_text())
        discovered.append({"run_dir": run_dir, "report": report, "manifest": manifest})
    eligible_by_day = defaultdict(list)
    daily_rows = []
    for item in discovered:
        report = item["report"]
        eligible = report.get("mode") == "FORWARD" and report.get("quality", {}).get("forward_sample_eligibility") == "ELIGIBLE_COMPLETE_FORWARD_SAMPLE"
        row = {
            "session": report.get("session"), "run_id": item["run_dir"].name,
            "mode": report.get("mode"), "eligibility": report.get("quality", {}).get("forward_sample_eligibility"),
            "included": False, "exclusion_reason": "" if eligible else "NOT_COMPLETE_FORWARD_SAMPLE",
        }
        daily_rows.append(row)
        if eligible:
            eligible_by_day[row["session"]].append((item, row))
    included = []
    for session, items in eligible_by_day.items():
        if len(items) != 1:
            for _item, row in items:
                row["exclusion_reason"] = "DUPLICATE_ELIGIBLE_RUNS_FOR_SESSION"
            continue
        item, row = items[0]
        row["included"] = True
        included.append(item)
    trade_rows = []
    for item in included:
        run_dir = item["run_dir"]
        for model, path, field, value in (
            ("BASELINE_V0_2", run_dir / "baseline_trades.csv", "status", "SIMULATED"),
            ("WAIT_FOR_ENTRY_V0_1", run_dir / "wait_results.csv", "trade_status", "SIMULATED"),
        ):
            for row in _returns(path, status_field=field, simulated_value=value):
                trade_rows.append({"model": model, "session": item["report"]["session"], **row})
    complete_days = len(included)
    independent_trades = len(trade_rows)
    if complete_days < 20:
        status = "COLLECTING_UNTIL_20_COMPLETE_DAYS"
    elif independent_trades < 20:
        status = "CONTINUE_COLLECTING_LOW_INDEPENDENT_TRADE_COUNT"
    else:
        status = "READY_FOR_DESCRIPTIVE_REVIEW_NO_EDGE_CLAIM"
    summary = {
        "status": status, "complete_forward_day_count": complete_days,
        "independent_trade_count": independent_trades, "minimum_complete_days": 20,
        "included_sessions": sorted(item["report"]["session"] for item in included),
        "duplicate_eligible_sessions": sorted(session for session, items in eligible_by_day.items() if len(items) != 1),
        "warning": "Small samples remain descriptive; do not claim stable advantage.",
    }
    stamp = datetime.now(TAIPEI).strftime("%Y%m%dT%H%M%S%z")
    output_dir = output_root / stamp
    output_dir.mkdir(parents=True, exist_ok=False)
    _write_csv(output_dir / "daily_index.csv", daily_rows, ["session", "run_id", "included", "exclusion_reason"])
    _write_csv(output_dir / "trades.csv", trade_rows, ["model", "session", "stock_id", "net_return"])
    (output_dir / "cumulative_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    manifest = {
        "runtime_root": str(runtime_root), "summary_hash": _hash_json(summary),
        "artifacts": {path.name: _sha(path) for path in output_dir.iterdir()},
        "safety": {"actual_orders": 0, "broker_connections_opened": 0, "subscriptions_changed": 0},
    }
    (output_dir / "cumulative_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return output_dir, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Accumulate unique complete forward-shadow days")
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    output, summary = accumulate(args.runtime_root, args.output_root)
    print(json.dumps({"output_dir": str(output), **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
