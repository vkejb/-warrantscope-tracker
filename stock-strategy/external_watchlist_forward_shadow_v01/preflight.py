from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from external_watchlist_wait_for_entry_v01.analysis import EventSeries

from .runner import (
    _create_output,
    _local,
    _parse_stamp,
    _select_run,
    _sha,
    _subscription_inventory,
    audit_trading_day,
    load_and_validate_watchlist,
    load_run_events,
    _local_market_master,
)

TAIPEI = ZoneInfo("Asia/Taipei")


def _collector_audit(*, run_dir: Path | None, rows: list[dict], session: str, as_of: datetime,
                     phase: str, repo_root: Path) -> dict:
    if run_dir is None:
        return {
            "status": "FAIL", "source_run_id": None, "issues": ["COLLECTOR_RUN_NOT_FOUND"],
            "symbols": [{"stock_id": row["stock_id"], "stock_name": row["stock_name"], "status": "NO_COLLECTOR_RUN"} for row in rows],
        }
    required = ["watchlist.json", "expanded_ticks.jsonl.gz", "expanded_books.jsonl.gz", "market_context_ticks.jsonl.gz"]
    missing_files = [name for name in required if not (run_dir / name).exists()]
    callback_errors = 0
    if (run_dir / "callback_errors.jsonl").exists():
        callback_errors = sum(bool(line.strip()) for line in (run_dir / "callback_errors.jsonl").read_text().splitlines())
    inventory = _subscription_inventory(run_dir, rows, _local_market_master(repo_root, session))
    subscribed = {row["stock_id"] for row in rows} - {row["stock_id"] for row in inventory["missing"]}
    if phase == "input":
        symbols = [{
            "stock_id": row["stock_id"], "stock_name": row["stock_name"],
            "status": "SUBSCRIBED_NOT_YET_QUOTE_CHECKED" if row["stock_id"] in subscribed else "NOT_SUBSCRIBED",
            "tick_count": None, "book_count": None, "tick_age_seconds": None, "book_age_seconds": None,
        } for row in rows]
        benchmark = {"status": "NOT_CHECKED_BEFORE_OPEN"}
    else:
        wanted = {row["stock_id"] for row in rows}
        ticks_by, books_by, benchmark_rows = load_run_events(run_dir, wanted)
        symbols = []
        for row in rows:
            symbol = row["stock_id"]
            ticks = EventSeries(ticks_by.get(symbol, [])).through(as_of)
            books = EventSeries(books_by.get(symbol, []), books=True).through(as_of)
            tick_age = (as_of - ticks[-1][0]).total_seconds() if ticks else None
            book_age = (as_of - books[-1][0]).total_seconds() if books else None
            if symbol not in subscribed:
                status = "NOT_SUBSCRIBED"
            elif not ticks and not books:
                status = "NO_MARKET_DATA"
            elif not ticks:
                status = "INCOMPLETE_NO_TICKS"
            elif not books:
                status = "INCOMPLETE_NO_BOOKS"
            elif tick_age > 120 or book_age > 120:
                status = "INCOMPLETE_STALE_MARKET_DATA"
            else:
                status = "HAS_FRESH_MARKET_DATA"
            symbols.append({
                "stock_id": symbol, "stock_name": row["stock_name"], "status": status,
                "tick_count": len(ticks), "book_count": len(books),
                "tick_age_seconds": tick_age, "book_age_seconds": book_age,
            })
        benchmark_events = EventSeries(benchmark_rows).through(as_of)
        benchmark_age = (as_of - benchmark_events[-1][0]).total_seconds() if benchmark_events else None
        benchmark = {
            "status": "HAS_FRESH_MARKET_DATA" if benchmark_events and benchmark_age <= 120 else "MISSING_OR_STALE_0050",
            "tick_count": len(benchmark_events), "tick_age_seconds": benchmark_age,
        }
    issues = [f"MISSING_ARCHIVE_FILE_{name}" for name in missing_files]
    if callback_errors:
        issues.append("COLLECTOR_CALLBACK_ERRORS_PRESENT")
    if any(row["status"] == "NOT_SUBSCRIBED" for row in symbols):
        issues.append("EXTERNAL_SYMBOLS_NOT_SUBSCRIBED")
    if phase == "market-data":
        if benchmark["status"] != "HAS_FRESH_MARKET_DATA": issues.append("BENCHMARK_NOT_FRESH")
        if any(row["status"] != "HAS_FRESH_MARKET_DATA" for row in symbols): issues.append("EXTERNAL_POOL_MARKET_DATA_INCOMPLETE")
    return {
        "status": "PASS" if not issues else "FAIL", "source_run_id": run_dir.name,
        "checked_at": as_of.isoformat(), "phase": phase, "required_files_missing": missing_files,
        "callback_error_count": callback_errors, "subscription_inventory": inventory,
        "benchmark": benchmark, "symbols": symbols, "issues": issues,
    }


