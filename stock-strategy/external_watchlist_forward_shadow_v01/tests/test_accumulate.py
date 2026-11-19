from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from external_watchlist_forward_shadow_v01.accumulate import accumulate


class AccumulateTests(unittest.TestCase):
    def _run(self, root: Path, session: str, run_id: str, *, mode: str, eligible: str) -> None:
        run = root / session / run_id
        run.mkdir(parents=True)
        (run / "daily_report.json").write_text(json.dumps({
            "session": session, "mode": mode, "quality": {"forward_sample_eligibility": eligible},
        }))
        (run / "run_manifest.json").write_text("{}")

    def test_only_unique_complete_forward_days_are_included(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runtime, output = root / "runtime", root / "output"
            self._run(runtime, "20261120", "A", mode="FORWARD", eligible="ELIGIBLE_COMPLETE_FORWARD_SAMPLE")
            self._run(runtime, "20261119", "REPLAY", mode="REPLAY_VALIDATION_NOT_FORWARD", eligible="NOT_ELIGIBLE")
            _path, summary = accumulate(runtime, output)
            self.assertEqual(summary["complete_forward_day_count"], 1)
            self.assertEqual(summary["included_sessions"], ["20261120"])
            self.assertEqual(summary["status"], "COLLECTING_UNTIL_20_COMPLETE_DAYS")

    def test_duplicate_eligible_day_is_not_cherry_picked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runtime, output = root / "runtime", root / "output"
            for run_id in ("A", "B"):
                self._run(runtime, "20261120", run_id, mode="FORWARD", eligible="ELIGIBLE_COMPLETE_FORWARD_SAMPLE")
            _path, summary = accumulate(runtime, output)
            self.assertEqual(summary["complete_forward_day_count"], 0)
            self.assertEqual(summary["duplicate_eligible_sessions"], ["20261120"])


if __name__ == "__main__":
    unittest.main()
