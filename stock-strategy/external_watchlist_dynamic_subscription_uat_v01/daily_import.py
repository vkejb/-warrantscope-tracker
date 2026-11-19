from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .planner import build_incremental_plan
from .spec import SAFETY_CONTRACT, SPEC_ID

TAIPEI = ZoneInfo("Asia/Taipei")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_result(output: Path, result: dict, source: Path | None = None) -> Path:
    output.mkdir(parents=True, exist_ok=False)
    if source is not None:
        snapshot = output / "watchlist_source.csv"
        shutil.copyfile(source, snapshot)
        result["source_sha256"] = _sha(snapshot)
    report = output / "import_result.json"
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest = {
        "spec_id": SPEC_ID, "status": result["status"],
        "artifacts": {path.name: _sha(path) for path in output.iterdir() if path.is_file()},
        "safety": result["safety"],
    }
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return output


def no_source_result(session: str, checked_at: datetime) -> dict:
    return {
        "spec_id": SPEC_ID, "status": "NO_SOURCE_POST", "session": session,
        "checked_at": checked_at.astimezone(TAIPEI).isoformat(),
        "source_path": None, "previous_day_fallback_used": False,
        "incremental_subscription_attempted": False,
        "errors": ["TODAY_WATCHLIST_NOT_PROVIDED"],
        "safety": {**SAFETY_CONTRACT, "spark_logins": 0, "subscriptions_changed": 0, "orders": 0},
    }


def _select_current_run(archive_root: Path, session: str) -> Path | None:
    candidates = sorted((archive_root / "runs").glob(f"{session}T*"))
    return candidates[-1] if candidates else None


def run_import(
    *,
    session: str,
    watchlist: Path | None,
    archive_root: Path,
    repo_root: Path,
    output_root: Path,
    checked_at: datetime,
    account_used_units: int | None = None,
    allow_replay: bool = False,
) -> tuple[Path, dict]:
    session = session.replace("-", "")
    suffix = checked_at.astimezone(TAIPEI).strftime("%Y%m%dT%H%M%S%z")
    output = output_root / session / suffix
    if watchlist is None or not watchlist.is_file():
        result = no_source_result(session, checked_at)
        return _write_result(output, result), result
    run_dir = _select_current_run(archive_root, session)
    if run_dir is None:
        result = {
            "spec_id": SPEC_ID, "status": "NOT_READY", "session": session,
            "checked_at": checked_at.astimezone(TAIPEI).isoformat(),
            "source_path": str(watchlist.resolve()), "previous_day_fallback_used": False,
            "incremental_subscription_attempted": False,
            "errors": ["CURRENT_SESSION_COLLECTOR_RUN_NOT_FOUND"],
            "safety": {**SAFETY_CONTRACT, "spark_logins": 0, "subscriptions_changed": 0, "orders": 0},
        }
        return _write_result(output, result, watchlist), result
    plan = build_incremental_plan(
        watchlist_path=watchlist,
        session=session,
        collector_run_dir=run_dir,
        repo_root=repo_root,
        planned_at=checked_at,
        account_used_units=account_used_units,
        allow_replay=allow_replay,
    )
    result = {
        "spec_id": SPEC_ID, "status": plan["status"], "session": session,
        "checked_at": checked_at.astimezone(TAIPEI).isoformat(),
        "source_path": str(watchlist.resolve()), "previous_day_fallback_used": False,
        "incremental_subscription_attempted": False,
        "collector_run_id": run_dir.name, "plan": plan,
        "errors": plan["errors"],
        "safety": {**SAFETY_CONTRACT, "spark_logins": 0, "subscriptions_changed": 0, "orders": 0},
    }
    return _write_result(output, result, watchlist), result


def main() -> int:
    parser = argparse.ArgumentParser(description="One-command watchlist import; plan-only, no SPARK calls")
    parser.add_argument("--watchlist", type=Path)
    parser.add_argument("--date", default=datetime.now(TAIPEI).strftime("%Y%m%d"))
    parser.add_argument("--archive-root", type=Path, default=Path("yuanta_intraday_shadow_v01/runtime"))
    parser.add_argument("--repo-root", type=Path, default=Path(".."))
    parser.add_argument("--output-root", type=Path, default=Path("external_watchlist_dynamic_subscription_uat_v01/import_runtime"))
    parser.add_argument("--account-used-units", type=int)
    args = parser.parse_args()
    output, result = run_import(
        session=args.date, watchlist=args.watchlist, archive_root=args.archive_root,
        repo_root=args.repo_root, output_root=args.output_root,
        checked_at=datetime.now(TAIPEI), account_used_units=args.account_used_units,
    )
    print(json.dumps({"output": str(output), "status": result["status"]}, ensure_ascii=False))
    return 0 if result["status"] in {"PLAN_READY", "READY_NO_CHANGE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