def run_preflight(args: argparse.Namespace) -> tuple[Path, dict]:
    session = args.date.replace("-", "")
    as_of = _parse_stamp(args.as_of) if args.as_of else datetime.now(TAIPEI)
    calendar = audit_trading_day(args.trading_calendar, session)
    raw_hash = _sha(args.watchlist) if args.watchlist.exists() else hashlib.sha256(b"MISSING_INPUT").hexdigest()
    output_dir = _create_output(args.output_root, session, raw_hash, now=as_of)
    watchlist_error = None
    try:
        rows, validation = load_and_validate_watchlist(args.watchlist, session, allow_late_input=args.allow_replay)
    except (FileNotFoundError, ValueError) as exc:
        rows, validation, watchlist_error = [], {"status": "FAIL", "errors": [str(exc)]}, str(exc)
    import_issues = []
    if rows:
        latest_source = max(_parse_stamp(row["source_received_at"]) for row in rows)
        file_modified = datetime.fromtimestamp(args.watchlist.stat().st_mtime, TAIPEI)
        if latest_source > _local(session, "08:55:00"): import_issues.append("SOURCE_RECEIVED_AFTER_0855")
        if not args.allow_replay and file_modified > _local(session, "09:05:00"): import_issues.append("WATCHLIST_FILE_IMPORTED_AFTER_0905")
        if not args.allow_replay and as_of > _local(session, "09:05:00") and args.phase == "input": import_issues.append("INPUT_PREFLIGHT_RUN_AFTER_0905")
    else:
        latest_source, file_modified = None, None
        import_issues.append("WATCHLIST_UNAVAILABLE_FOR_IMPORT_AUDIT")
    run_dir = _select_run(args.archive_root, session, args.run_dir) if rows else None
    collector = _collector_audit(run_dir=run_dir, rows=rows, session=session, as_of=as_of, phase=args.phase, repo_root=args.repo_root)
    failures = []
    if calendar["status"] != "PASS": failures.extend(calendar["issues"])
    if validation["status"] != "PASS": failures.append("WATCHLIST_VALIDATION_FAILED")
    failures.extend(import_issues)
    if collector["status"] != "PASS": failures.extend(collector["issues"])
    result = {
        "status": "READY" if not failures else "NOT_READY", "mode": "REPLAY_VALIDATION" if args.allow_replay else "FORWARD_PREFLIGHT",
        "phase": args.phase, "session": session, "checked_at": as_of.isoformat(),
        "trading_day": calendar, "watchlist_validation": validation,
        "import_audit": {
            "status": "PASS" if not import_issues else "FAIL", "latest_source_received_at": latest_source.isoformat() if latest_source else None,
            "watchlist_file_modified_at": file_modified.isoformat() if file_modified else None, "issues": import_issues,
        },
        "collector": collector, "failure_reasons": list(dict.fromkeys(failures)),
        "safety": {"actual_orders": 0, "broker_connections_opened": 0, "spark_connections_opened": 0, "subscriptions_changed": 0},
    }
    (output_dir / "preflight_report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        f"# Forward Shadow盤前檢查 {session}", "", f"- 狀態：`{result['status']}`", f"- 階段：`{args.phase}`",
        f"- 交易日：`{calendar['status']}`", f"- 名單：`{validation['status']}`", f"- 匯入：`{result['import_audit']['status']}`",
        f"- Collector：`{collector['status']}`", f"- 失敗原因：{' | '.join(result['failure_reasons']) or '無'}", "", "## 逐檔行情", "",
    ]
    for item in collector.get("symbols", []):
        lines.append(f"- {item['stock_id']} {item.get('stock_name', '')}：`{item['status']}`")
    (output_dir / "preflight_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = {
        "status": result["status"], "session": session, "phase": args.phase, "input_sha256": raw_hash,
        "artifacts": {name: _sha(output_dir / name) for name in ("preflight_report.json", "preflight_report.md")},
        "safety": result["safety"], "watchlist_error": watchlist_error,
    }
    (output_dir / "preflight_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return output_dir, result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local-only preflight for existing collector archives")
    parser.add_argument("--date", required=True)
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--phase", choices=("input", "market-data"), required=True)
    parser.add_argument("--as-of", help="ISO timestamp with timezone; defaults to now")
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--trading-calendar", type=Path, default=Path("shadow_daily_runner/runtime/trading_calendar.csv"))
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--allow-replay", action="store_true")
    return parser


def main() -> int:
    output, result = run_preflight(build_parser().parse_args())
    print(json.dumps({"output_dir": str(output), **result}, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "READY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
