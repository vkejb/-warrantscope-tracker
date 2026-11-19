from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from .spec import (
    ACK_TIMEOUT_SECONDS,
    ARCHIVE_CONFIRM_TIMEOUT_SECONDS,
    FIRST_QUOTE_TIMEOUT_SECONDS,
    FUNCTIONS,
    SAME_FUNCTION_CALL_LIMIT,
    SPEC_ID,
)


class ExistingCollectorPort(Protocol):
    """Injected same-session port. Implementations must never login or restart."""

    def current_subscription_status(self, function_key: str, symbols: list[str]) -> dict[str, bool]: ...
    def request_incremental(self, function_key: str, items: list[dict]) -> str: ...
    def wait_success_response(self, request_id: str, timeout_seconds: int) -> dict[str, bool]: ...
    def wait_quote_arrival(self, function_key: str, symbols: list[str], timeout_seconds: int) -> dict[str, bool]: ...
    def wait_archive_confirmation(self, function_key: str, symbols: list[str], timeout_seconds: int) -> dict[str, bool]: ...
    def observe_stream_health(self, function_key: str, symbols: list[str]) -> dict[str, dict]: ...
    def mark_subscription_ready(self, function_key: str, symbols: list[str]) -> None: ...
    def rollback_incremental(self, function_key: str, items: list[dict]) -> None: ...


