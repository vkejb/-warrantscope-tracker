from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .planner import build_incremental_plan

TAIPEI = ZoneInfo("Asia/Taipei")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline plan only; never connects to SPARK")
    parser.add_argument("--date", required=True)
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--collector-run-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--account-used-units", type=int)
    parser.add_argument("--allow-replay", action="store_true")
    parser.add_argument("--as-of")
    args = parser.parse_args()
    planned_at = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(TAIPEI)
    result = build_incremental_plan(
        watchlist_path=args.watchlist,
        session=args.date,
        collector_run_dir=args.collector_run_dir,
        repo_root=args.repo_root,
        planned_at=planned_at,
        account_used_units=args.account_used_units,
        allow_replay=args.allow_replay,
    )
    args.output.mkdir(parents=True, exist_ok=False)
    report = args.output / "incremental_plan.json"
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.output / "manifest.json").write_text(json.dumps({
        "status": result["status"], "artifacts": {report.name: _sha(report)},
        "safety": result["safety"],
    }, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "status": result["status"]}, ensure_ascii=False))
    return 0 if result["status"] in {"PLAN_READY", "READY_NO_CHANGE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
