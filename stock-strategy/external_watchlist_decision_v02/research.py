from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

from .backtest import CostModel, simulate_0915_to_1030
from .decision_engine import DecisionConfig, config_dict, evaluate_checkpoint

TAIPEI = ZoneInfo("Asia/Taipei")
CHECKPOINTS = ("09:05:00", "09:10:00", "09:15:00")
TRADING_DATES = ("20261109", "20261110", "20261111", "20261112", "20261113", "20261116", "20261117", "20261118")
MODULE_ID = "EXTERNAL_WATCHLIST_DECISION_V0_2_LOCAL_BRIDGE"


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_jsonl_gz(path: Path) -> Iterable[dict]:
    if not path.exists():
        return
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def load_watchlist(path: Path) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"required external watchlist not found: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or "date" not in rows[0] or not ({"stock_id", "symbol"} & set(rows[0])):
        raise ValueError("watchlist CSV requires date and either symbol or stock_id")
    normalized = []
    for row in rows:
        session = str(row["date"]).replace("-", "")
        normalized.append(
            {
                "date": session,
                "stock_id": str(row.get("symbol") or row.get("stock_id") or "").strip(),
                "stock_name": str(row.get("name") or row.get("stock_name") or "").strip(),
                "source_label": str(row.get("source_label", "EXTERNAL_10")).strip() or "EXTERNAL_10",
                "source_bias": str(row.get("source_bias", "UNKNOWN")).strip().upper() or "UNKNOWN",
                "short_eligibility": str(row.get("short_eligibility", "UNKNOWN")).strip().upper() or "UNKNOWN",
            }
        )
    duplicates = [(row["date"], row["stock_id"]) for row in normalized]
    if len(duplicates) != len(set(duplicates)):
        raise ValueError("duplicate date,stock_id rows in watchlist")
    return normalized


def validate_watchlist(rows: list[dict]) -> dict:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        counts[row["date"]] += 1
    duplicate_keys = sorted(
        key for key in {(row["date"], row["stock_id"]) for row in rows}
        if sum(1 for row in rows if (row["date"], row["stock_id"]) == key) > 1
    )
    invalid_symbols = sorted({row["stock_id"] for row in rows if len(row["stock_id"]) != 4 or not row["stock_id"].isdigit()})
    unexpected_dates = sorted(set(counts) - set(TRADING_DATES))
    missing_dates = sorted(set(TRADING_DATES) - set(counts))
    invalid_daily_counts = {day: counts.get(day, 0) for day in TRADING_DATES if counts.get(day, 0) != 10}
    passed = not any((len(rows) != 80, duplicate_keys, invalid_symbols, unexpected_dates, missing_dates, invalid_daily_counts))
    return {
        "status": "PASS" if passed else "FAIL",
        "row_count": len(rows),
        "unique_date_symbol_count": len({(row["date"], row["stock_id"]) for row in rows}),
        "date_count": len(counts),
        "daily_counts": dict(sorted(counts.items())),
        "duplicate_date_symbols": [list(key) for key in duplicate_keys],
        "invalid_symbols": invalid_symbols,
        "unexpected_dates": unexpected_dates,
        "missing_dates": missing_dates,
        "invalid_daily_counts": invalid_daily_counts,
    }


def _full_session_run(runs_dir: Path, session: str) -> Path | None:
    candidates: list[tuple[int, Path]] = []
    for run in runs_dir.glob(f"{session}T*"):
        manifest_path = run / "run_manifest.json"
        analysis_path = runs_dir.parent / "session_analyses" / run.name / "session_manifest.json"
        if not manifest_path.exists() or not analysis_path.exists():
            continue
        manifest = json.loads(manifest_path.read_text())
        analysis = json.loads(analysis_path.read_text())
        if manifest.get("status") != "COMPLETE" or analysis.get("coverage_status") != "FULL_SESSION":
            continue
        if not analysis.get("stream_coverage_pass") or manifest.get("callback_error_types"):
            continue
        candidates.append((int(manifest.get("event_counts", {}).get("expanded_ticks", 0)), run))
    return max(candidates, default=(0, None))[1]


def _checkpoint(session: str, value: str) -> datetime:
    return datetime.combine(datetime.strptime(session, "%Y%m%d").date(), time.fromisoformat(value), TAIPEI)


def _received_local(row: dict) -> datetime:
    return datetime.fromisoformat(str(row["received_at"]).replace("Z", "+00:00")).astimezone(TAIPEI)


def _quote_delay_ms(row: dict) -> float | None:
    raw = str(row.get("quote_time", ""))
    if not raw or raw.startswith("00:00"):
        return None
    received = _received_local(row)
    try:
        exchange = datetime.combine(received.date(), time.fromisoformat(raw), TAIPEI)
    except ValueError:
        return None
    return (received - exchange).total_seconds() * 1000.0


