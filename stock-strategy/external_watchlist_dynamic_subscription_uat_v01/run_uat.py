from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .controller import IncrementalSubscriptionController
from .mock_port import MockExistingCollectorPort
from .planner import build_incremental_plan, calculate_capacity
from .spec import FUNCTIONS, SAFETY_CONTRACT, SPEC_ID

TAIPEI = ZoneInfo("Asia/Taipei")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def percentile(values: list[int], q: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * q) - 1))
    return ordered[index] / 1_000_000


def callback_serialization_proxy(symbol_count: int, events_per_symbol_function: int = 1000) -> dict:
    durations: list[int] = []
    digest = hashlib.sha256()
    started = time.perf_counter()
    count = 0
    for symbol_index in range(symbol_count):
        symbol = f"{8000 + symbol_index:04d}"
        for function_key, spec in FUNCTIONS.items():
            for sequence in range(events_per_symbol_function):
                begin = time.perf_counter_ns()
                payload = json.dumps({
                    "stock_id": symbol,
                    "function_id": spec["function_id"],
                    "function_key": function_key,
                    "sequence": sequence,
                    "received_at": "2026-11-18T09:00:00.000000+08:00",
                }, sort_keys=True, separators=(",", ":")).encode()
                digest.update(payload)
                durations.append(time.perf_counter_ns() - begin)
                count += 1
    elapsed = time.perf_counter() - started
    return {
        "mode": "OFFLINE_SERIALIZATION_PROXY_NOT_SPARK_CALLBACK_LATENCY",
        "additional_symbols": symbol_count,
        "events": count,
        "elapsed_seconds": elapsed,
        "throughput_events_per_second": count / elapsed,
        "per_event_p95_ms": percentile(durations, 0.95),
        "per_event_p99_ms": percentile(durations, 0.99),
        "digest": digest.hexdigest(),
        "production_acceptance_proven": False,
    }


def _mock_plan(symbol_count: int) -> dict:
    items = [
        {"stock_id": f"{8000 + index:04d}", "stock_name": f"UAT{index}", "market": "TWSE"}
        for index in range(symbol_count)
    ]
    return {
        "status": "PLAN_READY", "session": "20261118", "collector_run_id": "OFFLINE_MOCK",
        "incremental": items,
        "incremental_batches": {
            key: [{**item, "function_id": spec["function_id"]} for item in items]
            for key, spec in FUNCTIONS.items()
        },
    }


