from __future__ import annotations

import csv
from dataclasses import asdict, replace
from datetime import datetime, time
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback
from typing import Callable

from .config import CFG, RunnerConfig, STOCK_STRATEGY_DIR
from .io_utils import append_jsonl, atomic_write_json, process_lock, sha256_file, utc_timestamp
from .notifications import notification_status, safe_notify_attempt_result
from .pipeline import PreparedInputs, prepare_inputs, public_result, taipei_now


def _postseal_notifications(
    target: str,
    prepared: PreparedInputs | None,
    cfg: RunnerConfig,
    local: datetime,
    *,
    allow_same_day_recovery: bool = False,
) -> dict:
    """Side effects only after the N ledger has sealed; never alter N records."""
    from prospective_notifications_v01.notifier import (
        daily_message,
        notify,
        top30_market_summary_messages,
        warning_message,
    )
    from stage_a_prospective_watchlist_v01.seal_store import latest_seal
    activation_date = "20260916"

    if target < activation_date:
        return {"status": "PRE_ACTIVATION_LEGACY_MACOS_ONLY"}
    scan_rows = _read_csv(cfg.shadow_store_dir / "prospective_scan_log.csv")
    matches = [row for row in scan_rows
               if row.get("signal_date") == target and row.get("scan_status") == "COMPLETE"]
    if len(matches) > 1:
        raise RuntimeError("ambiguous sealed N scans for target date")
    scan = matches[0] if matches else None
    if scan is None:
        try:
            warning = notify("STAGE_A", target, "NO_N_SCAN", "WARNING", warning_message(target, "Stage A", "N_SCAN_NOT_SEALED"))
        except Exception:
            warning = {"status": "FAILED_LOCAL_LOG_ONLY"}
        return {"status": "N_SCAN_NOT_SEALED", "warning": warning}

    # A later scheduled attempt may observe a newly refreshed official archive
    # manifest even though both N and Stage A were already sealed from the same
    # earlier snapshot.  Validate and reuse that immutable Stage A seal before
    # considering the newly prepared inputs; never recompute or emit a false
    # input-mismatch warning for an already completed day.
    sealed = latest_seal(cfg.stage_a_runtime_dir)
    if sealed is not None and sealed.get("signal_date") == target:
        if sealed.get("input_hash") != scan.get("input_manifest_hash"):
            raise RuntimeError("existing Stage A seal input differs from sealed N input")
        stage = {
            "status": "ALREADY_SEALED",
            "signal_date": target,
            "seal_hash": sealed["seal_hash"],
            "input_hash": sealed["input_hash"],
            "count": len(sealed["stocks"]),
            "stocks": sealed["stocks"],
        }
    elif prepared is None or not prepared.ready:
        try:
            warning = notify("STAGE_A", target, scan["record_hash"], "WARNING", warning_message(target, "Stage A", "OFFICIAL_INPUT_NOT_READY"))
        except Exception:
            warning = {"status": "FAILED_LOCAL_LOG_ONLY"}
        return {"status": "STAGE_A_INPUT_NOT_READY", "warning": warning}
    else:
        try:
            stage_python = os.environ.get(
                "WARRANTSCOPE_STAGE_A_PYTHON",
                "/Users/linyunyan/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3",
            )
            if not Path(stage_python).is_file():
                raise RuntimeError("Stage A Python with frozen model dependencies is unavailable")
            stage_command = [
                stage_python, "-B", "-m", "stage_a_prospective_watchlist_v01.main",
                "seal-current", "--archives", *[str(path) for path in prepared.archives],
                "--trading-calendar", str(prepared.calendar_path),
                "--expected-input-hash", scan["input_manifest_hash"],
            ]
            if allow_same_day_recovery:
                stage_command.extend([
                    "--same-day-recovery",
                    "--recovery-reason", "SCHEDULED_LAUNCHER_FAILURE_RECOVERY",
                ])
            stage = _run_json(stage_command, cfg)
            if stage.get("input_hash") != scan["input_manifest_hash"]:
                raise RuntimeError("new Stage A seal does not match N input")
            if stage["signal_date"] != target:
                raise RuntimeError("Stage A seal date differs from N seal")
        except Exception as exc:
            # N seal remains authoritative.  The next scheduled attempt may retry
            # Stage A without rerunning or rewriting the sealed N scan.
            append_jsonl(cfg.logs_dir / "postseal_errors.jsonl", {"at": utc_timestamp(), "target_date": target, "module": "STAGE_A", "traceback": traceback.format_exc()})
            message = warning_message(target, "Stage A", type(exc).__name__, str(exc))
            try:
                warning = notify("STAGE_A", target, scan["record_hash"], "WARNING", message, providers=("TELEGRAM", "MACOS_LOCAL_NOTIFICATION"))
            except Exception:
                warning = {"status": "FAILED_LOCAL_LOG_ONLY"}
            return {"status": "STAGE_A_FAILED_N_REMAINS_SEALED", "error_type": type(exc).__name__, "warning": warning}
    stage_summary = {key: stage[key] for key in ("status", "signal_date", "seal_hash", "count")}
    live_data_sync = {"status": "DISABLED", "target_date": target, "targets": []}
    try:
        from .live_data_sync import sync_configured_live_data

        live_data_sync = sync_configured_live_data(
            STOCK_STRATEGY_DIR,
            cfg.runtime_dir,
            target,
        )
    except Exception as exc:
        append_jsonl(
            cfg.logs_dir / "postseal_errors.jsonl",
            {
                "at": utc_timestamp(),
                "target_date": target,
                "module": "LIVE_DATA_SYNC",
                "traceback": traceback.format_exc(),
            },
        )
        live_data_sync = {
            "status": "FAILED_AFTER_STAGE_A_SEAL",
            "target_date": target,
            "error_type": type(exc).__name__,
        }
    entry_state_result = {"status": "INPUT_NOT_READY"}
    outcome_result = {"status": "INPUT_NOT_READY"}
    market_summary_result = {"status": "INPUT_NOT_READY"}
    market_summary_payload = None
    if prepared is not None and prepared.ready:
        # Both ledgers are independent post-Stage-A-seal effects. An error must
        # never roll back or rewrite the N or Stage A signal seals.
        try:
            from stage_a_t1_extreme_upside_study_v01.seal import seal_entry_state
            entry_state_result = seal_entry_state(
                cfg.stage_a_runtime_dir / "seals" / f"{target}.json",
                list(prepared.archives), prepared.calendar_path, now=local,
            )
        except Exception as exc:
            append_jsonl(cfg.logs_dir / "postseal_errors.jsonl", {"at": utc_timestamp(), "target_date": target, "module": "STAGE_A_ENTRY_STATE", "traceback": traceback.format_exc()})
            entry_state_result = {"status": "FAILED_AFTER_STAGE_A_SEAL", "error_type": type(exc).__name__}
        try:
            from stage_a_t1_outcomes_v01.ledger import update as update_t1_outcomes
            outcome_result = update_t1_outcomes(
                cfg.active_inputs_path,
                cfg.audit_dir / f"official_eod_through_{target}.json",
                now=local,
            )
        except Exception as exc:
            append_jsonl(cfg.logs_dir / "postseal_errors.jsonl", {"at": utc_timestamp(), "target_date": target, "module": "STAGE_A_T1_OUTCOMES", "traceback": traceback.format_exc()})
            outcome_result = {"status": "FAILED_AFTER_STAGE_A_SEAL", "error_type": type(exc).__name__}
        try:
            from .top30_market_summary import build_top30_market_summary

            market_summary_payload = build_top30_market_summary(
                target,
                stage_seal_path=cfg.stage_a_runtime_dir / "seals" / f"{target}.json",
                archives=list(prepared.archives),
                calendar_path=prepared.calendar_path,
                yuanta_runs_root=(
                    STOCK_STRATEGY_DIR
                    / "yuanta_intraday_shadow_v01"
                    / "runtime"
                    / "runs"
                ),
                output_root=cfg.runtime_dir / "top30_market_summary",
            )
            market_summary_result = {
                "status": market_summary_payload["status"],
                "summary_hash": market_summary_payload["summary_hash"],
                "row_count": len(market_summary_payload["rows"]),
                "warnings": market_summary_payload["warnings"],
                "artifacts": market_summary_payload["artifacts"],
            }
        except Exception as exc:
            append_jsonl(
                cfg.logs_dir / "postseal_errors.jsonl",
                {
                    "at": utc_timestamp(),
                    "target_date": target,
                    "module": "TOP30_MARKET_SUMMARY",
                    "traceback": traceback.format_exc(),
                },
            )
            market_summary_result = {
                "status": "FAILED_AFTER_STAGE_A_SEAL",
                "error_type": type(exc).__name__,
            }
    try:
        compact_rows = [row for row in _read_csv(cfg.shadow_store_dir / "prospective_signals.csv") if row.get("signal_date") == target]
        entry_state_seal = None
        try:
            from prospective_notifications_v01.notifier import load_entry_state
            entry_state_seal = load_entry_state(target, stage["seal_hash"])
        except Exception as exc:
            append_jsonl(cfg.logs_dir / "postseal_errors.jsonl", {"at": utc_timestamp(), "target_date": target, "module": "ENTRY_STATE_NOTIFICATION", "traceback": traceback.format_exc()})
        message = daily_message(target, {**scan, "compact_candidates": compact_rows}, stage, entry_state_seal)
        notification = notify("WARRANTSCOPE_DAILY", target, f"{scan['record_hash']}:{stage['seal_hash']}", "SEALED_DAILY", message)
    except Exception as exc:
        append_jsonl(cfg.logs_dir / "postseal_errors.jsonl", {"at": utc_timestamp(), "target_date": target, "module": "NOTIFICATION", "traceback": traceback.format_exc()})
        notification = {"status": "FAILED_AFTER_SEAL", "error_type": type(exc).__name__}
    market_summary_notifications = []
    if market_summary_payload is not None:
        try:
            messages = top30_market_summary_messages(target, market_summary_payload)
            for index, market_message in enumerate(messages, 1):
                market_summary_notifications.append(
                    notify(
                        "WARRANTSCOPE_TOP30_MARKET_SUMMARY",
                        target,
                        f"{stage['seal_hash']}:{market_summary_payload['summary_hash']}:{index}",
                        f"SEALED_TOP30_MARKET_SUMMARY_{index}_OF_{len(messages)}",
                        market_message,
                    )
                )
        except Exception as exc:
            append_jsonl(
                cfg.logs_dir / "postseal_errors.jsonl",
                {
                    "at": utc_timestamp(),
                    "target_date": target,
                    "module": "TOP30_MARKET_SUMMARY_NOTIFICATION",
                    "traceback": traceback.format_exc(),
                },
            )
            market_summary_notifications = [
                {"status": "FAILED_AFTER_SUMMARY", "error_type": type(exc).__name__}
            ]
    return {
        "status": "SEALED",
        "stage_a": stage_summary,
        "live_data_sync": live_data_sync,
        "entry_state": entry_state_result,
        "t1_outcomes": outcome_result,
        "top30_market_summary": market_summary_result,
        "top30_market_summary_notifications": market_summary_notifications,
        "notification": notification,
    }


