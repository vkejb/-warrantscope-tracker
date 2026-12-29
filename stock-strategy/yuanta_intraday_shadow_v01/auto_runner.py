#!/usr/bin/env python3
"""Trading-day launchd entrypoint for read-only full-session collection."""

from __future__ import annotations

import csv
from datetime import datetime, time
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

from prospective_notifications_v01.keychain import load_into_environment
from prospective_notifications_v01.notifier import notify
from paper_shadow_v01.comparison import write_comparison
from paper_shadow_v01.dual_track import publish_dual_track
from paper_shadow_v01.runner import publish_paper_day

from .collector import DEFAULT_RUNTIME_DIR, DEFAULT_STAGE_A_RUNTIME, utc_now
from .collector_main import run
from .main import DEFAULT_VENDOR_DIR, _load_api
from .postprocess import process_run
from .yuanta_keychain import load_credentials
from stage_a_prospective_watchlist_v01.seal_store import latest_seal
from expanded_shadow_universe_v01.paper import publish_expanded_paper
from expanded_shadow_universe_v01.universe import load_or_build_universe
from dynamic_market_scanner_shadow_v01.scanner import publish_dynamic_scan
from dynamic_market_scanner_shadow_v01.prospective_v2 import publish_prospective_v2
from dynamic_market_scanner_shadow_v01.realtime_expanded_shadow import (
    RealtimeExpandedShadow,
)
from dynamic_market_scanner_shadow_v01.manual_review_notification import (
    deliver_manual_review,
)


TAIPEI = ZoneInfo("Asia/Taipei")
CALENDAR = Path(__file__).resolve().parents[1] / "shadow_daily_runner" / "runtime" / "trading_calendar.csv"
LOG = DEFAULT_RUNTIME_DIR / "automatic_runs.jsonl"
LOCK = DEFAULT_RUNTIME_DIR / ".automatic_runner.lock"