def audit_and_decide(*, watchlist_path: Path, archive_root: Path, output_dir: Path) -> dict:
    rows = load_watchlist(watchlist_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    input_validation = validate_watchlist(rows)
    validation_path = output_dir / "input_validation.json"
    validation_path.write_text(json.dumps(input_validation, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if input_validation["status"] != "PASS":
        raise ValueError(f"watchlist validation failed: {input_validation}")
    by_date: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_date[row["date"]].append(row)

    coverage_rows: list[dict] = []
    decision_rows: list[dict] = []
    books_cache: dict[tuple[str, str], list[dict]] = {}
    run_sources: dict[str, dict] = {}
    for session in sorted(by_date):
        run = _full_session_run(archive_root / "runs", session)
        if run is None:
            for item in by_date[session]:
                coverage_rows.append({
                    **item, "coverage": "MISSING_DATA", "reason": "NO_FULL_SESSION_RUN",
                    "valid_tick_count_0900_1030": 0, "book_count_all_session": 0,
                    "first_received_at": "", "last_received_at": "",
                    "max_exchange_to_receive_delay_ms": "", "source_run_id": "",
                })
                for checkpoint_value in CHECKPOINTS:
                    decision_rows.append({
                        "date": session, "stock_name": item["stock_name"], "stock_id": item["stock_id"],
                        "checkpoint": _checkpoint(session, checkpoint_value).isoformat(),
                        "decision": "MISSING_DATA", "candidate_direction": "NONE",
                        "executable": False, "short_eligibility": item["short_eligibility"],
                        "quality_score": None, "features": {}, "reasons": ["NO_FULL_SESSION_RUN"],
                    })
            continue
        manifest_path = run / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text())
        run_sources[session] = {"run_id": run.name, "manifest_sha256": _sha(manifest_path)}
        requested_ids = {item["stock_id"] for item in by_date[session]}
        benchmark_ticks = [row for row in _read_jsonl_gz(run / "market_context_ticks.jsonl.gz") if str(row.get("stock_id")) == "0050"]
        ticks_by: dict[str, list[dict]] = defaultdict(list)
        books_by: dict[str, list[dict]] = defaultdict(list)
        for row in _read_jsonl_gz(run / "expanded_ticks.jsonl.gz"):
            stock_id = str(row.get("stock_id"))
            if stock_id in requested_ids:
                ticks_by[stock_id].append(row)
        for row in _read_jsonl_gz(run / "expanded_books.jsonl.gz"):
            stock_id = str(row.get("stock_id"))
            if stock_id in requested_ids:
                books_by[stock_id].append(row)
        missing_tick_ids = {stock_id for stock_id in requested_ids if not ticks_by.get(stock_id)}
        missing_book_ids = {stock_id for stock_id in requested_ids if not books_by.get(stock_id)}
        if missing_tick_ids:
            for row in _read_jsonl_gz(run / "ticks.jsonl.gz"):
                stock_id = str(row.get("stock_id"))
                if stock_id in missing_tick_ids:
                    ticks_by[stock_id].append(row)
        if missing_book_ids:
            for row in _read_jsonl_gz(run / "books.jsonl.gz"):
                stock_id = str(row.get("stock_id"))
                if stock_id in missing_book_ids:
                    books_by[stock_id].append(row)

        for item in by_date[session]:
            stock_id = item["stock_id"]
            ticks = ticks_by.get(stock_id, [])
            books = books_by.get(stock_id, [])
            books_cache[(session, stock_id)] = books
            in_window = [row for row in ticks if time(9, 0) <= _received_local(row).time() <= time(10, 30) and float(row.get("deal_price", 0) or 0) > 0]
            delays = [value for value in (_quote_delay_ms(row) for row in in_window) if value is not None]
            checkpoint_results = []
            for checkpoint_value in CHECKPOINTS:
                decision = evaluate_checkpoint(
                    stock_id=stock_id,
                    checkpoint=_checkpoint(session, checkpoint_value),
                    stock_ticks=ticks,
                    stock_books=books,
                    benchmark_ticks=benchmark_ticks,
                    short_eligibility=item["short_eligibility"],
                )
                decision_rows.append({"date": session, "stock_name": item["stock_name"], **decision})
                checkpoint_results.append(decision)
            exit_cutoff = _checkpoint(session, "10:30:00")
            exit_ticks = [row for row in in_window if abs((_received_local(row) - exit_cutoff).total_seconds()) <= 120]
            exit_books = [row for row in books if abs((_received_local(row) - exit_cutoff).total_seconds()) <= 120]
            coverage = "COMPLETE" if (
                all(row["decision"] != "MISSING_DATA" for row in checkpoint_results)
                and exit_ticks and exit_books
            ) else "MISSING_DATA"
            reasons = []
            if not in_window:
                reasons.append("NO_VALID_TICKS_RECEIVED_0900_1030")
            if not books:
                reasons.append("NO_FIVE_LEVEL_BOOKS")
            if any(row["decision"] == "MISSING_DATA" for row in checkpoint_results):
                reasons.append("CHECKPOINT_DATA_GATE_FAILED")
            if not exit_ticks:
                reasons.append("NO_TICK_WITHIN_120S_OF_1030")
            if not exit_books:
                reasons.append("NO_BOOK_WITHIN_120S_OF_1030")
            coverage_rows.append(
                {
                    **item,
                    "coverage": coverage,
                    "reason": "|".join(reasons),
                    "valid_tick_count_0900_1030": len(in_window),
                    "book_count_all_session": len(books),
                    "first_received_at": min((_received_local(row).isoformat() for row in in_window), default=""),
                    "last_received_at": max((_received_local(row).isoformat() for row in in_window), default=""),
                    "max_exchange_to_receive_delay_ms": max(delays, default=""),
                    "source_run_id": run.name,
                }
            )

    selected: dict[tuple[str, str], list[str]] = {}
    for session in sorted(by_date):
        for checkpoint_value in CHECKPOINTS:
            checkpoint_iso = _checkpoint(session, checkpoint_value).isoformat()
            eligible = [
                row for row in decision_rows
                if row["date"] == session and row["checkpoint"] == checkpoint_iso and row["executable"]
            ]
            eligible.sort(key=lambda row: row["quality_score"], reverse=True)
            chosen = {row["stock_id"] for row in eligible[:3]}
            selected[(session, checkpoint_value)] = sorted(chosen)
            for row in decision_rows:
                if row["date"] == session and row["checkpoint"] == checkpoint_iso:
                    row["priority_selected"] = row["stock_id"] in chosen

    trade_rows: list[dict] = []
    for row in decision_rows:
        if not row.get("priority_selected") or not row["checkpoint"].endswith("09:15:00+08:00"):
            continue
        simulation = simulate_0915_to_1030(
            side=row["decision"],
            checkpoint=datetime.fromisoformat(row["checkpoint"]),
            books=books_cache.get((row["date"], row["stock_id"]), []),
            costs=CostModel(),
        )
        trade_rows.append({"date": row["date"], "stock_id": row["stock_id"], **simulation})

    coverage_path = output_dir / "coverage.csv"
    decisions_path = output_dir / "decisions.jsonl"
    trades_path = output_dir / "simulated_trades.csv"
    with coverage_path.open("w", encoding="utf-8", newline="") as handle:
        fieldnames = sorted({key for row in coverage_rows for key in row})
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(coverage_rows)
    with decisions_path.open("w", encoding="utf-8") as handle:
        for row in decision_rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    trade_fields = sorted({key for row in trade_rows for key in row}) or ["date", "stock_id", "status"]
    with trades_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=trade_fields)
        writer.writeheader()
        writer.writerows(trade_rows)

    complete = sum(row["coverage"] == "COMPLETE" for row in coverage_rows)
    summary = {
        "module_id": MODULE_ID,
        "status": "COMPLETE" if len(rows) == 80 and set(by_date) == set(TRADING_DATES) else "PARTIAL_INPUT",
        "input_validation": input_validation,
        "input_rows": len(rows),
        "expected_rows": 80,
        "complete_coverage_rows": complete,
        "coverage_rate": complete / len(rows) if rows else None,
        "simulated_trade_count": sum(row.get("status") == "SIMULATED" for row in trade_rows),
        "simulated_mean_net_return": (
            sum(row["net_return"] for row in trade_rows if row.get("status") == "SIMULATED")
            / sum(row.get("status") == "SIMULATED" for row in trade_rows)
            if any(row.get("status") == "SIMULATED" for row in trade_rows) else None
        ),
        "performance_status": "CALCULATED" if any(row.get("status") == "SIMULATED" for row in trade_rows) else "NOT_CALCULATED_NO_EXECUTABLE_0915_SELECTIONS",
        "comparator_status": "NOT_RUN_REQUIRES_COMPLETE_80_ROW_EXTERNAL_INPUT",
        "checkpoint_rule": "received_at <= checkpoint; quote_time is audit-only",
        "checkpoints": list(CHECKPOINTS),
        "selected": {f"{day}_{checkpoint}": stocks for (day, checkpoint), stocks in selected.items()},
        "run_sources": run_sources,
        "config": config_dict(DecisionConfig()),
        "actual_orders": 0,
        "actual_fills": 0,
        "broker_order_calls": 0,
        "live_behavior_changed": False,
    }
    summary_path = output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest = {
        **summary,
        "artifacts": {path.name: _sha(path) for path in (validation_path, coverage_path, decisions_path, trades_path, summary_path)},
        "watchlist_sha256": _sha(watchlist_path),
    }
    (output_dir / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def _blocked_report(watchlist_path: Path, output_dir: Path) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "module_id": MODULE_ID,
        "status": "BLOCKED_INPUT",
        "reason": f"External V0.2 watchlist attachment is unavailable: {watchlist_path}",
        "expected_schema": ["date", "stock_id", "stock_name", "source_bias", "short_eligibility"],
        "expected_dates": list(TRADING_DATES),
        "expected_rows": 80,
        "actual_orders": 0,
        "actual_fills": 0,
        "broker_order_calls": 0,
        "live_behavior_changed": False,
    }
    (output_dir / "blocked_input.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline External Watchlist Decision V0.2 bridge")
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if not args.watchlist.exists():
        return _blocked_report(args.watchlist, args.output_dir)
    summary = audit_and_decide(watchlist_path=args.watchlist, archive_root=args.archive_root, output_dir=args.output_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
