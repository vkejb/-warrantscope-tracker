from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from external_watchlist_forward_shadow_v01.runner import (
    _local,
    _local_market_master,
    _parse_stamp,
    load_and_validate_watchlist,
)

from .spec import (
    ACCOUNT_TOTAL_LIMIT,
    ACTIVATION_DEADLINE,
    CONNECTION_CROSS_FUNCTION_LIMIT,
    FUNCTIONS,
    SAME_FUNCTION_CALL_LIMIT,
    SAFETY_CONTRACT,
    SPEC_ID,
)

TAIPEI = ZoneInfo("Asia/Taipei")


def _walk_symbols(value: object, output: dict[str, dict]) -> None:
    if isinstance(value, dict):
        symbol = str(value.get("stock_id", ""))
        if len(symbol) == 4 and symbol.isdigit():
            output[symbol] = {
                "stock_id": symbol,
                "stock_name": str(value.get("stock_name", "")),
                "market": str(value.get("market", "UNKNOWN")),
            }
        for child in value.values():
            _walk_symbols(child, output)
    elif isinstance(value, list):
        for child in value:
            _walk_symbols(child, output)


def load_existing_inventory(run_dir: Path) -> dict[str, dict]:
    watchlist = run_dir / "watchlist.json"
    if not watchlist.is_file():
        raise ValueError("EXISTING_COLLECTOR_WATCHLIST_NOT_FOUND")
    payload = json.loads(watchlist.read_text(encoding="utf-8"))
    output: dict[str, dict] = {}
    _walk_symbols(payload, output)
    if not output:
        raise ValueError("EXISTING_SUBSCRIPTION_INVENTORY_EMPTY")
    return output


def calculate_capacity(
    *,
    existing_symbols: int,
    incremental_symbols: int,
    account_used_units: int | None,
) -> dict:
    if existing_symbols < 0 or incremental_symbols < 0:
        raise ValueError("subscription counts must be non-negative")
    function_count = len(FUNCTIONS)
    current_connection_units = existing_symbols * function_count
    incremental_units = incremental_symbols * function_count
    projected_connection_units = current_connection_units + incremental_units
    projected_account_units = None if account_used_units is None else account_used_units + incremental_units
    issues: list[str] = []
    if projected_connection_units > CONNECTION_CROSS_FUNCTION_LIMIT:
        issues.append("CONNECTION_CROSS_FUNCTION_LIMIT_EXCEEDED")
    if incremental_symbols and account_used_units is None:
        issues.append("ACCOUNT_TOTAL_USAGE_UNVERIFIED")
    if projected_account_units is not None and projected_account_units > ACCOUNT_TOTAL_LIMIT:
        issues.append("ACCOUNT_TOTAL_LIMIT_EXCEEDED")
    return {
        "status": "PASS" if not issues else "FAIL",
        "function_count_per_symbol": function_count,
        "function_ids": {key: value["function_id"] for key, value in FUNCTIONS.items()},
        "existing_symbols": existing_symbols,
        "incremental_symbols": incremental_symbols,
        "current_connection_units": current_connection_units,
        "incremental_units": incremental_units,
        "projected_connection_units": projected_connection_units,
        "connection_cross_function_limit": CONNECTION_CROSS_FUNCTION_LIMIT,
        "account_used_units_before": account_used_units,
        "projected_account_units": projected_account_units,
        "account_total_limit": ACCOUNT_TOTAL_LIMIT,
        "same_function_single_call_limit": SAME_FUNCTION_CALL_LIMIT,
        "incremental_calls": {
            key: (incremental_symbols + SAME_FUNCTION_CALL_LIMIT - 1) // SAME_FUNCTION_CALL_LIMIT
            for key in FUNCTIONS
        },
        "issues": issues,
    }


def _declared_markets(path: Path) -> dict[str, str]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    return {
        str(row.get("symbol", "")).strip(): str(row.get("market", "")).strip().upper()
        for row in rows if str(row.get("market", "")).strip()
    }


def build_incremental_plan(
    *,
    watchlist_path: Path,
    session: str,
    collector_run_dir: Path,
    repo_root: Path,
    planned_at: datetime,
    account_used_units: int | None,
    allow_replay: bool = False,
) -> dict:
    session = session.replace("-", "")
    errors: list[str] = []
    try:
        rows, validation = load_and_validate_watchlist(
            watchlist_path, session, allow_late_input=allow_replay,
        )
    except (OSError, ValueError) as exc:
        rows, validation = [], {"status": "FAIL", "errors": [str(exc)]}
        errors.append("WATCHLIST_VALIDATION_FAILED")
    master = _local_market_master(repo_root, session)
    declared = _declared_markets(watchlist_path) if watchlist_path.is_file() else {}
    resolved_rows: list[dict] = []
    for row in rows:
        symbol = row["stock_id"]
        official = master.get(symbol)
        if not official:
            errors.append(f"MARKET_MASTER_MISSING_{symbol}")
            market, name = "UNKNOWN", row.get("stock_name", "")
        else:
            market, name = official["market"], official.get("stock_name", "")
            if declared.get(symbol) and declared[symbol] != market:
                errors.append(f"DECLARED_MARKET_MISMATCH_{symbol}_{declared[symbol]}_{market}")
        resolved_rows.append({**row, "market": market, "stock_name": row.get("stock_name") or name})
    if not allow_replay and planned_at.astimezone(TAIPEI) > _local(session, ACTIVATION_DEADLINE):
        errors.append("PLAN_CREATED_AFTER_0858")
    try:
        existing = load_existing_inventory(collector_run_dir)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        existing = {}
        errors.append(str(exc))
    incremental = [row for row in resolved_rows if row["stock_id"] not in existing]
    capacity = calculate_capacity(
        existing_symbols=len(existing),
        incremental_symbols=len(incremental),
        account_used_units=account_used_units,
    )
    errors.extend(capacity["issues"])
    batches = {
        key: [
            {
                "stock_id": row["stock_id"], "stock_name": row["stock_name"],
                "market": row["market"], "function_id": function["function_id"],
            }
            for row in incremental
        ]
        for key, function in FUNCTIONS.items()
    }
    if errors:
        status = "NOT_READY"
    elif not incremental:
        status = "READY_NO_CHANGE"
    else:
        status = "PLAN_READY"
    return {
        "spec_id": SPEC_ID,
        "mode": "OFFLINE_REPLAY_UAT" if allow_replay else "FORWARD_PLAN_ONLY",
        "status": status,
        "session": session,
        "planned_at": planned_at.astimezone(TAIPEI).isoformat(),
        "watchlist_validation": validation,
        "market_validation": {
            "status": "PASS" if not any("MARKET" in item for item in errors) else "FAIL",
            "symbols": [{"stock_id": row["stock_id"], "market": row["market"]} for row in resolved_rows],
        },
        "collector_run_id": collector_run_dir.name,
        "existing_subscription_symbols": len(existing),
        "already_subscribed": [row for row in resolved_rows if row["stock_id"] in existing],
        "incremental": incremental,
        "incremental_batches": batches,
        "capacity": capacity,
        "errors": list(dict.fromkeys(errors)),
        "safety": {**SAFETY_CONTRACT, "spark_connections_opened": 0, "subscriptions_changed": 0},
    }
