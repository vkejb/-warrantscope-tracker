import hashlib
import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from yuanta_intraday_shadow_v01 import auto_runner
from yuanta_intraday_shadow_v01.postprocess import _intraday_message
from yuanta_intraday_shadow_v01.yuanta_keychain import BINDING_SERVICE, SERVICES, _binding, load_credentials, status


class AutomationTests(unittest.TestCase):
    def test_intraday_completion_message_lists_all_30_stocks_and_scores(self):
        quality = {
            "source_run_id": "run-1",
            "state_counts": {"VALID": 30, "INVALID": 0},
            "analysis_hash": "a" * 64,
        }
        session = {"session_date": "20260929", "coverage_status": "FULL_SESSION"}
        stocks = [
            {
                "rank": rank,
                "stock_id": str(2000 + rank),
                "stock_name": f"測試{rank}",
                "score": 0.1 - rank / 10000,
            }
            for rank in range(1, 31)
        ]
        message = _intraday_message(
            quality, session, {"signal_date": "20260924", "stocks": stocks}
        )
        self.assertIn("訂閱 Top30（信號日 2026-09-24）", message)
        self.assertIn("1. 2001 測試1｜0.0999", message)
        self.assertIn("30. 2030 測試30｜0.0970", message)
        self.assertEqual(sum(line.split(". ", 1)[0].isdigit() for line in message.splitlines()), 30)
        self.assertLessEqual(len(message), 4096)

    def test_intraday_completion_message_rejects_incomplete_watchlist(self):
        with self.assertRaisesRegex(ValueError, "exactly 30"):
            _intraday_message(
                {"source_run_id": "run", "state_counts": {}, "analysis_hash": "a" * 64},
                {"session_date": "20260929", "coverage_status": "FULL_SESSION"},
                {"signal_date": "20260924", "stocks": []},
            )

    def test_keychain_binding_and_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            pfx = Path(temp) / "certificate.pfx"; pfx.write_bytes(b"fixture")
            values = {"pfx": str(pfx), "pfx_password": "secret-a", "account": "1234-1234567", "trading_password": "secret-b"}
            reverse = {service: values[key] for key, service in SERVICES.items()}
            reverse[BINDING_SERVICE] = _binding(values)
            with patch("yuanta_intraday_shadow_v01.yuanta_keychain._read", side_effect=lambda service, **_: reverse.get(service)):
                loaded = load_credentials()
                self.assertEqual(loaded["account"], "S12341234567")
                self.assertEqual(status()["status"], "KEYCHAIN_CONFIGURED")

    def test_binding_mismatch_fails_closed(self):
        with patch("yuanta_intraday_shadow_v01.yuanta_keychain._read", return_value="wrong"):
            with self.assertRaises(RuntimeError):
                load_credentials()

    def test_readiness_uses_official_calendar_and_previous_seal(self):
        zone = ZoneInfo("Asia/Taipei")
        with tempfile.TemporaryDirectory() as temp:
            calendar = Path(temp) / "calendar.csv"
            calendar.write_text("date\n2026-09-21\n2026-09-22\n")
            seal = {"signal_date": "20260921", "stocks": [{}] * 30}
            calendar.with_suffix(".metadata.json").write_text(json.dumps(
                dict(year=2026,calendar_sha256=hashlib.sha256(calendar.read_bytes()).hexdigest())))
            with patch.object(auto_runner, "CALENDAR", calendar), patch.object(auto_runner, "latest_seal", return_value=seal):
                self.assertEqual(auto_runner._readiness(datetime(2026, 9, 22, 8, 50, tzinfo=zone)), ("READY", "20260921"))

    def test_nontrading_day_is_quiet(self):
        zone = ZoneInfo("Asia/Taipei")
        with tempfile.TemporaryDirectory() as temp:
            calendar = Path(temp) / "calendar.csv"; calendar.write_text("date\n2026-09-21\n")
            calendar.with_suffix(".metadata.json").write_text(json.dumps(
                dict(year=2026,calendar_sha256=hashlib.sha256(calendar.read_bytes()).hexdigest())))
            with patch.object(auto_runner, "CALENDAR", calendar):
                self.assertEqual(auto_runner._readiness(datetime(2026, 9, 22, 8, 50, tzinfo=zone)), ("NON_TRADING_DAY", ""))

    def test_automatic_run_requires_0050_tick_and_book_evidence(self):
        manifest = {
            "market_context_event_counts": {
                "0050": {"ticks": 10, "books": 20},
            }
        }
        self.assertEqual(
            auto_runner._require_market_context(manifest),
            {"ticks": 10, "books": 20},
        )
        with self.assertRaisesRegex(RuntimeError, "0050"):
            auto_runner._require_market_context({})
        with self.assertRaisesRegex(RuntimeError, "0050"):
            auto_runner._require_market_context({
                "market_context_event_counts": {
                    "0050": {"ticks": 10, "books": 0},
                }
            })

    def test_callback_failure_context_is_sanitized_and_actionable(self):
        manifest = {
            "run_id": "run-1",
            "event_counts": {"callback_errors": 3},
            "callback_error_types": {"ValueError": 2, "TypeError": 1},
            "artifacts": {"callback_errors.jsonl": {"sha256": "a" * 64}},
        }
        self.assertEqual(
            auto_runner._callback_failure_context(manifest),
            {
                "failure_code": "CALLBACK_ERRORS_PRESENT",
                "run_id": "run-1",
                "callback_errors": 3,
                "callback_error_types": {"TypeError": 1, "ValueError": 2},
                "callback_error_artifact": "callback_errors.jsonl",
            },
        )
        with self.assertRaisesRegex(
            RuntimeError,
            r"CALLBACK_ERRORS_PRESENT: count=3; types=TypeError=1, ValueError=2",
        ):
            auto_runner._require_clean_callbacks(manifest)

    def test_callback_failure_context_supports_legacy_manifest(self):
        manifest = {
            "run_id": "legacy-run",
            "event_counts": {"callback_errors": 17},
        }
        context = auto_runner._callback_failure_context(manifest)
        self.assertEqual(context["callback_errors"], 17)
        self.assertEqual(context["callback_error_types"], {})
        self.assertIsNone(context["callback_error_artifact"])
        with self.assertRaisesRegex(RuntimeError, "UNKNOWN_LEGACY_ERROR=17"):
            auto_runner._require_clean_callbacks(manifest)

    def test_clean_callbacks_do_not_block_automatic_run(self):
        manifest = {"event_counts": {"callback_errors": 0}}
        self.assertEqual(auto_runner._callback_failure_context(manifest), {})
        self.assertIsNone(auto_runner._require_clean_callbacks(manifest))

    def test_automation_sources_have_no_order_api(self):
        root = Path(__file__).parents[1]
        auto_source = (root / "auto_runner.py").read_text()
        self.assertIn("publish_dual_track()", auto_source)
        source = auto_source + "".join(
            (root / name).read_text()
            for name in ("yuanta_keychain.py", "postprocess.py")
        )
        source += "".join(
            (root.parent / "paper_shadow_v01" / name).read_text()
            for name in (
                "runner.py", "buffered_exit.py", "comparison.py", "dual_track.py",
            )
        )
        for forbidden in ("SendStockOrder", "SendFutureOrder", "StockOrder(", "FutureOrder("):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
