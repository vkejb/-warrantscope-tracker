from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import time as clock
import zlib
from collections import Counter
from dataclasses import asdict
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from external_watchlist_decision_v02.backtest import CostModel, simulate_0915_to_1030
from external_watchlist_decision_v02.decision_engine import DecisionConfig, evaluate_checkpoint
from external_watchlist_wait_for_entry_v01.analysis import (
    EventSeries,
    WaitForEntryConfig,
    _metrics,
    _track_signal,
)

from . import MODULE_VERSION

TAIPEI = ZoneInfo("Asia/Taipei")
CHECKPOINTS = ("09:05:00", "09:10:00", "09:15:00")
INPUT_DEADLINE = time(8, 55)
FINAL_TIME = time(10, 30)
ALLOWED_SHORT = {"ELIGIBLE", "INELIGIBLE", "UNKNOWN"}


def _sha_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha(path: Path) -> str:
    return _sha_bytes(path.read_bytes())


def _hash_json(value: object) -> str:
    return _sha_bytes(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode())


def _local(session: str, value: str) -> datetime:
    return datetime.combine(datetime.strptime(session, "%Y%m%d").date(), time.fromisoformat(value), TAIPEI)


def _parse_stamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("source_received_at must include timezone offset")
    return parsed.astimezone(TAIPEI)