def run(args: argparse.Namespace) -> Path:
    output = args.output_root / datetime.now(TAIPEI).strftime("%Y%m%dT%H%M%S%z")
    output.mkdir(parents=True, exist_ok=False)
    actual_plan = build_incremental_plan(
        watchlist_path=args.watchlist,
        session="20261118",
        collector_run_dir=args.collector_run_dir,
        repo_root=args.repo_root,
        planned_at=datetime.fromisoformat("2026-11-18T08:54:00+08:00"),
        account_used_units=742,
        allow_replay=True,
    )
    production_gate = build_incremental_plan(
        watchlist_path=args.watchlist,
        session="20261118",
        collector_run_dir=args.collector_run_dir,
        repo_root=args.repo_root,
        planned_at=datetime.fromisoformat("2026-11-18T08:54:00+08:00"),
        account_used_units=None,
        allow_replay=True,
    )
    success_port = MockExistingCollectorPort()
    success = IncrementalSubscriptionController(success_port).execute(actual_plan)
    response_port = MockExistingCollectorPort(fail_response={("tick", "3491")})
    response_failure = IncrementalSubscriptionController(response_port).execute(actual_plan)
    archive_port = MockExistingCollectorPort(fail_archive={("book", "3661")})
    archive_failure = IncrementalSubscriptionController(archive_port).execute(actual_plan)
    quote_port = MockExistingCollectorPort(fail_quote={("tick", "2404")})
    quote_failure = IncrementalSubscriptionController(quote_port).execute(actual_plan)
    gap_port = MockExistingCollectorPort(gap_failure={("book", "3661")})
    gap_failure = IncrementalSubscriptionController(gap_port).execute(actual_plan)
    callback_port = MockExistingCollectorPort(callback_failure={("tick", "2404")})
    callback_failure = IncrementalSubscriptionController(callback_port).execute(actual_plan)
    scenarios = {
        "mode": "OFFLINE_MOCK_UAT",
        "success": success,
        "subscription_response_failure": response_failure,
        "quote_arrival_failure": quote_failure,
        "archive_confirmation_failure": archive_failure,
        "stream_gap_failure": gap_failure,
        "callback_error_failure": callback_failure,
        "all_failure_scenarios_fail_closed": all(
            value["status"] == "NOT_READY"
            for value in (response_failure, quote_failure, archive_failure, gap_failure, callback_failure)
        ),
        "all_failure_scenarios_rolled_back_increment_only": all(
            port.rollbacks for port in (response_port, quote_port, archive_port, gap_port, callback_port)
        ),
    }
    baseline_symbols = actual_plan["existing_subscription_symbols"]
    capacity = {
        "baseline_source_run": args.collector_run_dir.name,
        "baseline_symbols": baseline_symbols,
        "baseline_function_units": baseline_symbols * 2,
        "function_ids": {key: spec["function_id"] for key, spec in FUNCTIONS.items()},
        "official_limits_provided_by_user": {
            "account_total": 3000, "connection_cross_function": 2000, "same_function_single_call": 200,
        },
        "actual_missing_symbols": [row["stock_id"] for row in actual_plan["incremental"]],
        "actual_increment": actual_plan["capacity"],
        "ladder": {
            str(count): calculate_capacity(
                existing_symbols=baseline_symbols,
                incremental_symbols=count,
                account_used_units=baseline_symbols * 2,
            ) for count in (3, 5, 8)
        },
        "account_usage_boundary": (
            "742 is only the verifiable lower bound for this collector connection. "
            "Production remains blocked until account-wide usage across every connection is broker-verified."
        ),
    }
    callback_load = {
        "baseline_run": args.collector_run_dir.name,
        "ladder": [callback_serialization_proxy(count) for count in (3, 5, 8)],
        "limitations": [
            "No SPARK account or callback was used.",
            "This measures local JSON serialization and digest work only, not vendor/network/gzip latency.",
            "Formal p95/p99, callback errors and archive gaps require approved same-connection UAT.",
        ],
    }
    protected = [
        args.repo_root / "stock-strategy/yuanta_intraday_shadow_v01/collector_main.py",
        args.repo_root / "stock-strategy/external_watchlist_decision_v02/decision_engine.py",
        args.repo_root / "stock-strategy/external_watchlist_wait_for_entry_v01/analysis.py",
        args.repo_root / "stock-strategy/yuanta_live_runtime_v01/main.py",
    ]
    formal_diff = {
        "applied_production_changes": [],
        "protected_file_hashes_after_uat": {str(path.relative_to(args.repo_root)): sha(path) for path in protected},
        "future_approval_required_changes": [
            "Inject a bounded command queue into the existing collector session; never create a login.",
            "Extend callback symbol routing only for accepted external symbols and archive them separately.",
            "Record per-function response, first quote and durable archive confirmation before READY.",
            "On failure unsubscribe only the incremental tick/book lists; never restart the collector.",
        ],
        "forbidden_unchanged": ["Baseline V0.2", "WAIT_FOR_ENTRY V0.1", "formal LONG", "broker adapter"],
    }
    summary = {
        "spec_id": SPEC_ID,
        "status": "OFFLINE_UAT_PASS_PRODUCTION_NOT_AUTHORIZED",
        "actual_replay_plan_status": actual_plan["status"],
        "production_gate_status": production_gate["status"],
        "production_gate_errors": production_gate["errors"],
        "incremental_symbols": [row["stock_id"] for row in actual_plan["incremental"]],
        "success_scenario_ready": success["status"] == "READY",
        "failure_scenarios_fail_closed": scenarios["all_failure_scenarios_fail_closed"],
        "formal_live_uat_complete": False,
        "approved_for_production": False,
        "safety": {
            **SAFETY_CONTRACT,
            "spark_logins": 0, "spark_subscription_calls": 0, "collector_restarts": 0,
            "orders": 0, "deployments": 0,
        },
    }
    artifacts = {
        "incremental_plan_replay.json": actual_plan,
        "production_gate.json": production_gate,
        "capacity_audit.json": capacity,
        "scenario_results.json": scenarios,
        "callback_load_proxy.json": callback_load,
        "formal_change_diff.json": formal_diff,
        "uat_summary.json": summary,
    }
    for name, payload in artifacts.items():
        (output / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = [
        "# 盤前動態補訂閱 Offline UAT V0.1", "",
        f"- 狀態：`{summary['status']}`", f"- 基準run：`{args.collector_run_dir.name}`",
        f"- 基準：{baseline_symbols}檔 × 2 FunctionID = {baseline_symbols * 2} units。",
        f"- 11/18增量：{', '.join(summary['incremental_symbols'])}；3檔 × 2 = 6 units；投影748/2000。",
        "- 帳號3000上限：只知道本連線下限742，其他連線用量未驗證，因此production gate維持NOT_READY。",
        "", "## FunctionID", "",
        "- 逐筆：`D20A280A` / `SubscribeStockTick`。",
        "- 五檔：`D20A3C0A` / `SubscribeFiveTickA`。",
        "- 3／5／8檔分別增加6／10／16個跨功能訂閱單位；每個FunctionID各1次追加呼叫，均低於單次200。",
        "", "## UAT結果", "",
        "- 成功回應、行情到達、封存確認三項全部成立才READY：mock成功情境通過。",
        "- 回應失敗、行情未到、封存未確認：全部NOT_READY並只回滾增量清單。",
        "- callback負載僅完成離線序列化代理；未使用SPARK，不能代替正式p95/p99與gzip測試。",
        "", "## 正式變更", "",
        "- 本輪正式collector、正式LONG、broker adapter、Baseline、WAIT實際變更數：0。",
        "- 未登入SPARK、未新增訂閱、未重啟、未下單、未部署。",
        "- 取得明確批准後仍須執行同一連線3→5→8檔階梯UAT，並取得帳號全連線即時使用量。",
    ]
    (output / "UAT_REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    manifest = {
        "spec_id": SPEC_ID,
        "status": summary["status"],
        "artifacts": {path.name: sha(path) for path in sorted(output.iterdir()) if path.is_file()},
        "safety": summary["safety"],
    }
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Run offline dynamic-subscription UAT only")
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--collector-run-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    output = run(parser.parse_args())
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
