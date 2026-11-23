from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from external_watchlist_forward_shadow_v01.auto_manager import collector_readiness, manage

TAIPEI = ZoneInfo("Asia/Taipei")


class Clock:
    def __init__(self, value: str):
        self.value = datetime.fromisoformat(value)

    def now(self) -> datetime:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += timedelta(seconds=seconds)


class AutoManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.watchlists = self.root / "input"
        self.watchlists.mkdir()
        self.calendar = self.root / "trading_calendar.csv"
        self.calendar.write_text("date\n2026-11-24\n", encoding="utf-8")
        (self.root / "trading_calendar.metadata.json").write_text(json.dumps({
            "calendar_sha256": hashlib.sha256(self.calendar.read_bytes()).hexdigest(),
            "generated_at_utc": "2026-11-23T00:00:00Z",
        }), encoding="utf-8")
        self.args = argparse.Namespace(
            date="20261124", watchlist_root=self.watchlists, archive_root=self.root / "archive",
            forward_runtime=self.root / "forward", manager_runtime=self.root / "manager",
            cumulative_runtime=self.root / "cumulative", repo_root=self.root,
            trading_calendar=self.calendar, poll_seconds=30.0, archive_settle_seconds=0.0,
        )

    def tearDown(self):
        self.temp.cleanup()

    def watchlist(self, *, invalid: bool = False) -> Path:
        path = self.watchlists / "watchlist_20261124.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["date", "symbol", "name", "source_label", "source_received_at", "short_eligibility"])
            writer.writeheader()
            for index in range(9 if invalid else 10):
                writer.writerow({"date": "2026-11-24", "symbol": str(2000 + index), "name": "測試", "source_label": "TEST",
                                 "source_received_at": "2026-11-24T08:30:00+08:00", "short_eligibility": "UNKNOWN"})
        return path

    @staticmethod
    def ready(_archive, _session, _rows, _as_of):
        return {"ready": True, "status": "READY", "source_run_id": "RUN"}

    def test_no_source_never_falls_back_to_yesterday(self):
        (self.watchlists / "watchlist_20261123.csv").write_text("yesterday only", encoding="utf-8")
        clock = Clock("2026-11-24T08:54:30+08:00")
        _path, result = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep)
        self.assertEqual(result["status"], "NO_SOURCE_POST")
        self.assertFalse(result["previous_day_fallback_used"])
        self.assertFalse((self.args.manager_runtime / "20261124" / "activation_claim.json").exists())

    def test_source_published_during_wait_is_consumed(self):
        clock = Clock("2026-11-24T08:54:00+08:00")
        published = False

        def sleep_and_publish(seconds: float) -> None:
            nonlocal published
            clock.sleep(seconds)
            if not published:
                self.watchlist()
                published = True

        def runner(_args):
            output = self.args.forward_runtime / "20261124" / "RUN"
            output.mkdir(parents=True)
            return output, {"mode": "FORWARD"}

        _path, result = manage(
            self.args, now_fn=clock.now, sleep_fn=sleep_and_publish, readiness_fn=self.ready,
            runner_fn=runner, accumulator_fn=lambda _runtime, _output: (self.args.cumulative_runtime / "A", {}),
        )
        self.assertEqual(result["status"], "COMPLETE_FORWARD_AND_ACCUMULATION")

    def test_invalid_source_is_explicit(self):
        self.watchlist(invalid=True)
        clock = Clock("2026-11-24T08:40:00+08:00")
        _path, result = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep)
        self.assertEqual(result["status"], "INVALID_SOURCE")

    def test_waits_for_collector_then_runs_and_accumulates_once(self):
        self.watchlist()
        clock = Clock("2026-11-24T08:59:30+08:00")
        calls = {"probe": 0, "runner": 0, "accumulate": 0}

        def probe(*_args):
            calls["probe"] += 1
            return {"ready": calls["probe"] >= 2, "status": "READY" if calls["probe"] >= 2 else "WAIT", "source_run_id": "RUN"}

        def runner(_args):
            calls["runner"] += 1
            output = self.args.forward_runtime / "20261124" / "RUN"
            output.mkdir(parents=True)
            return output, {"mode": "FORWARD"}

        def accumulator(_runtime, _output):
            calls["accumulate"] += 1
            return self.args.cumulative_runtime / "A", {"complete_forward_day_count": 1}

        _path, result = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep, readiness_fn=probe, runner_fn=runner, accumulator_fn=accumulator)
        self.assertEqual(result["status"], "COMPLETE_FORWARD_AND_ACCUMULATION")
        self.assertEqual(calls, {"probe": 2, "runner": 1, "accumulate": 1})

        _path, duplicate = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep, readiness_fn=self.ready, runner_fn=runner, accumulator_fn=accumulator)
        self.assertEqual(duplicate["status"], "DUPLICATE_START_BLOCKED")
        self.assertEqual(calls["runner"], 1)

    def test_runner_failure_keeps_claim_and_blocks_retry(self):
        self.watchlist()
        clock = Clock("2026-11-24T08:59:59+08:00")

        def fail(_args):
            raise RuntimeError("simulated runner failure")

        _path, result = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep, readiness_fn=self.ready, runner_fn=fail)
        self.assertEqual(result["status"], "FORWARD_RUNNER_FAILED")
        self.assertTrue((self.args.manager_runtime / "20261124" / "activation_claim.json").exists())
        _path, duplicate = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep, readiness_fn=self.ready, runner_fn=fail)
        self.assertEqual(duplicate["status"], "DUPLICATE_START_BLOCKED")

    def test_collector_timeout_is_explicit_and_does_not_claim(self):
        self.watchlist()
        clock = Clock("2026-11-24T08:59:30+08:00")

        def unavailable(*_args):
            return {"ready": False, "status": "CURRENT_0050_QUOTE_NOT_READABLE"}

        _path, result = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep, readiness_fn=unavailable)
        self.assertEqual(result["status"], "COLLECTOR_NOT_READY_TIMEOUT")
        self.assertFalse((self.args.manager_runtime / "20261124" / "activation_claim.json").exists())

    def test_started_after_0900_is_rejected(self):
        self.watchlist()
        clock = Clock("2026-11-24T09:00:01+08:00")
        _path, result = manage(self.args, now_fn=clock.now, sleep_fn=clock.sleep, readiness_fn=self.ready)
        self.assertEqual(result["status"], "MANAGER_STARTED_AFTER_0900")

    def test_manager_source_has_no_broker_or_subscription_calls(self):
        text = (Path(__file__).parents[1] / "auto_manager.py").read_text()
        self.assertNotIn("broker_adapter", text)
        self.assertNotIn("SubscribeStockTick", text)
        self.assertNotIn("_connect_and_login", text)

    def test_collector_ready_requires_readable_archives_and_fresh_0050(self):
        run = self.args.archive_root / "runs" / "20261124T005000.000000Z_TEST"
        run.mkdir(parents=True)
        (run / "watchlist.json").write_text("{}", encoding="utf-8")
        for name, rows in (
            ("expanded_ticks.jsonl.gz", [{"stock_id": "2000", "received_at": "2026-11-24T09:00:05+08:00"}]),
            ("expanded_books.jsonl.gz", [{"stock_id": "2000", "received_at": "2026-11-24T09:00:05+08:00"}]),
            ("market_context_ticks.jsonl.gz", [{"stock_id": "0050", "received_at": "2026-11-24T09:00:05+08:00"}]),
        ):
            with gzip.open(run / name, "wt", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row) + "\n")
        (run / "callback_errors.jsonl").write_text("", encoding="utf-8")
        rows = [{"stock_id": str(2000 + index)} for index in range(10)]
        result = collector_readiness(self.args.archive_root, "20261124", rows, datetime.fromisoformat("2026-11-24T09:00:10+08:00"))
        self.assertTrue(result["ready"])
        self.assertEqual(result["external_tick_symbols_seen"], ["2000"])

        (run / "callback_errors.jsonl").write_text("one error\n", encoding="utf-8")
        blocked = collector_readiness(self.args.archive_root, "20261124", rows, datetime.fromisoformat("2026-11-24T09:00:10+08:00"))
        self.assertFalse(blocked["ready"])
        self.assertEqual(blocked["status"], "COLLECTOR_CALLBACK_ERRORS_PRESENT")


if __name__ == "__main__":
    unittest.main()
