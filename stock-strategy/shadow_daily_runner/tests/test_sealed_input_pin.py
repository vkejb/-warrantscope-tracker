from dataclasses import asdict, replace
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from prospective_shadow_v01.market_data_provider import ExistingDailyDataProvider
from shadow_daily_runner.config import CFG
from shadow_daily_runner.pipeline import PreparedInputs
from shadow_daily_runner.runner import _pin_sealed_scan_inputs, attempt


class SealedInputPinTests(unittest.TestCase):
    def test_refreshed_official_archive_uses_original_sealed_input(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            cfg = replace(CFG, runtime_dir=base / "runtime", shadow_store_dir=base / "store")
            cfg.clean_dir.mkdir(parents=True)
            cfg.shadow_store_dir.mkdir()
            old = cfg.clean_dir / "weekly_2026_W51_official_through_20261215_old.zip"
            new = cfg.clean_dir / "weekly_2026_W51_official_through_20261215_new.zip"
            old.write_bytes(b"original sealed official archive")
            new.write_bytes(b"later official refresh")
            calendar = base / "calendar.csv"
            calendar.write_text("date\n2026-12-15\n")
            manifest = ExistingDailyDataProvider([old], trading_calendar_path=calendar)._manifest()
            expected = hashlib.sha256(json.dumps(
                [asdict(row) for row in manifest], ensure_ascii=False,
                sort_keys=True, separators=(",", ":"),
            ).encode()).hexdigest()
            with (cfg.shadow_store_dir / "prospective_scan_log.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["signal_date", "scan_status", "input_manifest_hash", "record_hash"])
                writer.writeheader()
                writer.writerow({"signal_date": "20261215", "scan_status": "COMPLETE", "input_manifest_hash": expected, "record_hash": "sealed"})
            prepared = PreparedInputs(
                target_date="20261215", trading_day=True, ready=True,
                archives=(new,), calendar_path=calendar,
                audit_path=base / "audit.json", audit={},
            )
            pinned, evidence = _pin_sealed_scan_inputs("20261215", prepared, cfg)
            self.assertEqual(pinned.archives, (old,))
            self.assertEqual(evidence["input_manifest_hash"], expected)
            with patch("shadow_daily_runner.runner._run_json", return_value={
                "status": {"actual_orders": 0, "actual_fills": 0, "broker_connections": 0}
            }) as run_command, patch(
                "shadow_daily_runner.runner._postseal_notifications",
                return_value={"status": "SEALED"},
            ):
                result = attempt(
                    now=datetime(2026, 12, 15, 15, 50, tzinfo=ZoneInfo("Asia/Taipei")),
                    cfg=cfg, prepare=lambda **_kwargs: prepared,
                )
            self.assertEqual(result["status"], "N_SEALED_STAGE_A_RECOVERY")
            self.assertEqual(run_command.call_count, 1)
            self.assertIn("status", run_command.call_args.args[0])
            self.assertEqual(result["outcome_update_mode"], "NOT_RERUN_IN_POSTSEAL_RECOVERY")
            old.unlink()
            with self.assertRaisesRegex(RuntimeError, "unavailable or ambiguous"):
                _pin_sealed_scan_inputs("20261215", prepared, cfg)


if __name__ == "__main__":
    unittest.main()