LEDGER_FILENAMES = (
    "prospective_signals.csv",
    "prospective_outcomes.csv",
    "prospective_scan_log.csv",
    "shadow_status.json",
)


def _read_json(path: Path, default: object) -> object:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _ledger_hashes(cfg: RunnerConfig) -> dict[str, str | None]:
    return {
        name: sha256_file(cfg.shadow_store_dir / name)
        if (cfg.shadow_store_dir / name).is_file()
        else None
        for name in LEDGER_FILENAMES
    }


def _record_attempt(cfg: RunnerConfig, payload: dict) -> None:
    append_jsonl(
        cfg.attempt_log_path,
        {
            "schema_version": "1",
            "recorded_at_utc": utc_timestamp(),
            **payload,
        },
    )


def _finish_attempt(result: dict, local: datetime, cfg: RunnerConfig) -> dict:
    _record_attempt(cfg, result)
    postseal = result.get("postseal", {})
    combined_delivery = isinstance(postseal, dict) and postseal.get("status") == "SEALED"
    finished = {
        **result,
        "notification": {"status": "COMBINED_POSTSEAL_DELIVERY"} if combined_delivery else safe_notify_attempt_result(result, local, cfg),
    }
    if result.get("status") == "READINESS_FAILED_NO_LEDGER_WRITE" and result.get("target_date", "") >= "20260916":
        try:
            from prospective_notifications_v01.notifier import notify, warning_message
            reason = result.get("readiness", {}).get("audit", {}).get("reason", "official input/readiness failed")
            finished["telegram_warning"] = notify(
                "N_PROSPECTIVE", result["target_date"],
                sha256_file(cfg.runner_state_path) if cfg.runner_state_path.is_file() else "NO_RUNNER_STATE",
                "WARNING", warning_message(result["target_date"], "N prospective", "READINESS_FAILED", str(reason)),
                providers=("TELEGRAM",),
            )
        except Exception:
            finished["telegram_warning"] = {"status": "FAILED_LOCAL_LOG_ONLY"}
    return finished