def load_and_validate_watchlist(path: Path, session: str, *, allow_late_input: bool = False) -> tuple[list[dict], dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        raw = list(csv.DictReader(handle))
    required = {"date", "symbol", "source_label", "source_received_at"}
    fields = set(raw[0]) if raw else set()
    missing_fields = sorted(required - fields)
    errors: list[str] = []
    if missing_fields:
        errors.append("MISSING_COLUMNS:" + ",".join(missing_fields))
    rows: list[dict] = []
    for index, item in enumerate(raw, start=2):
        row_session = str(item.get("date", "")).replace("-", "").strip()
        symbol = str(item.get("symbol", "")).strip()
        source_label = str(item.get("source_label", "")).strip()
        received_text = str(item.get("source_received_at", "")).strip()
        short = str(item.get("short_eligibility", "UNKNOWN")).strip().upper() or "UNKNOWN"
        if row_session != session:
            errors.append(f"ROW_{index}_DATE_MISMATCH")
        if len(symbol) != 4 or not symbol.isdigit():
            errors.append(f"ROW_{index}_INVALID_SYMBOL")
        if not source_label:
            errors.append(f"ROW_{index}_MISSING_SOURCE_LABEL")
        try:
            received = _parse_stamp(received_text)
            if received.date() != _local(session, "09:00:00").date():
                errors.append(f"ROW_{index}_SOURCE_DATE_MISMATCH")
            if received.time().replace(tzinfo=None) > INPUT_DEADLINE and not allow_late_input:
                errors.append(f"ROW_{index}_SOURCE_AFTER_0855")
        except ValueError:
            received = None
            errors.append(f"ROW_{index}_INVALID_SOURCE_RECEIVED_AT")
        if short not in ALLOWED_SHORT:
            errors.append(f"ROW_{index}_INVALID_SHORT_ELIGIBILITY")
        rows.append({
            "date": row_session,
            "stock_id": symbol,
            "stock_name": str(item.get("name", "")).strip(),
            "source_label": source_label,
            "source_received_at": received.isoformat() if received else received_text,
            "short_eligibility": short,
        })
    symbols = [row["stock_id"] for row in rows]
    if len(rows) != 10:
        errors.append(f"ROW_COUNT_{len(rows)}_NOT_10")
    if len(set(symbols)) != len(symbols):
        errors.append("DUPLICATE_SYMBOL")
    validation = {
        "status": "PASS" if not errors else "FAIL",
        "session": session,
        "row_count": len(rows),
        "unique_symbol_count": len(set(symbols)),
        "source_received_min": min((row["source_received_at"] for row in rows), default=""),
        "source_received_max": max((row["source_received_at"] for row in rows), default=""),
        "errors": errors,
    }
    if errors:
        raise ValueError(json.dumps(validation, ensure_ascii=False, sort_keys=True))
    return rows, validation


def _select_run(archive_root: Path, session: str, run_dir: Path | None = None) -> Path | None:
    if run_dir is not None:
        if not run_dir.is_dir() or not run_dir.name.startswith(session + "T"):
            raise ValueError("explicit run directory does not match session")
        return run_dir
    candidates = sorted((archive_root / "runs").glob(f"{session}T*"), key=lambda value: value.name)
    return candidates[-1] if candidates else None


def _filtered_events(path: Path, wanted: set[str]) -> list[dict]:
    """Read flushed gzip content but JSON-decode only wanted symbols.

    Expanded archives contain hundreds of symbols.  Decoding every JSON row at
    each checkpoint caused unacceptable decision lag.  Byte-line filtering is
    safe because the collector emits one complete JSON object per line; every
    accepted row is still parsed and validated before use.
    """
    if not path.exists():
        return []
    try:
        raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(path.read_bytes())
    except (OSError, zlib.error):
        return []
    output = []
    for line in raw.splitlines():
        marker = b'"stock_id": "'
        start = line.find(marker)
        if start >= 0:
            symbol = line[start + len(marker): start + len(marker) + 4].decode("ascii", "ignore")
        else:
            marker = b'"stock_id":"'
            start = line.find(marker)
            symbol = line[start + len(marker): start + len(marker) + 4].decode("ascii", "ignore") if start >= 0 else ""
        if symbol not in wanted:
            continue
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if str(row.get("stock_id")) in wanted:
            output.append(row)
    return output


def _all_events(run_dir: Path, names: tuple[str, ...], wanted: set[str]) -> list[dict]:
    rows: list[dict] = []
    seen: set[tuple] = set()
    for name in names:
        for row in _filtered_events(run_dir / name, wanted):
            key = (row.get("stock_id"), row.get("received_at"), row.get("serial_no"), row.get("event_type"), name)
            if key not in seen:
                rows.append(row)
                seen.add(key)
    return rows


def load_run_events(run_dir: Path, wanted: set[str]) -> tuple[dict[str, list[dict]], dict[str, list[dict]], list[dict]]:
    ticks = _all_events(run_dir, ("ticks.jsonl.gz", "expanded_ticks.jsonl.gz"), wanted)
    books = _all_events(run_dir, ("books.jsonl.gz", "expanded_books.jsonl.gz"), wanted)
    benchmark = _filtered_events(run_dir / "market_context_ticks.jsonl.gz", {"0050"})
    return (
        {symbol: [row for row in ticks if str(row.get("stock_id")) == symbol] for symbol in wanted},
        {symbol: [row for row in books if str(row.get("stock_id")) == symbol] for symbol in wanted},
        benchmark,
    )


def evaluate_snapshot(session: str, checkpoint_value: str, rows: list[dict], run_dir: Path | None) -> dict:
    checkpoint = _local(session, checkpoint_value)
    if run_dir is None:
        decisions = [{
            "stock_id": row["stock_id"], "checkpoint": checkpoint.isoformat(), "decision": "MISSING_DATA",
            "candidate_direction": "NONE", "executable": False, "short_eligibility": row["short_eligibility"],
            "quality_score": None, "features": {}, "reasons": ["TODAY_RUN_NOT_FOUND"],
        } for row in rows]
    else:
        wanted = {row["stock_id"] for row in rows}
        ticks_by, books_by, benchmark = load_run_events(run_dir, wanted)
        decisions = [evaluate_checkpoint(
            stock_id=row["stock_id"], checkpoint=checkpoint,
            stock_ticks=ticks_by[row["stock_id"]], stock_books=books_by[row["stock_id"]],
            benchmark_ticks=benchmark, short_eligibility=row["short_eligibility"],
        ) for row in rows]
    names = {row["stock_id"]: row["stock_name"] for row in rows}
    for decision in decisions:
        decision["date"] = session
        decision["stock_name"] = names.get(decision["stock_id"], "")
    eligible = sorted((row for row in decisions if row["executable"]), key=lambda row: row["quality_score"], reverse=True)
    selected = {row["stock_id"] for row in eligible[:3]}
    for row in decisions:
        row["priority_selected"] = row["stock_id"] in selected
    evaluated_at = datetime.now(TAIPEI)
    return {
        "checkpoint": checkpoint_value, "checkpoint_at": checkpoint.isoformat(), "evaluated_at": evaluated_at.isoformat(),
        "evaluation_lag_seconds": (evaluated_at - checkpoint).total_seconds(),
        "source_run_id": run_dir.name if run_dir else None, "decisions": decisions, "selected": sorted(selected),
        "actual_orders": 0, "actual_fills": 0, "broker_order_calls": 0,
    }


def _direction_score(decision: dict, config: DecisionConfig) -> float:
    f = decision.get("features", {})
    if not f:
        return 0.0
    long_score = sum((
        f["relative_strength"] >= config.min_relative_strength,
        f["vwap_edge"] >= config.min_vwap_edge,
        f["momentum_3m"] >= config.min_momentum,
        f["opening_range_position"] >= config.min_opening_position_long,
        f["benchmark_return"] >= 0,
    ))
    short_score = sum((
        f["relative_strength"] <= -config.min_relative_strength,
        f["vwap_edge"] <= -config.min_vwap_edge,
        f["momentum_3m"] <= -config.min_momentum,
        f["opening_range_position"] <= config.max_opening_position_short,
        f["benchmark_return"] <= 0,
    ))
    return float(max(long_score, short_score))


def _wait_signals(session: str, snapshots: list[dict], config: WaitForEntryConfig) -> list[dict]:
    # One signal per stock/day. Latest checkpoint wins; this prevents three
    # checkpoints from inflating candidate-level performance.
    chosen: dict[str, dict] = {}
    baseline = DecisionConfig()
    for snapshot in snapshots:
        for row in snapshot["decisions"]:
            score = _direction_score(row, baseline)
            if row["candidate_direction"] not in {"LONG", "SHORT"} or score < config.min_direction_score:
                continue
            chosen[row["stock_id"]] = {
                "date": session, "stock_id": row["stock_id"], "stock_name": row.get("stock_name", ""),
                "source_checkpoint": row["checkpoint"], "checkpoint": _local(session, "09:15:00").isoformat(),
                "baseline_decision": row["decision"], "baseline_reasons": "|".join(row["reasons"]),
                "candidate_direction": row["candidate_direction"], "direction_score": score,
                "short_eligibility": row["short_eligibility"],
            }
    return [chosen[key] for key in sorted(chosen)]


def _coverage(rows: list[dict], ticks_by: dict[str, list[dict]], books_by: dict[str, list[dict]], benchmark: list[dict], session: str) -> list[dict]:
    start, end = _local(session, "09:00:00"), _local(session, "10:30:00")
    output = []
    for row in rows:
        ticks = EventSeries(ticks_by.get(row["stock_id"], []))
        books = EventSeries(books_by.get(row["stock_id"], []), books=True)
        in_ticks, in_books = ticks.between(start, end), books.between(start, end)
        output.append({
            "date": session, "stock_id": row["stock_id"], "stock_name": row["stock_name"],
            "tick_count_0900_1030": len(in_ticks), "book_count_0900_1030": len(in_books),
            "first_tick_received_at": in_ticks[0][0].isoformat() if in_ticks else "",
            "last_tick_received_at": in_ticks[-1][0].isoformat() if in_ticks else "",
            "first_book_received_at": in_books[0][0].isoformat() if in_books else "",
            "last_book_received_at": in_books[-1][0].isoformat() if in_books else "",
            "status": "COMPLETE_WINDOW_EVIDENCE" if in_ticks and in_books and in_ticks[-1][0] >= end - timedelta(seconds=120) and in_books[-1][0] >= end - timedelta(seconds=120) else "MISSING_DATA",
            "benchmark_present": bool(benchmark),
        })
    return output


def _local_market_master(repo_root: Path, session: str) -> dict[str, dict]:
    raw_root = repo_root / "stock-strategy" / "shadow_daily_runner" / "runtime" / "raw"
    result: dict[str, dict] = {}
    for market, prefix in (("TWSE", "twse_eod_"), ("TPEX", "tpex_eod_")):
        folders = sorted((path for path in raw_root.glob(prefix + "*") if path.name.rsplit("_", 1)[-1] < session), reverse=True)
        for folder in folders:
            files = [path for path in folder.iterdir() if path.is_file() and not path.name.endswith(".metadata.json")]
            if not files:
                continue
            found_any = False
            for path in files:
                if market == "TWSE" and path.suffix == ".json":
                    try:
                        payload = json.loads(path.read_text())
                    except (OSError, json.JSONDecodeError):
                        continue
                    for table in payload.get("tables", []):
                        for row in table.get("data", []):
                            symbol = str(row[0]).strip() if row else ""
                            if len(symbol) == 4 and symbol.isdigit():
                                result[symbol] = {"market": market, "stock_name": str(row[1]).strip() if len(row) > 1 else ""}
                                found_any = True
                elif market == "TPEX" and path.suffix == ".csv":
                    data = path.read_bytes()
                    text = None
                    for encoding in ("utf-8-sig", "cp950", "big5"):
                        try:
                            text = data.decode(encoding)
                            break
                        except UnicodeDecodeError:
                            continue
                    if text is None:
                        continue
                    for row in csv.reader(text.splitlines()):
                        symbol = str(row[0]).strip().strip('"') if row else ""
                        if len(symbol) == 4 and symbol.isdigit():
                            result[symbol] = {"market": market, "stock_name": str(row[1]).strip() if len(row) > 1 else ""}
                            found_any = True
            if found_any:
                break
    return result


def _pools(run_dir: Path | None) -> dict[str, list[dict]]:
    if run_dir is None or not (run_dir / "watchlist.json").exists():
        return {"STAGE_A_TOP30": [], "ACTIVE_TURNOVER_TOP30": []}
    payload = json.loads((run_dir / "watchlist.json").read_text())
    stage = payload.get("stocks", [])[:30]
    active = payload.get("expanded_shadow_universe", {}).get("stocks", [])[:30]
    return {"STAGE_A_TOP30": stage, "ACTIVE_TURNOVER_TOP30": active}


def _subscription_inventory(run_dir: Path | None, rows: list[dict], market_master: dict[str, dict]) -> dict:
    if run_dir is None or not (run_dir / "watchlist.json").exists():
        subscribed: dict[str, dict] = {}
    else:
        payload = json.loads((run_dir / "watchlist.json").read_text())
        subscribed = {}
        def walk(value: object) -> None:
            if isinstance(value, dict):
                symbol = str(value.get("stock_id", ""))
                if len(symbol) == 4 and symbol.isdigit():
                    subscribed[symbol] = {"market": value.get("market", "UNKNOWN"), "stock_name": value.get("stock_name", "")}
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)
        walk(payload)
    requested = {row["stock_id"] for row in rows}
    missing = sorted(requested - set(subscribed))
    return {
        "source_run_id": run_dir.name if run_dir else None,
        "verifiable_subscribed_symbol_count": len(subscribed),
        "external_present_count": len(requested & set(subscribed)),
        "external_missing_count": len(missing),
        "missing": [{"stock_id": symbol, "market": market_master.get(symbol, {}).get("market", "UNKNOWN"), "stock_name": market_master.get(symbol, {}).get("stock_name", ""), "reason": "NOT_IN_EXISTING_WATCHLIST_SEAL"} for symbol in missing],
        "per_call_vendor_limit_verified_from_code": 200,
        "account_total_capacity": "UNVERIFIED_REQUIRES_BROKER_ACCOUNT_EVIDENCE",
        "projected_additional_symbols": len(missing),
        "formal_subscription_changed": False,
    }


