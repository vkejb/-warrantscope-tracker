from __future__ import annotations


class MockExistingCollectorPort:
    def __init__(self, *, fail_response: set[tuple[str, str]] | None = None,
                 fail_quote: set[tuple[str, str]] | None = None,
                 fail_archive: set[tuple[str, str]] | None = None,
                 gap_failure: set[tuple[str, str]] | None = None,
                 callback_failure: set[tuple[str, str]] | None = None):
        self.fail_response = fail_response or set()
        self.fail_quote = fail_quote or set()
        self.fail_archive = fail_archive or set()
        self.gap_failure = gap_failure or set()
        self.callback_failure = callback_failure or set()
        self.requests: dict[str, tuple[str, list[dict]]] = {}
        self.rollbacks: list[tuple[str, list[str]]] = []

    def request_incremental(self, function_key: str, items: list[dict]) -> str:
        request_id = f"mock-{len(self.requests) + 1}-{function_key}"
        self.requests[request_id] = (function_key, list(items))
        return request_id

    def wait_success_response(self, request_id: str, timeout_seconds: int) -> dict[str, bool]:
        function_key, items = self.requests[request_id]
        return {item["stock_id"]: (function_key, item["stock_id"]) not in self.fail_response for item in items}

    def wait_quote_arrival(self, function_key: str, symbols: list[str], timeout_seconds: int) -> dict[str, bool]:
        return {symbol: (function_key, symbol) not in self.fail_quote for symbol in symbols}

    def wait_archive_confirmation(self, function_key: str, symbols: list[str], timeout_seconds: int) -> dict[str, bool]:
        return {symbol: (function_key, symbol) not in self.fail_archive for symbol in symbols}

    def observe_stream_health(self, function_key: str, symbols: list[str]) -> dict[str, dict]:
        return {
            symbol: {
                "first_quote_latency_ms": 25.0,
                "archive_latency_ms": 5.0,
                "max_gap_seconds": 121.0 if (function_key, symbol) in self.gap_failure else 30.0,
                "callback_error_count": 1 if (function_key, symbol) in self.callback_failure else 0,
            }
            for symbol in symbols
        }

    def rollback_incremental(self, function_key: str, items: list[dict]) -> None:
        self.rollbacks.append((function_key, [item["stock_id"] for item in items]))