def _append(record: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush(); os.fsync(handle.fileno())


def _calendar() -> list[str]:
    with CALENDAR.open(encoding="utf-8", newline="") as handle:
        dates = [row["date"].replace("-", "") for row in csv.DictReader(handle)]
    if dates != sorted(set(dates)):
        raise RuntimeError("trading calendar is not sorted and unique")
    return dates


def _warning(day: str, reason: str) -> dict:
    message = "\n".join([f"【WarrantScope WARNING｜{day}】", "模組：Yuanta intraday shadow", f"原因：{reason}", "沒有下單；未建立假資料。"])
    try:
        try:
            load_into_environment()
            providers = ("TELEGRAM", "MACOS_LOCAL_NOTIFICATION")
        except Exception:
            providers = ("MACOS_LOCAL_NOTIFICATION",)
        return notify("YUANTA_INTRADAY_SHADOW", day, __import__("hashlib").sha256(reason.encode()).hexdigest(),
                      "WARNING", message, providers=providers)
    except Exception:
        return {"status": "FAILED_LOCAL_LOG_ONLY"}


def verify_scan(day):
    from prospective_shadow_v01.storage import _read_csv, SCAN_FIELDS
    path = Path(__file__).resolve().parents[1]/"prospective_shadow_v01/data/prospective_scan_log.csv"
    scans = [r for r in _read_csv(path, SCAN_FIELDS)
             if r["signal_date"] == day and r["scan_status"] == "COMPLETE"]
    seal = latest_seal(DEFAULT_STAGE_A_RUNTIME)
    if (len(scans) != 1 or not seal or seal["signal_date"] != day
            or seal["input_hash"] != scans[0]["input_manifest_hash"]):
        raise RuntimeError(f"Stage A / N input mismatch for {day}")


def _readiness(now: datetime) -> tuple[str, str]:
    dates = _calendar()
    today = now.strftime("%Y%m%d")
    if today not in dates:
        return "NON_TRADING_DAY", ""
    index = dates.index(today)
    if index == 0:
        raise RuntimeError("trading calendar has no prior session")
    if not time(8, 35) <= now.time() <= time(9, 0, 30):
        raise RuntimeError(f"automatic start outside 08:35-09:00:30: {now.time().isoformat(timespec='seconds')}")
    seal = latest_seal(DEFAULT_STAGE_A_RUNTIME)
    if seal is None:
        raise RuntimeError("Stage A seal is absent")
    expected = dates[index - 1]
    if seal.get("signal_date") != expected or len(seal.get("stocks", [])) != 30:
        raise RuntimeError(f"Stage A seal not ready: expected {expected}, got {seal.get('signal_date')}")
    return "READY", expected


def _require_market_context(manifest: dict, symbol: str = "0050") -> dict:
    counts = manifest.get("market_context_event_counts", {}).get(symbol, {})
    if int(counts.get("ticks", 0)) <= 0 or int(counts.get("books", 0)) <= 0:
        raise RuntimeError(
            f"permanent {symbol} subscription produced no complete tick/book evidence"
        )
    return {"ticks": int(counts["ticks"]), "books": int(counts["books"])}


def _callback_failure_context(manifest: dict) -> dict:
    """Return sanitized callback diagnostics safe for logs and notifications."""
    count = int(manifest.get("event_counts", {}).get("callback_errors", 0))
    if count <= 0:
        return {}
    raw_types = manifest.get("callback_error_types", {})
    error_types = {
        str(name): int(value)
        for name, value in raw_types.items()
        if isinstance(name, str) and isinstance(value, int) and value > 0
    } if isinstance(raw_types, dict) else {}
    artifacts = manifest.get("artifacts", {})
    artifact = "callback_errors.jsonl" if (
        isinstance(artifacts, dict) and "callback_errors.jsonl" in artifacts
    ) else None
    return {
        "failure_code": "CALLBACK_ERRORS_PRESENT",
        "run_id": manifest.get("run_id"),
        "callback_errors": count,
        "callback_error_types": dict(sorted(error_types.items())),
        "callback_error_artifact": artifact,
    }


def _require_clean_callbacks(manifest: dict) -> None:
    context = _callback_failure_context(manifest)
    if not context:
        return
    types = context["callback_error_types"] or {"UNKNOWN_LEGACY_ERROR": context["callback_errors"]}
    summary = ", ".join(f"{name}={count}" for name, count in types.items())
    raise RuntimeError(
        f"CALLBACK_ERRORS_PRESENT: count={context['callback_errors']}; types={summary}"
    )


def main() -> int:
    now = datetime.now(TAIPEI)
    day = now.strftime("%Y%m%d")
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+b") as lock:
        failure_context: dict = {}
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _append({"at": utc_now(), "date": day, "status": "ALREADY_RUNNING"})
            return 0
        try:
            try:
                readiness, signal_date = _readiness(now)
                if readiness == "READY":
                    verify_scan(signal_date)
            except Exception:
                failure_context["failure_code"] = "STAGE_A_PREFLIGHT_FAILED"
                raise
            if readiness == "NON_TRADING_DAY":
                _append({"at": utc_now(), "date": day, "status": readiness})
                return 0
            expanded_universe = None
            expanded_prepare_error = ""
            try:
                expanded_universe = load_or_build_universe(signal_date)
            except Exception as exc:
                # The expanded research stream must never take the proven Top30
                # collector down with it.  Failure is explicit and fail-closed
                # for expanded paper signals only.
                expanded_prepare_error = f"{type(exc).__name__}: {exc}"
                _append({
                    "at": utc_now(), "date": day, "signal_date": signal_date,
                    "status": "EXPANDED_UNIVERSE_DISABLED",
                    "reason": expanded_prepare_error,
                    "actual_orders": 0, "actual_fills": 0, "broker_order_calls": 0,
                })
            recording = None
            try:
                from .g4_disposition import snapshot
                from .g4_probe import Recording, InstrumentedShadow
                recording = Recording(snapshot(now.date()))
            except Exception as exc:
                print("G4 setup NOT_READY", type(exc).__name__)
            credentials = load_credentials()
            target = datetime.combine(now.date(), time(13, 35), tzinfo=TAIPEI)
            seconds = int((target - now).total_seconds())
            if not 60 <= seconds <= 18000:
                raise RuntimeError("invalid automatic full-session duration")
            caffeinate = subprocess.Popen(["/usr/bin/caffeinate", "-dimsu", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            holder: dict[str, str] = {}
            realtime_observer = (
                (InstrumentedShadow(recording, manual_review_callback=deliver_manual_review)
                 if recording is not None else RealtimeExpandedShadow(manual_review_callback=deliver_manual_review))
                if expanded_universe is not None else None
            )
            def progress(event: dict):
                if event.get("type") == "STREAM_GAP":
                    failure_context["failure_code"] = event["reason"]
                    _append({"date": day, "at": utc_now(), "status": "STREAM_GAP", **event})
                if event.get("type") == "FINAL":
                    holder["run_dir"] = event["run_dir"]
                    failure_context.update(run_id=event["manifest"]["run_id"],
                                           stream_health=event["manifest"].get("stream_health"))
            try:
                code = run(
                    _load_api(DEFAULT_VENDOR_DIR), seconds=seconds,
                    runtime_dir=DEFAULT_RUNTIME_DIR, credentials=credentials,
                    progress_callback=progress, compress=True,
                    expanded_universe=expanded_universe,
                    realtime_observer=realtime_observer, recovery_credentials=load_credentials,
                    recording=recording,
                )
            finally:
                credentials.clear()
                caffeinate.terminate()
            if code != 0 or "run_dir" not in holder:
                health = failure_context.get("stream_health") or {}
                raise RuntimeError(health.get("failure") or f"collector failed with code {code}")
            run_dir = Path(holder["run_dir"])
            run_manifest = json.loads(
                (run_dir / "run_manifest.json").read_text(encoding="utf-8")
            )
            failure_context.update(_callback_failure_context(run_manifest))
            if run_manifest.get("status") == "PARTIAL_SESSION":
                raise RuntimeError(f"PARTIAL_SESSION: collection gap in {run_dir.name}")
            _require_clean_callbacks(run_manifest)
            context_counts = _require_market_context(run_manifest)
            result = process_run(run_dir)
            session = result["session"]
            if session["coverage_status"] != "FULL_SESSION":
                raise RuntimeError(f"coverage failed: max_gap={session.get('max_market_event_gap_seconds')}")
            try:
                from .g4_audit import publish
                audit = publish(run_dir, session)
                _append(dict(at=utc_now(), date=day, status="G4_AUDIT", run_id=run_dir.name,
                             native=audit["native_status"], coverage=audit["field_coverage"]))
            except Exception as exc:
                print("G4 audit NOT_READY", type(exc).__name__)
            paper = publish_paper_day(run_dir, session)
            expanded_paper = None
            expanded_paper_error = ""
            dynamic_scan = None
            dynamic_scan_error = ""
            prospective_v2 = None
            prospective_v2_error = ""
            if expanded_universe is not None:
                try:
                    expanded_paper = publish_expanded_paper(run_dir, session)
                except Exception as exc:
                    expanded_paper_error = f"{type(exc).__name__}: {exc}"
                    _append({
                        "at": utc_now(), "date": day,
                        "signal_date": signal_date,
                        "status": "EXPANDED_PAPER_FAILED",
                        "reason": expanded_paper_error,
                        "actual_orders": 0, "actual_fills": 0,
                        "broker_order_calls": 0,
                    })
                if expanded_paper is not None:
                    try:
                        dynamic_scan = publish_dynamic_scan(expanded_paper)
                    except Exception as exc:
                        dynamic_scan_error = f"{type(exc).__name__}: {exc}"
                        _append({
                            "at": utc_now(), "date": day,
                            "signal_date": signal_date,
                            "status": "DYNAMIC_SCAN_FAILED",
                            "reason": dynamic_scan_error,
                            "actual_orders": 0, "actual_fills": 0,
                            "broker_order_calls": 0,
                        })
                    try:
                        prospective_v2 = publish_prospective_v2(run_dir, session)
                    except Exception as exc:
                        # Prospective research must never change collection,
                        # paper publication, or formal execution state.
                        prospective_v2_error = f"{type(exc).__name__}: {exc}"
                        _append({
                            "at": utc_now(), "date": day,
                            "signal_date": signal_date,
                            "status": "PROSPECTIVE_V2_FAILED",
                            "reason": prospective_v2_error,
                            "actual_orders": 0, "actual_fills": 0,
                            "broker_order_calls": 0,
                        })
            comparison = write_comparison()
            dual_track = publish_dual_track()
            _append({
                "at": utc_now(), "date": day, "signal_date": signal_date, "status": "COMPLETE",
                "run_id": session["source_run_id"], "analysis_hash": result["quality"]["analysis_hash"],
                "coverage": session["coverage_status"], "actual_orders": 0, "actual_fills": 0, "broker_order_calls": 0,
                "market_context_0050": context_counts,
                "expanded_universe_status": (
                    "ENABLED" if expanded_universe is not None else "DISABLED"
                ),
                "expanded_universe_count": (
                    len(expanded_universe[1]) if expanded_universe is not None else 0
                ),
                "expanded_universe_seal_hash": (
                    expanded_universe[0]["seal_hash"] if expanded_universe is not None else None
                ),
                "expanded_universe_error": expanded_prepare_error or None,
                "expanded_paper_error": expanded_paper_error or None,
                "dynamic_scan_error": dynamic_scan_error or None,
                "prospective_v2_error": prospective_v2_error or None,
                "prospective_v2_run_id": (
                    prospective_v2["prospective_run_id"]
                    if prospective_v2 is not None else None
                ),
                "realtime_expanded_shadow": (
                    run_manifest.get("artifacts", {}).get(
                        "realtime_expanded_shadow_summary.json"
                    )
                ),
                "prospective_v2_validation_status": (
                    prospective_v2["validation_status"]
                    if prospective_v2 is not None else None
                ),
                "dynamic_scan_run_id": (
                    dynamic_scan["scan_run_id"] if dynamic_scan is not None else None
                ),
                "dynamic_scan_selected_count": (
                    dynamic_scan["selected_signal_count"] if dynamic_scan is not None else 0
                ),
                "expanded_paper_run_id": (
                    expanded_paper["paper_run_id"] if expanded_paper is not None else None
                ),
                "expanded_paper_trade_count": (
                    expanded_paper["production_strategy_trade_count"]
                    if expanded_paper is not None else 0
                ),
                "expanded_paper_net_pnl": (
                    expanded_paper["production_strategy_net_pnl"]
                    if expanded_paper is not None else 0
                ),
                "paper_run_id": paper["paper_run_id"],
                "paper_publish_status": paper["publish_status"],
                "paper_status": paper["status"],
                "paper_trade_count": paper["paper_trade_count"],
                "paper_net_pnl": paper["net_pnl"],
                "paper_variant_results": paper.get("variant_results", {}),
                "paper_manifest_hash": paper["manifest_hash"],
                "paper_comparison_status": comparison["status"],
                "paper_comparison_verified_sessions": comparison["verified_session_count"],
                "paper_comparison_pairs": {
                    name: row["paired_trades"]
                    for name, row in comparison["paired_comparisons"].items()
                },
                "paper_comparison_hash": comparison["report_hash"],
                "paper_dual_track_pairs": dual_track["paired_trades"],
                "paper_dual_track_zero_pair_reason": dual_track[
                    "zero_pair_reason"
                ],
                "paper_dual_track_hash": dual_track["report_hash"],
                "paper_dual_track_output": dual_track["output_path"],
            })
            # The forward A/B study consumes this already sealed feed only.
            # It is non-blocking for the existing collector/paper run and has
            # no broker client, order adapter, or additional subscription.
            if expanded_universe is None:
                _append({"at": utc_now(), "date": day,
                         "status": "AB_FORWARD_UNAVAILABLE",
                         "reason": "EXPANDED_UNIVERSE_DISABLED",
                         "actual_orders": 0, "broker_order_calls": 0})
            else:
                try:
                    from dynamic_market_scanner_shadow_v01.v2_gate_exit_diagnostic.forward_shadow import (
                        publish_forward_day,
                    )
                    forward = publish_forward_day(run_dir, session)
                    _append({"at": utc_now(), "date": day,
                             "status": "AB_FORWARD_COMPLETE",
                             "run_id": session["source_run_id"],
                             "config_hash": forward["activation_config_hash"],
                             "a_net_twd": forward["a"]["net_twd"],
                             "b_net_twd": forward["b"]["net_twd"],
                             "actual_orders": 0, "broker_order_calls": 0})
                except Exception as exc:
                    _append({"at": utc_now(), "date": day,
                             "status": "AB_FORWARD_FAILED",
                             "reason": f"{type(exc).__name__}: {exc}",
                             "actual_orders": 0, "broker_order_calls": 0})
            return 0
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            record = {"at": utc_now(), "date": day, "status": "FAILED", "reason": reason, "actual_orders": 0, "actual_fills": 0, "broker_order_calls": 0}
            record.update(failure_context)
            _append(record)
            if (failure_context.get("stream_health") or {}).get("gaps"):
                reason = f"{failure_context.get('failure_code', 'STREAM_GAP')} / {reason}"
            delivery = _warning(day, reason)
            _append(dict(at=utc_now(), date=day, status="ALERT_RESULT", delivery=delivery,
                         failure_code=record.get("failure_code", "RUN_FAILED")))
            print(reason, file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
