from __future__ import annotations

import csv
import gzip
import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from external_watchlist_forward_shadow_v01.runner import (
    _create_output,
    _filtered_events,
    _wait_signals,
    audit_trading_day,
    build_0915_ranking,
    evaluate_snapshot,
    load_and_validate_watchlist,
)
from external_watchlist_wait_for_entry_v01.analysis import WaitForEntryConfig


class ForwardShadowTests(unittest.TestCase):
    def _watchlist(self, root: Path, *, duplicate: bool = False, late: bool = False) -> Path:
        path = root / "watchlist.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["date", "symbol", "name", "source_label", "source_received_at", "short_eligibility"])
            writer.writeheader()
            for index in range(10):
                writer.writerow({
                    "date": "2026-11-20", "symbol": "2000" if duplicate and index == 1 else str(2000 + index),
                    "name": f"測試{index}", "source_label": "TEST", "source_received_at": f"2026-11-20T{'08:56' if late else '08:50'}:00+08:00",
                    "short_eligibility": "UNKNOWN",
                })
        return path

    def test_validates_exactly_ten_unique_and_source_time(self):
        with tempfile.TemporaryDirectory() as temp:
            rows, result = load_and_validate_watchlist(self._watchlist(Path(temp)), "20261120")
            self.assertEqual(len(rows), 10)
            self.assertEqual(result["status"], "PASS")

    def test_rejects_duplicate(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "DUPLICATE_SYMBOL"):
                load_and_validate_watchlist(self._watchlist(Path(temp), duplicate=True), "20261120")

    def test_rejects_late_input(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "SOURCE_AFTER_0855"):
                load_and_validate_watchlist(self._watchlist(Path(temp), late=True), "20261120")

    def test_run_directory_is_immutable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            now = datetime.fromisoformat("2026-11-20T08:50:00+08:00")
            _create_output(root, "20261120", "a" * 64, now=now)
            with self.assertRaises(FileExistsError):
                _create_output(root, "20261120", "a" * 64, now=now)

    def test_missing_archive_is_missing_not_loss(self):
        rows = [{"stock_id": str(2000 + index), "stock_name": "", "short_eligibility": "UNKNOWN"} for index in range(10)]
        snapshot = evaluate_snapshot("20261120", "09:05:00", rows, None)
        self.assertTrue(all(row["decision"] == "MISSING_DATA" for row in snapshot["decisions"]))
        self.assertTrue(all(not row["executable"] for row in snapshot["decisions"]))

    def test_wait_deduplicates_checkpoints_per_candidate(self):
        decision = {
            "stock_id": "2330", "stock_name": "台積電", "checkpoint": "2026-11-20T09:05:00+08:00",
            "decision": "NO_TRADE", "candidate_direction": "LONG", "executable": False, "short_eligibility": "UNKNOWN",
            "reasons": ["STOP_DISTANCE_TOO_LARGE"], "features": {
                "relative_strength": .01, "vwap_edge": .01, "momentum_3m": .01,
                "opening_range_position": .9, "benchmark_return": .001,
            },
        }
        first = {"decisions": [decision]}
        later = {"decisions": [{**decision, "checkpoint": "2026-11-20T09:15:00+08:00"}]}
        signals = _wait_signals("20261120", [first, later], WaitForEntryConfig())
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["source_checkpoint"], "2026-11-20T09:15:00+08:00")
        self.assertEqual(signals[0]["checkpoint"], "2026-11-20T09:15:00+08:00")

    def test_module_has_no_broker_or_spark_connection_code(self):
        for name in ("runner.py", "preflight.py"):
            text = (Path(__file__).parents[1] / name).read_text()
            self.assertNotIn("broker_adapter", text)
            self.assertNotIn("SubscribeStockTick", text)
            self.assertNotIn("_connect_and_login", text)

    def test_gzip_reader_filters_before_json_and_keeps_received_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ticks.jsonl.gz"
            with gzip.open(path, "wt", encoding="utf-8") as handle:
                handle.write(json.dumps({"stock_id": "2330", "received_at": "2026-11-20T01:05:00Z"}) + "\n")
                handle.write(json.dumps({"stock_id": "2317", "received_at": "2026-11-20T01:05:00Z"}) + "\n")
            rows = _filtered_events(path, {"2330"})
            self.assertEqual([row["stock_id"] for row in rows], ["2330"])

    def test_trading_day_requires_matching_calendar_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            calendar = root / "trading_calendar.csv"
            calendar.write_text("date\n2026-11-20\n")
            (root / "trading_calendar.metadata.json").write_text(json.dumps({
                "calendar_sha256": hashlib.sha256(calendar.read_bytes()).hexdigest(),
                "generated_at_utc": "2026-11-19T00:00:00Z",
            }))
            self.assertEqual(audit_trading_day(calendar, "20261120")["status"], "PASS")
            calendar.write_text("date\n2026-11-21\n")
            result = audit_trading_day(calendar, "20261120")
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("TRADING_CALENDAR_HASH_MISMATCH", result["issues"])

    def test_ranking_distinguishes_direction_from_trade_gate(self):
        base_features = {
            "relative_strength": .01, "vwap_edge": .01, "momentum_3m": .01,
            "opening_range_position": .9, "benchmark_return": .001,
        }
        snapshot = {
            "checkpoint": "09:15:00", "checkpoint_at": "2026-11-20T09:15:00+08:00", "source_run_id": "RUN",
            "decisions": [
                {"stock_id": "2330", "stock_name": "甲", "candidate_direction": "LONG", "decision": "NO_TRADE", "executable": False,
                 "short_eligibility": "UNKNOWN", "quality_score": 1.0, "features": base_features, "reasons": ["STOP_DISTANCE_TOO_LARGE"]},
                {"stock_id": "2317", "stock_name": "乙", "candidate_direction": "SHORT", "decision": "SHORT", "executable": True,
                 "short_eligibility": "ELIGIBLE", "quality_score": 2.0, "features": {**base_features, "relative_strength": -.01, "vwap_edge": -.01, "momentum_3m": -.01, "opening_range_position": .1, "benchmark_return": -.001}, "reasons": []},
            ] + [
                {"stock_id": str(3000 + i), "stock_name": "", "candidate_direction": "NONE", "decision": "MISSING_DATA", "executable": False,
                 "short_eligibility": "UNKNOWN", "quality_score": None, "features": {}, "reasons": ["NO_DATA"]}
                for i in range(8)
            ],
        }
        ranking = build_0915_ranking(snapshot)
        by_symbol = {row["stock_id"]: row for row in ranking["rows"]}
        self.assertEqual(by_symbol["2330"]["entry_status"], "WAIT_FOR_ENTRY")
        self.assertFalse(by_symbol["2330"]["actual_trade_gate_pass"])
        self.assertEqual(by_symbol["2317"]["entry_status"], "IMMEDIATE_QUALIFIED")
        self.assertEqual(ranking["ranking_scope"], "INCOMPLETE_2_OF_10")
        self.assertEqual(ranking["priority_symbols"], ["2317", "2330"])


if __name__ == "__main__":
    unittest.main()