def _write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    columns = list(dict.fromkeys(key for row in rows for key in row)) or fields
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _git_head(repo: Path) -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "UNKNOWN"


def _create_output(output_root: Path, session: str, input_sha: str, *, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now(TAIPEI)).strftime("%Y%m%dT%H%M%S%z")
    target = output_root / session / f"{stamp}_{input_sha[:8]}"
    target.mkdir(parents=True, exist_ok=False)
    return target


def finalize(*, session: str, rows: list[dict], validation: dict, snapshots: list[dict], run_dir: Path | None,
             output_dir: Path, input_path: Path, repo_root: Path, mode: str) -> dict:
    external_wanted = {row["stock_id"] for row in rows}
    pools = _pools(run_dir)
    pool_rows = {
        name: [{"stock_id": str(item.get("stock_id")), "stock_name": str(item.get("stock_name", ""))} for item in members]
        for name, members in pools.items()
    }
    # The daily close path must remain lightweight and must not decode every
    # quote for 60 comparator names.  Pool membership and common-scope readiness
    # are sealed here; a performance comparison is released only by a separate
    # offline common-window audit.
    wanted = external_wanted
    if run_dir:
        ticks_by, books_by, benchmark = load_run_events(run_dir, wanted)
    else:
        ticks_by, books_by, benchmark = ({symbol: [] for symbol in wanted}, {symbol: [] for symbol in wanted}, [])
    wait_config, costs = WaitForEntryConfig(), CostModel()
    signals = _wait_signals(session, snapshots, wait_config)
    wait_results = [_track_signal(
        signal, ticks=EventSeries(ticks_by.get(signal["stock_id"], [])),
        books=EventSeries(books_by.get(signal["stock_id"], []), books=True),
        benchmark=EventSeries(benchmark), costs=costs, config=wait_config,
    ) for signal in signals]
    baseline_trades = []
    final_decisions = snapshots[-1]["decisions"] if snapshots else []
    for row in final_decisions:
        if not row["executable"]:
            continue
        trade = simulate_0915_to_1030(
            side=row["candidate_direction"], checkpoint=_local(session, "09:15:00"),
            books=books_by.get(row["stock_id"], []), costs=costs,
        )
        baseline_trades.append({"date": session, "stock_id": row["stock_id"], "stock_name": row.get("stock_name", ""), **trade})
    coverage = _coverage(rows, ticks_by, books_by, benchmark, session)
    comparator_rows = []
    for pool_name, members in pool_rows.items():
        comparator_rows.append({
            "pool": pool_name, "candidate_count": len(members),
            "complete_window_count": "NOT_AUDITED_IN_DAILY_CLOSE_PATH",
            "overlap_with_external": len({row["stock_id"] for row in members} & external_wanted),
            "comparison_scope": "MEMBERSHIP_ONLY_REQUIRES_SEPARATE_COMMON_RECEIVED_WINDOW_AUDIT",
        })
    wait_trades = [row for row in wait_results if row.get("trade_status") == "SIMULATED"]
    baseline_valid = [row for row in baseline_trades if row.get("status") == "SIMULATED"]
    direction_rows = [row for snap in snapshots for row in snap["decisions"]]
    duplicate_keys = Counter((row["stock_id"], row["checkpoint"]) for row in direction_rows)
    quality = {
        "daily_watchlist_complete": validation["status"] == "PASS",
        "complete_window_candidate_count": sum(row["status"] == "COMPLETE_WINDOW_EVIDENCE" for row in coverage),
        "checkpoint_lags_seconds": ({snap["checkpoint"]: snap["evaluation_lag_seconds"] for snap in snapshots} if mode == "FORWARD" else "NOT_APPLICABLE_REPLAY"),
        "duplicate_checkpoint_decisions": sum(value > 1 for value in duplicate_keys.values()),
        "wait_candidate_signals": len(signals), "wait_duplicate_candidate_trades": max(0, len(wait_trades) - len({row["stock_id"] for row in wait_trades})),
        "unknown_short_eligibility_count": sum(row["candidate_direction"] == "SHORT" and row["short_eligibility"] == "UNKNOWN" for row in direction_rows),
        "missing_data_decision_count": sum(row["decision"] == "MISSING_DATA" for row in direction_rows),
        "causal_received_at_cutoff": True,
        "comparator_status": "NOT_COMPARABLE_PER_SYMBOL_COMMON_RECEIVED_WINDOW_NOT_AUDITED",
    }
    inventory = _subscription_inventory(run_dir, rows, _local_market_master(repo_root, session))
    model_comparison = [
        {"model": "BASELINE_V0_2", "candidate_count": 10, "signal_count": sum(row["executable"] for row in final_decisions), **_metrics([{"trade_status": "SIMULATED", "net_return": row["net_return"], "mfe_net_return": row["net_return"], "mae_net_return": row["net_return"]} for row in baseline_valid]), "note": "MFE/MAE unavailable in baseline force-exit simulator; placeholders equal net return"},
        {"model": "WAIT_FOR_ENTRY_V0_1", "candidate_count": len(signals), "signal_count": len(signals), **_metrics(wait_trades), "note": "one candidate-level signal per stock/day; observation begins 09:15"},
        {"model": "DIRECTION_OBSERVATION", "candidate_count": 10, "signal_count": sum(row["candidate_direction"] in {"LONG", "SHORT"} for row in direction_rows), **_metrics([]), "note": "observation only; no trade release"},
    ]
    _write_csv(output_dir / "coverage.csv", coverage, ["date", "stock_id", "status"])
    _write_csv(output_dir / "checkpoint_decisions.csv", [{**row, "features": json.dumps(row.get("features", {}), sort_keys=True), "reasons": "|".join(row.get("reasons", []))} for row in direction_rows], ["date", "stock_id", "checkpoint", "decision"])
    _write_csv(output_dir / "baseline_trades.csv", baseline_trades, ["date", "stock_id", "status"])
    _write_csv(output_dir / "wait_results.csv", wait_results, ["date", "stock_id", "wait_status"])
    _write_csv(output_dir / "model_comparison.csv", model_comparison, ["model"])
    _write_csv(output_dir / "comparator_coverage.csv", comparator_rows, ["pool", "candidate_count", "complete_window_count"])
    for name, value in (("input_validation.json", validation), ("quality_checks.json", quality), ("subscription_coverage.json", inventory)):
        (output_dir / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary = {
        "status": "COMPLETE_REPLAY_STARTUP_VALIDATION" if mode != "FORWARD" else "COMPLETE_FORWARD_SHADOW",
        "mode": mode, "session": session, "source_run_id": run_dir.name if run_dir else None,
        "model_hashes": {
            "baseline_v0_2": _hash_json(asdict(DecisionConfig())),
            "wait_for_entry_v0_1": _hash_json(asdict(wait_config)),
            "cost_model": _hash_json(asdict(costs)),
        },
        "counts": {
            "watchlist": len(rows), "complete_window": quality["complete_window_candidate_count"],
            "missing_decisions": quality["missing_data_decision_count"], "baseline_valid_trades": len(baseline_valid),
            "wait_signals": len(signals), "wait_valid_trades": len(wait_trades),
        },
        "quality": quality, "subscription_coverage": inventory, "models": model_comparison,
        "safety": {"actual_orders": 0, "actual_fills": 0, "broker_connections_opened": 0, "subscriptions_changed": 0, "formal_long_files_modified": 0},
    }
    (output_dir / "daily_report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = [
        f"# External Watchlist Forward Shadow {session}", "", f"- 狀態：`{summary['status']}`", f"- 模式：`{mode}`", f"- 候選：{len(rows)}；完整09:00–10:30：{quality['complete_window_candidate_count']}",
        f"- Baseline有效影子交易：{len(baseline_valid)}；WAIT有效影子交易：{len(wait_trades)}", f"- 缺值決策：{quality['missing_data_decision_count']}",
        f"- 對照池：`{quality['comparator_status']}`", "", "## 安全證據", "", "下單、成交、broker連線、訂閱變更與正式LONG修改均為0。",
    ]
    (output_dir / "daily_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    approvals = {
        "requires_explicit_approval": [
            "modify formal collector universe construction", "activate any additional formal subscriptions",
            "perform broker-account capacity UAT", "modify or install LaunchAgent", "deploy or push", "add authoritative short-eligibility feed",
        ],
        "isolated_uat_acceptance": [
            "same existing collector connection only", "callback errors remain zero", "no new archive gaps over 120 seconds",
            "checkpoint p95/p99 receive lag does not regress against sealed baseline", "formal LONG inputs and hashes unchanged",
        ],
        "rollback": "Remove only approved external-universe input, restore prior sealed universe, fail research closed; do not alter LONG or broker paths.",
    }
    (output_dir / "approval_and_uat_plan.json").write_text(json.dumps(approvals, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    shutil.copyfile(input_path, output_dir / "watchlist_input.csv")
    artifacts = {path.name: _sha(path) for path in sorted(output_dir.iterdir()) if path.is_file() and path.name != "run_manifest.json"}
    manifest = {
        "module_version": MODULE_VERSION, "mode": mode, "session": session, "created_at": datetime.now(TAIPEI).isoformat(),
        "git_head": _git_head(repo_root), "source_run_id": run_dir.name if run_dir else None,
        "input_sha256": _sha(input_path), "model_hashes": summary["model_hashes"], "artifact_sha256": artifacts,
        "source_code_sha256": {
            "forward_runner.py": _sha(Path(__file__)),
            "baseline_decision_engine.py": _sha(Path(__file__).parents[1] / "external_watchlist_decision_v02" / "decision_engine.py"),
            "wait_analysis.py": _sha(Path(__file__).parents[1] / "external_watchlist_wait_for_entry_v01" / "analysis.py"),
        },
        "append_only_policy": "run directory created with exist_ok=False; artifacts written once", "safety": summary["safety"],
    }
    (output_dir / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def run(args: argparse.Namespace) -> tuple[Path, dict]:
    session = args.date.replace("-", "")
    today = datetime.now(TAIPEI).strftime("%Y%m%d")
    if not args.allow_replay and session != today:
        raise ValueError("forward mode requires today's Asia/Taipei date")
    rows, validation = load_and_validate_watchlist(args.watchlist, session, allow_late_input=args.allow_replay)
    if not args.allow_replay and datetime.now(TAIPEI) > _local(session, CHECKPOINTS[0]):
        raise RuntimeError("09:05 checkpoint already passed; refusing retrospective FORWARD label")
    output_dir = _create_output(args.output_root, session, _sha(args.watchlist))
    run_dir = None
    snapshots = []
    for value in CHECKPOINTS:
        target = _local(session, value)
        if not args.allow_replay and datetime.now(TAIPEI) > target:
            raise RuntimeError(f"checkpoint {value} already passed; refusing retrospective FORWARD label")
        read_at = target + timedelta(seconds=args.archive_settle_seconds)
        while not args.allow_replay and datetime.now(TAIPEI) < read_at:
            clock.sleep(min(1.0, (read_at - datetime.now(TAIPEI)).total_seconds()))
        # Rediscover the existing collector run at every checkpoint.  A runner
        # started before the collector creates its run must not pin None all day.
        run_dir = _select_run(args.archive_root, session, args.run_dir)
        snapshot = evaluate_snapshot(session, value, rows, run_dir)
        (output_dir / f"checkpoint_{value.replace(':', '')}.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        snapshots.append(snapshot)
    final_at = _local(session, "10:30:00")
    while not args.allow_replay and datetime.now(TAIPEI) < final_at:
        clock.sleep(min(1.0, (final_at - datetime.now(TAIPEI)).total_seconds()))
    run_dir = _select_run(args.archive_root, session, args.run_dir)
    summary = finalize(
        session=session, rows=rows, validation=validation, snapshots=snapshots, run_dir=run_dir,
        output_dir=output_dir, input_path=args.watchlist, repo_root=args.repo_root,
        mode="REPLAY_VALIDATION_NOT_FORWARD" if args.allow_replay else "FORWARD",
    )
    return output_dir, summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Existing-archive-only forward watchlist shadow; never opens SPARK")
    parser.add_argument("--date", required=True, help="YYYYMMDD")
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, help="Explicit sealed run, intended for offline validation")
    parser.add_argument("--archive-settle-seconds", type=float, default=5.0, help="Wait for gzip flush; received_at cutoff remains the checkpoint")
    parser.add_argument("--allow-replay", action="store_true", help="Label output REPLAY_VALIDATION_NOT_FORWARD")
    return parser


def main() -> int:
    output, summary = run(build_parser().parse_args())
    print(json.dumps({"output_dir": str(output), **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