@dataclass
class IncrementalSubscriptionController:
    port: ExistingCollectorPort
    operation_log: list[dict] = field(default_factory=list)

    def execute(self, plan: dict) -> dict:
        if plan.get("status") == "READY_NO_CHANGE":
            return self._result("READY", plan, [], [])
        if plan.get("status") != "PLAN_READY":
            return self._result("NOT_READY", plan, ["PLAN_NOT_READY"], [])
        requested: list[tuple[str, list[dict], str]] = []
        failures: list[str] = []
        evidence: list[dict] = []
        try:
            # Send both FunctionIDs first. Waiting for a pre-open tick before
            # requesting the book could prevent the second request entirely.
            for function_key, items in plan["incremental_batches"].items():
                for offset in range(0, len(items), SAME_FUNCTION_CALL_LIMIT):
                    batch = items[offset:offset + SAME_FUNCTION_CALL_LIMIT]
                    symbols = [item["stock_id"] for item in batch]
                    current = self.port.current_subscription_status(function_key, symbols)
                    already = [item for item in batch if current.get(item["stock_id"], False)]
                    batch = [item for item in batch if not current.get(item["stock_id"], False)]
                    for item in already:
                        evidence.append({
                            "stock_id": item["stock_id"], "function_key": function_key,
                            "function_id": FUNCTIONS[function_key]["function_id"],
                            "ready": True, "already_subscribed": True,
                            "evidence_source": "EXISTING_RUNTIME_REGISTRY",
                        })
                    if already:
                        self.operation_log.append({
                            "event": "DUPLICATE_REQUEST_DEDUPLICATED",
                            "function_key": function_key,
                            "symbols": [item["stock_id"] for item in already],
                        })
                    if not batch:
                        continue
                    request_id = self.port.request_incremental(function_key, batch)
                    requested.append((function_key, batch, request_id))
                    symbols = [item["stock_id"] for item in batch]
                    self.operation_log.append({
                        "event": "REQUEST_SENT", "function_key": function_key,
                        "function_id": FUNCTIONS[function_key]["function_id"],
                        "request_id": request_id, "symbols": symbols,
                    })
            for function_key, batch, request_id in requested:
                symbols = [item["stock_id"] for item in batch]
                responses = self.port.wait_success_response(request_id, ACK_TIMEOUT_SECONDS)
                quotes = self.port.wait_quote_arrival(function_key, symbols, FIRST_QUOTE_TIMEOUT_SECONDS)
                archived = self.port.wait_archive_confirmation(function_key, symbols, ARCHIVE_CONFIRM_TIMEOUT_SECONDS)
                health = self.port.observe_stream_health(function_key, symbols)
                for symbol in symbols:
                    stream = health.get(symbol, {})
                    row = {
                        "stock_id": symbol,
                        "function_key": function_key,
                        "function_id": FUNCTIONS[function_key]["function_id"],
                        "success_response": bool(responses.get(symbol)),
                        "quote_arrived": bool(quotes.get(symbol)),
                        "archive_confirmed": bool(archived.get(symbol)),
                        "first_quote_latency_ms": stream.get("first_quote_latency_ms"),
                        "archive_latency_ms": stream.get("archive_latency_ms"),
                        "max_gap_seconds": stream.get("max_gap_seconds"),
                        "callback_error_count": int(stream.get("callback_error_count", 0)),
                        "already_subscribed": False,
                        "evidence_source": "CURRENT_REQUEST_RESPONSE_AND_ARCHIVE",
                    }
                    row["ready"] = all((
                        row["success_response"], row["quote_arrived"], row["archive_confirmed"],
                        row["callback_error_count"] == 0,
                        row["max_gap_seconds"] is not None and row["max_gap_seconds"] <= 120,
                    ))
                    evidence.append(row)
                    if not row["success_response"]:
                        failures.append(f"SUBSCRIPTION_RESPONSE_FAILED_{function_key}_{symbol}")
                    if not row["quote_arrived"]:
                        failures.append(f"QUOTE_NOT_ARRIVED_{function_key}_{symbol}")
                    if not row["archive_confirmed"]:
                        failures.append(f"ARCHIVE_NOT_CONFIRMED_{function_key}_{symbol}")
                    if row["callback_error_count"]:
                        failures.append(f"CALLBACK_ERROR_{function_key}_{symbol}")
                    if row["max_gap_seconds"] is None or row["max_gap_seconds"] > 120:
                        failures.append(f"STREAM_GAP_EXCEEDED_{function_key}_{symbol}")
                ready_symbols = [
                    row["stock_id"] for row in evidence
                    if row.get("function_key") == function_key
                    and row.get("evidence_source") == "CURRENT_REQUEST_RESPONSE_AND_ARCHIVE"
                    and row.get("ready")
                ]
                if ready_symbols:
                    self.port.mark_subscription_ready(function_key, ready_symbols)
            if failures:
                raise RuntimeError("incremental subscription evidence incomplete")
        except Exception as exc:
            prefix = "TIMEOUT" if isinstance(exc, TimeoutError) else "CONTROL_FAILURE"
            failures.append(f"{prefix}_{type(exc).__name__}")
            for function_key, batch, _request_id in reversed(requested):
                try:
                    self.port.rollback_incremental(function_key, batch)
                    self.operation_log.append({
                        "event": "ROLLBACK_INCREMENTAL", "function_key": function_key,
                        "symbols": [item["stock_id"] for item in batch],
                    })
                except Exception as rollback_exc:
                    failures.append(f"ROLLBACK_FAILED_{function_key}_{type(rollback_exc).__name__}")
            return self._result("NOT_READY", plan, failures, evidence)
        return self._result("READY", plan, [], evidence)

    def _result(self, status: str, plan: dict, failures: list[str], evidence: list[dict]) -> dict:
        return {
            "spec_id": SPEC_ID,
            "mode": "OFFLINE_MOCK_UAT",
            "status": status,
            "session": plan.get("session"),
            "collector_run_id": plan.get("collector_run_id"),
            "incremental_symbol_count": len(plan.get("incremental", [])),
            "evidence": evidence,
            "failures": list(dict.fromkeys(failures)),
            "operation_log": list(self.operation_log),
            "safety": {
                "new_spark_logins": 0,
                "collector_restarts": 0,
                "actual_orders": 0,
                "formal_collector_changed": False,
                "formal_long_changed": False,
            },
        }