def _inside_attempt_window(local: datetime, cfg: RunnerConfig) -> bool:
    current = local.time().replace(tzinfo=None)
    return (
        time.fromisoformat(cfg.earliest_attempt_time)
        <= current
        <= time.fromisoformat(cfg.latest_attempt_time)
    )


def _inside_same_day_recovery_window(local: datetime, cfg: RunnerConfig) -> bool:
    """Allow explicit recovery only after today's final scheduled attempt."""

    current = local.time().replace(tzinfo=None)
    return time.fromisoformat(cfg.latest_attempt_time) < current <= time(23, 59, 59)


def _run_json(command: list[str], cfg: RunnerConfig) -> dict:
    environment = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "TZ": cfg.timezone,
    }
    completed = subprocess.run(
        command,
        cwd=STOCK_STRATEGY_DIR,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode:
        stderr = completed.stderr.strip()
        stdout = completed.stdout.strip()
        raise RuntimeError(
            f"command failed ({completed.returncode}): {stderr or stdout or command[0]}"
        )
    try:
        value = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("shadow command returned non-JSON output") from exc
    if not isinstance(value, dict):
        raise RuntimeError("shadow command returned a non-object result")
    return value


def _status_command(cfg: RunnerConfig) -> list[str]:
    return [
        sys.executable,
        "-B",
        "-m",
        "prospective_shadow_v01.main",
        "--store-dir",
        str(cfg.shadow_store_dir),
        "status",
    ]


def _run_daily_command(prepared: PreparedInputs, cfg: RunnerConfig) -> list[str]:
    return [
        sys.executable,
        "-B",
        "-m",
        "prospective_shadow_v01.main",
        "--store-dir",
        str(cfg.shadow_store_dir),
        "run-daily",
        "--archives",
        *[str(path) for path in prepared.archives],
        "--trading-calendar",
        str(prepared.calendar_path),
    ]


def _validate_shadow_result(target: str, result: dict, status_result: dict) -> dict:
    if result.get("signal_date") != target:
        raise RuntimeError("run-daily returned a different signal date")
    if result.get("actual_orders") != 0 or result.get("actual_fills") != 0:
        raise RuntimeError("run-daily safety counters are not zero")
    if "outcomes" not in result:
        raise RuntimeError("run-daily did not execute its built-in outcome updater")
    status = status_result.get("status")
    if not isinstance(status, dict):
        raise RuntimeError("shadow status payload is missing")
    for name in ("actual_orders", "actual_fills", "broker_connections"):
        if status.get(name) != 0:
            raise RuntimeError(f"shadow safety counter is not zero: {name}")
    if status.get("last_successful_signal_date") != target:
        raise RuntimeError("ledger status did not seal the requested target date")
    return status


def attempt(
    *,
    now: datetime | None = None,
    cfg: RunnerConfig = CFG,
    prepare: Callable[..., PreparedInputs] = prepare_inputs,
    allow_same_day_recovery: bool = False,
    recovery_reason: str | None = None,
) -> dict:
    local = taipei_now(now, cfg)
    target = local.strftime("%Y%m%d")
    scheduled_window = _inside_attempt_window(local, cfg)
    recovery_mode = (
        allow_same_day_recovery
        and recovery_reason == "SCHEDULED_LAUNCHER_FAILURE_RECOVERY"
        and _inside_same_day_recovery_window(local, cfg)
    )
    result: dict
    with process_lock(cfg.lock_path):
        state = _read_json(
            cfg.runner_state_path,
            {"schema_version": "1", "completed_targets": {}},
        )
        if not isinstance(state, dict) or not isinstance(state.get("completed_targets"), dict):
            raise RuntimeError("runner state is malformed")
        if target in state["completed_targets"]:
            result = {
                "status": "ALREADY_SUCCEEDED_NO_OP",
                "target_date": target,
                "completed": state["completed_targets"][target],
                "actual_orders": 0,
                "actual_fills": 0,
                "broker_connections": 0,
            }
            if target >= "20260916" and (scheduled_window or recovery_mode):
                try:
                    retry_inputs = prepare(now=now, cfg=cfg)
                    retry_inputs, input_pin = _pin_sealed_scan_inputs(
                        target, retry_inputs, cfg
                    )
                    if input_pin is not None:
                        result["sealed_input_pin"] = input_pin
                    result["postseal"] = _postseal_notifications(
                        target,
                        retry_inputs,
                        cfg,
                        local,
                        allow_same_day_recovery=recovery_mode,
                    )
                except Exception as exc:
                    result["postseal"] = {"status": "RETRY_NOT_READY", "error_type": type(exc).__name__}
                if result["postseal"].get("status") != "SEALED":
                    result["status"] = "STAGE_A_PENDING_N_SEALED"
            return _finish_attempt(result, local, cfg)
        if target < cfg.first_scheduled_target:
            result = {
                "status": "REFUSED_PRE_START",
                "target_date": target,
                "reason": "external runner cannot backfill 2026-09-07 or any earlier date",
                "actual_orders": 0,
                "actual_fills": 0,
                "broker_connections": 0,
            }
            return _finish_attempt(result, local, cfg)
        if not scheduled_window and not recovery_mode:
            result = {
                "status": "REFUSED_OUTSIDE_ATTEMPT_WINDOW",
                "target_date": target,
                "local_time": local.isoformat(),
                "allowed_window": [cfg.earliest_attempt_time, cfg.latest_attempt_time],
                "reason": "late launchd wakeups must not create retrospective seals",
                "actual_orders": 0,
                "actual_fills": 0,
                "broker_connections": 0,
            }
            return _finish_attempt(result, local, cfg)

        before = _ledger_hashes(cfg)
        prepared = prepare(now=now, cfg=cfg)
        if not prepared.trading_day:
            after = _ledger_hashes(cfg)
            if before != after:
                raise RuntimeError("prospective ledger changed during non-trading-day check")
            result = {
                "status": "NON_TRADING_DAY_NO_OP",
                "target_date": target,
                "readiness": public_result(prepared),
                "ledger_hashes": after,
                "actual_orders": 0,
                "actual_fills": 0,
                "broker_connections": 0,
            }
            return _finish_attempt(result, local, cfg)
        if not prepared.ready:
            after = _ledger_hashes(cfg)
            if before != after:
                raise RuntimeError("prospective ledger changed while readiness failed")
            result = {
                "status": "READINESS_FAILED_NO_LEDGER_WRITE",
                "target_date": target,
                "readiness": public_result(prepared),
                "ledger_hashes_before": before,
                "ledger_hashes_after": after,
                "actual_orders": 0,
                "actual_fills": 0,
                "broker_connections": 0,
            }
            return _finish_attempt(result, local, cfg)

        prepared, input_pin = _pin_sealed_scan_inputs(target, prepared, cfg)
        sealed_scans = [row for row in _read_csv(cfg.shadow_store_dir / "prospective_scan_log.csv")
                        if row.get("signal_date") == target and row.get("scan_status") == "COMPLETE"]
        outcome_error = None
        if not sealed_scans:
            try:
                daily_result = _run_json(_run_daily_command(prepared, cfg), cfg)
            except RuntimeError as exc:
                # run-daily can commit N before its independent outcome check fails.
                if "shared V2.1 cost model drifted" not in str(exc):
                    raise
                sealed_scans = [row for row in _read_csv(cfg.shadow_store_dir / "prospective_scan_log.csv")
                                if row.get("signal_date") == target and row.get("scan_status") == "COMPLETE"]
                if not sealed_scans:
                    raise
                prepared, input_pin = _pin_sealed_scan_inputs(target, prepared, cfg)
                outcome_error = "COST_CONTRACT_DRIFT_OUTCOMES_BLOCKED"
        if sealed_scans:
            # The N scan is immutable.  In particular, a later fee-model or
            # official-archive update must not rerun it merely to finish Stage A.
            status_result = _run_json(_status_command(cfg), cfg)
            ledger_status = status_result.get("status")
            if not isinstance(ledger_status, dict) or any(
                ledger_status.get(name) != 0
                for name in ("actual_orders", "actual_fills", "broker_connections")
            ):
                raise RuntimeError("sealed N ledger safety validation failed")
            result = {
                "status": "N_SEALED_STAGE_A_RECOVERY",
                "target_date": target,
                "sealed_scan_record_hash": sealed_scans[0]["record_hash"],
                "outcome_update_mode": "NOT_RERUN_IN_POSTSEAL_RECOVERY",
                "ledger_status": ledger_status,
                "actual_orders": 0, "actual_fills": 0, "broker_connections": 0,
            }
            if outcome_error:
                result["outcome_error"] = outcome_error
            if input_pin is not None:
                result["sealed_input_pin"] = input_pin
            result["postseal"] = _postseal_notifications(
                target, prepared, cfg, local,
                allow_same_day_recovery=recovery_mode,
            )
            if result["postseal"].get("status") != "SEALED":
                result["status"] = "STAGE_A_PENDING_N_SEALED"
            return _finish_attempt(result, local, cfg)
        # run-daily already calls update_outcomes_from_snapshot before it
        # validates the ledgers.  A second CLI call would be a redundant reload.
        status_result = _run_json(_status_command(cfg), cfg)
        verified_status = _validate_shadow_result(target, daily_result, status_result)
        completed = {
            "completed_at_utc": utc_timestamp(),
            "readiness_audit": str(prepared.audit_path),
            "input_manifest_hash": daily_result.get("input_manifest_hash"),
            "run_manifest": daily_result.get("run_manifest"),
            "scan": daily_result.get("scan"),
            "outcomes": daily_result.get("outcomes"),
            "signal_count": daily_result.get("signal_count"),
            "ledger_status": verified_status,
        }
        if recovery_mode:
            completed["same_day_recovery"] = {
                "reason": recovery_reason,
                "executed_at_local": local.isoformat(),
                "historical_date_override": False,
            }
        state["completed_targets"][target] = completed
        state.update(
            {
                "schema_version": "1",
                "updated_at_utc": utc_timestamp(),
                "last_successful_target": target,
                "execution_mode": "SHADOW_ONLY_NOT_SUBMITTED",
                "actual_orders": 0,
                "actual_fills": 0,
                "broker_connections": 0,
            }
        )
        atomic_write_json(cfg.runner_state_path, state)
        result = {
            "status": "SUCCESS",
            "target_date": target,
            "run_daily": daily_result,
            "ledger_status": verified_status,
            "outcome_update_mode": "BUILT_IN_TO_RUN_DAILY",
            "actual_orders": 0,
            "actual_fills": 0,
            "broker_connections": 0,
        }
        if input_pin is not None:
            result["sealed_input_pin"] = input_pin
        if recovery_mode:
            result["same_day_recovery"] = completed["same_day_recovery"]
        if target >= "20260916":
            result["postseal"] = _postseal_notifications(
                target,
                prepared,
                cfg,
                local,
                allow_same_day_recovery=recovery_mode,
            )
            if result["postseal"].get("status") != "SEALED":
                result["status"] = "STAGE_A_PENDING_N_SEALED"
        return _finish_attempt(result, local, cfg)


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _pin_sealed_scan_inputs(
    target: str, prepared: PreparedInputs, cfg: RunnerConfig
) -> tuple[PreparedInputs, dict | None]:
    """Reuse the exact immutable archive set when an official EOD ZIP was refreshed.

    A later fetch may improve the current official archive, but it must not
    change an already sealed N scan or the Stage A seal derived from it.
    """
    if not prepared.ready:
        return prepared, None
    scans = [row for row in _read_csv(cfg.shadow_store_dir / "prospective_scan_log.csv")
             if row.get("signal_date") == target and row.get("scan_status") == "COMPLETE"]
    if not scans:
        return prepared, None
    if len(scans) != 1:
        raise RuntimeError("ambiguous sealed N scans for target date")
    expected = scans[0]["input_manifest_hash"]

    from prospective_shadow_v01 import market_data_provider as provider
    # The frozen N provider has no public manifest-only method. Refuse reuse
    # on source drift, even when a previous serialization still happens to match.
    if sha256_file(Path(provider.__file__)) != "36a9e3df29a1f4d4225df8093f616f3de7d1061c44301d0d8b0a3b632dea90ee":
        raise RuntimeError("sealed N manifest contract changed")

    def manifest_hash(archives: tuple[Path, ...]) -> str:
        entries = provider.ExistingDailyDataProvider(
            list(archives), trading_calendar_path=prepared.calendar_path
        )._manifest()
        data = json.dumps([asdict(item) for item in entries], ensure_ascii=False,
                          sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(data).hexdigest()

    if target != prepared.target_date:
        raise RuntimeError("sealed N target mismatch")
    if all(p.is_file() for p in prepared.archives) and manifest_hash(prepared.archives) == expected:
        return prepared, None
    day = datetime.strptime(target, "%Y%m%d")
    iso_year, week, _ = day.isocalendar()
    prefix = f"weekly_{iso_year}_W{week:02d}_official_through_{target}_"
    positions = [i for i, path in enumerate(prepared.archives)
                 if path.name.startswith(prefix) and path.suffix == ".zip"]
    if len(positions) != 1:
        raise RuntimeError("sealed N input archive position is not unique")
    matches = []
    candidates = {}
    for directory in (cfg.clean_dir, cfg.runtime_dir / "retained_inputs"):
        for path in sorted(directory.glob(f"{prefix}*.zip")):
            if path.is_symlink() or not path.is_file():
                raise RuntimeError("unsafe sealed archive")
            if path.name in candidates and sha256_file(path) != sha256_file(candidates[path.name]):
                raise RuntimeError("retained archive conflict")
            candidates.setdefault(path.name, path)
    for candidate in candidates.values():
        archives = list(prepared.archives)
        archives[positions[0]] = candidate
        if manifest_hash(tuple(archives)) == expected:
            matches.append(tuple(archives))
    if len(matches) != 1:
        raise RuntimeError("sealed N input archive is unavailable or ambiguous")
    pinned = matches[0]
    return replace(prepared, archives=pinned), {
        "status": "PINNED_TO_SEALED_N_INPUT",
        "input_manifest_hash": expected,
        "archive": str(pinned[positions[0]]),
    }


def runner_status(cfg: RunnerConfig = CFG) -> dict:
    state = _read_json(cfg.runner_state_path, {"schema_version": "1", "completed_targets": {}})
    signals = _read_csv(cfg.shadow_store_dir / "prospective_signals.csv")
    outcomes = _read_csv(cfg.shadow_store_dir / "prospective_outcomes.csv")
    scans = _read_csv(cfg.shadow_store_dir / "prospective_scan_log.csv")
    latest_target = scans[-1]["signal_date"] if scans else None
    latest_scan = scans[-1] if scans else None
    candidates = [
        {
            key: row.get(key, "")
            for key in (
                "stock_id",
                "stock_name",
                "signal_close",
                "first_pivot_date",
                "first_pivot_price",
                "second_pivot_date",
                "second_pivot_price",
                "pivot_separation_sessions",
                "bottom_difference",
                "intervening_bounce",
                "confirmation_rebound",
                "confirmation_break_vs_prior_high",
                "signal_return_1",
                "signal_tr_vs_prior5",
                "post_vs_pre_pivot_range",
                "close_vs_sma20",
                "signal_volume_ratio_20",
                "average_volume_20",
            )
        }
        for row in signals
        if row.get("signal_date") == latest_target
    ]
    return {
        "runner_state": state,
        "latest_signal_date": latest_target,
        "latest_scan": latest_scan,
        "latest_n_compact_candidates": candidates,
        "prospective_signals_rows": len(signals),
        "prospective_outcomes_revision_rows": len(outcomes),
        "prospective_scan_log_rows": len(scans),
        "ledger_hashes": _ledger_hashes(cfg),
        "notification": notification_status(cfg),
        "execution_mode": "SHADOW_ONLY_NOT_SUBMITTED",
        "actual_orders": 0,
        "actual_fills": 0,
        "broker_connections": 0,
    }
