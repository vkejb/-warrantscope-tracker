from __future__ import annotations

import argparse
import fcntl
import json
import os
import time as clock
import zlib
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable
from uuid import uuid4
from zoneinfo import ZoneInfo

from .accumulate import accumulate
from .runner import (
    _filtered_events,
    _local,
    _parse_stamp,
    _select_run,
    _sha,
    audit_trading_day,
    load_and_validate_watchlist,
    run as run_forward,
)

TAIPEI = ZoneInfo("Asia/Taipei")
SOURCE_CHECK_DEADLINE = time(9, 0)
SOURCE_INPUT_DEADLINE = time(8, 55)
COLLECTOR_READY_DEADLINE = time(9, 4)
QUOTE_FRESHNESS_SECONDS = 120.0
REQUIRED_ARCHIVES = (
    "watchlist.json",
    "expanded_ticks.jsonl.gz",
    "expanded_books.jsonl.gz",
    "market_context_ticks.jsonl.gz",
)


def _write_json_once(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _attempt_dir(root: Path, session: str, now: datetime) -> Path:
    target = root / session / "attempts" / f"{now.strftime('%Y%m%dT%H%M%S.%f%z')}_{uuid4().hex[:8]}"
    target.mkdir(parents=True, exist_ok=False)
    return target


def _gzip_is_readable(path: Path) -> bool:
    try:
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        decoder.decompress(path.read_bytes())
        return True
    except (OSError, zlib.error):
        return False


def collector_readiness(archive_root: Path, session: str, rows: list[dict], as_of: datetime) -> dict:
    run_dir = _select_run(archive_root, session)
    if run_dir is None:
        return {"ready": False, "status": "CURRENT_SESSION_COLLECTOR_RUN_NOT_FOUND", "source_run_id": None}
    missing = [name for name in REQUIRED_ARCHIVES if not (run_dir / name).exists()]
    unreadable = [name for name in REQUIRED_ARCHIVES if name.endswith(".gz") and (run_dir / name).exists() and not _gzip_is_readable(run_dir / name)]
    callback_errors = 0
    callback_path = run_dir / "callback_errors.jsonl"
    if callback_path.exists():
        callback_errors = sum(bool(line.strip()) for line in callback_path.read_text().splitlines())

    wanted = {row["stock_id"] for row in rows}
    ticks = _filtered_events(run_dir / "expanded_ticks.jsonl.gz", wanted) if not missing and not unreadable else []
    books = _filtered_events(run_dir / "expanded_books.jsonl.gz", wanted) if not missing and not unreadable else []
    benchmark = _filtered_events(run_dir / "market_context_ticks.jsonl.gz", {"0050"}) if not missing and not unreadable else []
    latest_benchmark = None
    for row in benchmark:
        try:
            stamp = _parse_stamp(str(row.get("received_at", "")))
        except ValueError:
            continue
        if stamp <= as_of and (latest_benchmark is None or stamp > latest_benchmark):
            latest_benchmark = stamp
    benchmark_age = (as_of - latest_benchmark).total_seconds() if latest_benchmark else None
    ready = (
        not missing
        and not unreadable
        and callback_errors == 0
        and latest_benchmark is not None
        and 0 <= benchmark_age <= QUOTE_FRESHNESS_SECONDS
    )
    if missing:
        status = "REQUIRED_COLLECTOR_ARTIFACT_MISSING"
    elif unreadable:
        status = "COLLECTOR_ARCHIVE_NOT_READABLE"
    elif callback_errors:
        status = "COLLECTOR_CALLBACK_ERRORS_PRESENT"
    elif latest_benchmark is None:
        status = "CURRENT_0050_QUOTE_NOT_READABLE"
    elif benchmark_age < 0 or benchmark_age > QUOTE_FRESHNESS_SECONDS:
        status = "CURRENT_0050_QUOTE_STALE"
    else:
        status = "COLLECTOR_READY_PARTIAL_EXTERNAL_COVERAGE_ALLOWED"
    return {
        "ready": ready,
        "status": status,
        "source_run_id": run_dir.name,
        "missing_artifacts": missing,
        "unreadable_archives": unreadable,
        "callback_error_count": callback_errors,
        "latest_0050_received_at": latest_benchmark.isoformat() if latest_benchmark else None,
        "benchmark_age_seconds": benchmark_age,
        "external_tick_symbols_seen": sorted({str(row.get("stock_id")) for row in ticks}),
        "external_book_symbols_seen": sorted({str(row.get("stock_id")) for row in books}),
        "note": "Candidate gaps do not block the shadow runner; they remain MISSING_DATA and make the day ineligible.",
    }


def _claim_once(day_root: Path, value: dict) -> bool:
    path = day_root / "activation_claim.json"
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return True


def manage(
    args: argparse.Namespace,
    *,
    now_fn: Callable[[], datetime] = lambda: datetime.now(TAIPEI),
    sleep_fn: Callable[[float], None] = clock.sleep,
    readiness_fn: Callable[[Path, str, list[dict], datetime], dict] = collector_readiness,
    runner_fn: Callable[[argparse.Namespace], tuple[Path, dict]] = run_forward,
    accumulator_fn: Callable[[Path, Path], tuple[Path, dict]] = accumulate,
) -> tuple[Path, dict]:
    session = args.date.replace("-", "")
    started_at = now_fn()
    day_root = args.manager_runtime / session
    day_root.mkdir(parents=True, exist_ok=True)
    attempt = _attempt_dir(args.manager_runtime, session, started_at)
    events: list[dict] = []

    def event(state: str, **extra: object) -> None:
        events.append({"at": now_fn().isoformat(), "state": state, **extra})

    def finish(status: str, **extra: object) -> tuple[Path, dict]:
        result = {
            "status": status,
            "session": session,
            "started_at": started_at.isoformat(),
            "finished_at": now_fn().isoformat(),
            "watchlist_path": str(args.watchlist_root / f"watchlist_{session}.csv"),
            "previous_day_fallback_used": False,
            "safety": {"actual_orders": 0, "broker_connections_opened": 0, "spark_connections_opened": 0, "subscriptions_changed": 0},
            **extra,
        }
        _write_json_once(attempt / "events.json", events)
        _write_json_once(attempt / "manager_result.json", result)
        return attempt, result

    lock_path = day_root / ".manager.lock"
    with lock_path.open("a+", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        if (day_root / "activation_claim.json").exists():
            event("DUPLICATE_START_BLOCKED")
            return finish("DUPLICATE_START_BLOCKED", activation_claim=str(day_root / "activation_claim.json"))

        calendar = audit_trading_day(args.trading_calendar, session)
        if calendar["status"] != "PASS":
            event("NOT_TRADING_DAY", issues=calendar["issues"])
            return finish("NOT_TRADING_DAY", trading_day_audit=calendar)

        if started_at.date() != _local(session, "09:00:00").date() or started_at.time().replace(tzinfo=None) >= SOURCE_CHECK_DEADLINE:
            event("MANAGER_STARTED_AFTER_0900")
            return finish("MANAGER_STARTED_AFTER_0900")

        watchlist = args.watchlist_root / f"watchlist_{session}.csv"
        source_deadline = _local(session, "08:55:00")
        if not watchlist.exists() and now_fn() < source_deadline:
            event("WAITING_FOR_CURRENT_DAY_SOURCE", deadline=source_deadline.isoformat())
        while not watchlist.exists() and now_fn() < source_deadline:
            sleep_fn(min(args.poll_seconds, max(0.01, (source_deadline - now_fn()).total_seconds())))
        if not watchlist.exists():
            event("NO_SOURCE_POST")
            return finish("NO_SOURCE_POST")
        try:
            rows, validation = load_and_validate_watchlist(watchlist, session)
        except (OSError, ValueError) as exc:
            event("INVALID_SOURCE", error=str(exc))
            return finish("INVALID_SOURCE", error=str(exc))
        event("SOURCE_VALIDATED", input_sha256=_sha(watchlist), row_count=len(rows))

        deadline = _local(session, "09:04:00")
        last_readiness: dict = {}
        while now_fn() <= deadline:
            current = now_fn()
            if current >= _local(session, "09:00:00"):
                last_readiness = readiness_fn(args.archive_root, session, rows, current)
                event("COLLECTOR_PROBE", status=last_readiness.get("status"), ready=last_readiness.get("ready", False))
                if last_readiness.get("ready"):
                    break
            sleep_fn(min(args.poll_seconds, max(0.01, (deadline - current).total_seconds())))
        else:
            last_readiness = last_readiness or {"ready": False, "status": "NO_PROBE_COMPLETED"}
        if not last_readiness.get("ready"):
            event("COLLECTOR_NOT_READY_TIMEOUT", readiness=last_readiness)
            return finish("COLLECTOR_NOT_READY_TIMEOUT", collector_readiness=last_readiness)

        claim = {
            "session": session,
            "claimed_at": now_fn().isoformat(),
            "input_sha256": _sha(watchlist),
            "source_run_id": last_readiness.get("source_run_id"),
            "policy": "One activation claim per day; retained after runner failure to prevent rerun cherry-picking.",
        }
        if not _claim_once(day_root, claim):
            event("DUPLICATE_START_BLOCKED_RACE")
            return finish("DUPLICATE_START_BLOCKED", activation_claim=str(day_root / "activation_claim.json"))
        event("ACTIVATION_CLAIMED")

    runner_args = SimpleNamespace(
        date=session,
        watchlist=watchlist,
        archive_root=args.archive_root,
        output_root=args.forward_runtime,
        repo_root=args.repo_root,
        trading_calendar=args.trading_calendar,
        run_dir=None,
        archive_settle_seconds=args.archive_settle_seconds,
        allow_replay=False,
    )
    try:
        output_dir, summary = runner_fn(runner_args)
        event("FORWARD_RUNNER_COMPLETE", output_dir=str(output_dir))
    except Exception as exc:  # terminal evidence is more important than masking a runner failure
        event("FORWARD_RUNNER_FAILED", error=f"{type(exc).__name__}: {exc}")
        result = finish("FORWARD_RUNNER_FAILED", error=f"{type(exc).__name__}: {exc}", collector_readiness=last_readiness)
        _write_json_once(day_root / "activation_terminal.json", result[1])
        return result

    try:
        cumulative_dir, cumulative = accumulator_fn(args.forward_runtime, args.cumulative_runtime)
        event("CUMULATIVE_RECORD_COMPLETE", output_dir=str(cumulative_dir))
        status = "COMPLETE_FORWARD_AND_ACCUMULATION"
        extra = {"forward_output_dir": str(output_dir), "forward_summary": summary, "cumulative_output_dir": str(cumulative_dir), "cumulative_summary": cumulative}
    except Exception as exc:
        event("CUMULATIVE_RECORD_FAILED", error=f"{type(exc).__name__}: {exc}")
        status = "FORWARD_COMPLETE_ACCUMULATION_FAILED"
        extra = {"forward_output_dir": str(output_dir), "forward_summary": summary, "error": f"{type(exc).__name__}: {exc}"}
    result = finish(status, collector_readiness=last_readiness, **extra)
    _write_json_once(day_root / "activation_terminal.json", result[1])
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local Forward Shadow startup manager; no SPARK or broker connection")
    parser.add_argument("--date", required=True, help="YYYYMMDD")
    parser.add_argument("--watchlist-root", type=Path, required=True, help="Uses only watchlist_YYYYMMDD.csv")
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--forward-runtime", type=Path, required=True)
    parser.add_argument("--manager-runtime", type=Path, required=True)
    parser.add_argument("--cumulative-runtime", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--trading-calendar", type=Path, default=Path("shadow_daily_runner/runtime/trading_calendar.csv"))
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--archive-settle-seconds", type=float, default=5.0)
    return parser


def main() -> int:
    attempt, result = manage(build_parser().parse_args())
    print(json.dumps({"attempt_dir": str(attempt), **result}, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "COMPLETE_FORWARD_AND_ACCUMULATION" else 2


if __name__ == "__main__":
    raise SystemExit(main())
