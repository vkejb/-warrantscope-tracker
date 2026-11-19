from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from external_watchlist_dynamic_subscription_uat_v01.controller import IncrementalSubscriptionController
from external_watchlist_dynamic_subscription_uat_v01.daily_import import run_import
from external_watchlist_dynamic_subscription_uat_v01.impact_assessment import assess
from external_watchlist_dynamic_subscription_uat_v01.mock_port import MockExistingCollectorPort
from external_watchlist_dynamic_subscription_uat_v01.planner import (
    build_incremental_plan,
    calculate_capacity,
    load_existing_inventory,
)


class DynamicSubscriptionTests(unittest.TestCase):
    def test_module_has_no_direct_spark_login_or_order_adapter(self):
        package = Path(__file__).resolve().parents[1]
        text = "\n".join(
            (package / name).read_text(encoding="utf-8")
            for name in ("planner.py", "controller.py", "cli.py", "run_uat.py")
        )
        for forbidden in ("YuantaSparkAPI", ".Login(", "SendStockOrder", "SendFutureOrder"):
            self.assertNotIn(forbidden, text)

    def test_capacity_counts_both_function_ids(self):
        result = calculate_capacity(existing_symbols=371, incremental_symbols=8, account_used_units=742)
        self.assertEqual(result["current_connection_units"], 742)
        self.assertEqual(result["incremental_units"], 16)
        self.assertEqual(result["projected_connection_units"], 758)
        self.assertEqual(result["projected_account_units"], 758)
        self.assertEqual(result["status"], "PASS")

    def test_unknown_account_usage_fails_closed(self):
        result = calculate_capacity(existing_symbols=371, incremental_symbols=3, account_used_units=None)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("ACCOUNT_TOTAL_USAGE_UNVERIFIED", result["issues"])

    def test_more_than_200_is_split_not_rejected_as_one_call(self):
        result = calculate_capacity(existing_symbols=0, incremental_symbols=201, account_used_units=0)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["incremental_calls"], {"tick": 2, "book": 2})

    def test_connection_limit(self):
        result = calculate_capacity(existing_symbols=999, incremental_symbols=2, account_used_units=2998)
        self.assertIn("CONNECTION_CROSS_FUNCTION_LIMIT_EXCEEDED", result["issues"])
        self.assertIn("ACCOUNT_TOTAL_LIMIT_EXCEEDED", result["issues"])

    def _plan(self):
        items = [{"stock_id": symbol, "market": "TWSE", "stock_name": symbol} for symbol in ("2404", "3491", "3661")]
        return {
            "status": "PLAN_READY", "session": "20261118", "collector_run_id": "mock-run",
            "incremental": items,
            "incremental_batches": {
                "tick": [{**item, "function_id": "D20A280A"} for item in items],
                "book": [{**item, "function_id": "D20A3C0A"} for item in items],
            },
        }

    def test_ready_requires_response_quote_and_archive(self):
        port = MockExistingCollectorPort()
        result = IncrementalSubscriptionController(port).execute(self._plan())
        self.assertEqual(result["status"], "READY")
        self.assertEqual(len(result["evidence"]), 6)
        self.assertTrue(all(row["ready"] for row in result["evidence"]))
        self.assertEqual(port.rollbacks, [])

    def test_response_failure_rolls_back_only_increment(self):
        port = MockExistingCollectorPort(fail_response={("tick", "3491")})
        result = IncrementalSubscriptionController(port).execute(self._plan())
        self.assertEqual(result["status"], "NOT_READY")
        self.assertEqual([row[0] for row in port.rollbacks], ["book", "tick"])
        self.assertEqual(port.active, set())
        self.assertEqual(port.ready, set())
        self.assertIn("SUBSCRIPTION_RESPONSE_FAILED_tick_3491", result["failures"])

    def test_duplicate_request_is_idempotent(self):
        port = MockExistingCollectorPort()
        first = IncrementalSubscriptionController(port).execute(self._plan())
        request_count = len(port.requests)
        second = IncrementalSubscriptionController(port).execute(self._plan())
        self.assertEqual(first["status"], "READY")
        self.assertEqual(second["status"], "READY")
        self.assertEqual(len(port.requests), request_count)
        self.assertEqual(len(second["evidence"]), 6)
        self.assertTrue(all(row["already_subscribed"] for row in second["evidence"]))

    def test_timeouts_fail_closed_and_rollback(self):
        cases = (
            {"timeout_response": {("tick", "2404")}},
            {"timeout_quote": {("book", "3491")}},
            {"timeout_archive": {("tick", "3661")}},
        )
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                port = MockExistingCollectorPort(**kwargs)
                result = IncrementalSubscriptionController(port).execute(self._plan())
                self.assertEqual(result["status"], "NOT_READY")
                self.assertTrue(any(reason.startswith("TIMEOUT_") for reason in result["failures"]))
                self.assertEqual([row[0] for row in port.rollbacks], ["book", "tick"])
                self.assertEqual(port.active, set())
                self.assertEqual(port.ready, set())

    def test_archive_failure_rolls_back_increment(self):
        port = MockExistingCollectorPort(fail_archive={("book", "3661")})
        result = IncrementalSubscriptionController(port).execute(self._plan())
        self.assertEqual(result["status"], "NOT_READY")
        self.assertEqual([row[0] for row in port.rollbacks], ["book", "tick"])

    def test_stream_gap_rolls_back_increment(self):
        port = MockExistingCollectorPort(gap_failure={("book", "3661")})
        result = IncrementalSubscriptionController(port).execute(self._plan())
        self.assertEqual(result["status"], "NOT_READY")
        self.assertTrue(any(reason.startswith("STREAM_GAP_EXCEEDED") for reason in result["failures"]))

    def test_callback_error_rolls_back_increment(self):
        port = MockExistingCollectorPort(callback_failure={("tick", "2404")})
        result = IncrementalSubscriptionController(port).execute(self._plan())
        self.assertEqual(result["status"], "NOT_READY")
        self.assertTrue(any(reason.startswith("CALLBACK_ERROR") for reason in result["failures"]))

    def test_plan_not_ready_does_not_call_port(self):
        port = MockExistingCollectorPort()
        result = IncrementalSubscriptionController(port).execute({"status": "NOT_READY", "incremental": []})
        self.assertEqual(result["status"], "NOT_READY")
        self.assertEqual(port.requests, {})

    def test_inventory_is_deduplicated_across_pools(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "watchlist.json").write_text(json.dumps({
                "stocks": [{"stock_id": "2330", "market": "TWSE"}],
                "expanded": [{"stock_id": "2330", "market": "TWSE"}, {"stock_id": "6488", "market": "TPEX"}],
            }), encoding="utf-8")
            inventory = load_existing_inventory(path)
        self.assertEqual(sorted(inventory), ["2330", "6488"])

    def _planner_fixture(self, root: Path, *, mismatch: bool = False) -> tuple[Path, Path]:
        raw = root / "stock-strategy/shadow_daily_runner/runtime/raw"
        twse = raw / "twse_eod_20261117"
        tpex = raw / "tpex_eod_20261117"
        twse.mkdir(parents=True)
        tpex.mkdir(parents=True)
        twse_rows = [[f"100{index}", f"上市{index}"] for index in range(1, 8)]
        (twse / "official.json").write_text(json.dumps({"tables": [{"data": twse_rows}]}), encoding="utf-8")
        (tpex / "official.csv").write_text("2001,上櫃1\n2002,上櫃2\n2003,上櫃3\n", encoding="utf-8")
        watchlist = root / "watchlist.csv"
        lines = ["date,symbol,name,market,source_label,source_received_at,short_eligibility"]
        for index in range(1, 8):
            lines.append(f"2026-11-18,100{index},上市{index},TWSE,UAT,2026-11-18T08:50:00+08:00,UNKNOWN")
        for index in range(1, 4):
            market = "TWSE" if mismatch and index == 1 else "TPEX"
            lines.append(f"2026-11-18,200{index},上櫃{index},{market},UAT,2026-11-18T08:50:00+08:00,UNKNOWN")
        watchlist.write_text("\n".join(lines) + "\n", encoding="utf-8")
        run_dir = root / "collector-run"
        run_dir.mkdir()
        (run_dir / "watchlist.json").write_text(json.dumps({
            "stocks": [{"stock_id": f"100{index}", "market": "TWSE"} for index in range(1, 8)]
        }), encoding="utf-8")
        return watchlist, run_dir

    def test_end_to_end_plan_resolves_market_and_increment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            watchlist, run_dir = self._planner_fixture(root)
            result = build_incremental_plan(
                watchlist_path=watchlist, session="20261118", collector_run_dir=run_dir,
                repo_root=root, planned_at=datetime(2026, 11, 18, 8, 54, tzinfo=ZoneInfo("Asia/Taipei")),
                account_used_units=14, allow_replay=True,
            )
        self.assertEqual(result["status"], "PLAN_READY")
        self.assertEqual([row["stock_id"] for row in result["incremental"]], ["2001", "2002", "2003"])
        self.assertTrue(all(row["market"] == "TPEX" for row in result["incremental"]))
        self.assertEqual(result["capacity"]["incremental_units"], 6)

    def test_declared_market_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            watchlist, run_dir = self._planner_fixture(root, mismatch=True)
            result = build_incremental_plan(
                watchlist_path=watchlist, session="20261118", collector_run_dir=run_dir,
                repo_root=root, planned_at=datetime(2026, 11, 18, 8, 54, tzinfo=ZoneInfo("Asia/Taipei")),
                account_used_units=14, allow_replay=True,
            )
        self.assertEqual(result["status"], "NOT_READY")
        self.assertIn("DECLARED_MARKET_MISMATCH_2001_TWSE_TPEX", result["errors"])

    def test_plan_after_activation_deadline_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            watchlist, run_dir = self._planner_fixture(root)
            result = build_incremental_plan(
                watchlist_path=watchlist, session="20261118", collector_run_dir=run_dir,
                repo_root=root, planned_at=datetime(2026, 11, 18, 8, 59, tzinfo=ZoneInfo("Asia/Taipei")),
                account_used_units=14, allow_replay=False,
            )
        self.assertEqual(result["status"], "NOT_READY")
        self.assertIn("PLAN_CREATED_AFTER_0858", result["errors"])

    def test_no_source_post_never_uses_yesterday(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "watchlist_20261119.csv").write_text("yesterday must not be read\n", encoding="utf-8")
            output, result = run_import(
                session="20261120", watchlist=None, archive_root=root / "archive",
                repo_root=root, output_root=root / "output",
                checked_at=datetime(2026, 11, 20, 8, 50, tzinfo=ZoneInfo("Asia/Taipei")),
            )
            saved = json.loads((output / "import_result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "NO_SOURCE_POST")
        self.assertFalse(saved["previous_day_fallback_used"])
        self.assertFalse(saved["incremental_subscription_attempted"])

    def test_one_command_import_snapshots_source_and_builds_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            watchlist, fixture_run = self._planner_fixture(root)
            archive = root / "archive/runs"
            archive.mkdir(parents=True)
            run_dir = archive / "20261118T005000.000000Z_fixture"
            fixture_run.rename(run_dir)
            output, result = run_import(
                session="20261118", watchlist=watchlist, archive_root=root / "archive",
                repo_root=root, output_root=root / "output",
                checked_at=datetime(2026, 11, 18, 8, 54, tzinfo=ZoneInfo("Asia/Taipei")),
                account_used_units=14, allow_replay=True,
            )
            saved = json.loads((output / "import_result.json").read_text(encoding="utf-8"))
            source_exists = (output / "watchlist_source.csv").is_file()
        self.assertEqual(result["status"], "PLAN_READY")
        self.assertTrue(source_exists)
        self.assertFalse(saved["previous_day_fallback_used"])
        self.assertEqual(len(saved["plan"]["incremental"]), 3)

    def test_impact_assessment_counts_events_and_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            run_dir = Path(folder)
            (run_dir / "run_manifest.json").write_text(json.dumps({
                "subscription_count": 100,
                "event_counts": {
                    "ticks": 100, "books": 200, "expanded_ticks": 300,
                    "expanded_books": 400, "market_context_ticks": 50,
                    "market_context_books": 50,
                },
            }), encoding="utf-8")
            for name in (
                "ticks.jsonl.gz", "books.jsonl.gz", "expanded_ticks.jsonl.gz",
                "expanded_books.jsonl.gz", "market_context_ticks.jsonl.gz",
                "market_context_books.jsonl.gz",
            ):
                (run_dir / name).write_bytes(b"x" * 10)
            result = assess(run_dir, ladder=(5,))
        self.assertEqual(result["baseline_quote_events"], 1100)
        self.assertEqual(result["baseline_compressed_bytes"], 60)
        self.assertEqual(result["projections"][0]["estimated_additional_events"], 55)


if __name__ == "__main__":
    unittest.main()
