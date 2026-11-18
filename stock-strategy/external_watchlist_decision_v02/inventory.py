from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from .research import TRADING_DATES, _full_session_run


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_inventory(archive_root: Path) -> dict:
    sessions = []
    for session in TRADING_DATES:
        run = _full_session_run(archive_root / "runs", session)
        if run is None:
            sessions.append({"date": session, "status": "NO_FULL_SESSION_RUN"})
            continue
        manifest_path = run / "run_manifest.json"
        session_path = archive_root / "session_analyses" / run.name / "session_manifest.json"
        manifest = json.loads(manifest_path.read_text())
        analysis = json.loads(session_path.read_text())
        sessions.append(
            {
                "date": session,
                "status": "FULL_SESSION",
                "run_id": run.name,
                "started_at": manifest.get("started_at"),
                "ended_at": manifest.get("ended_at"),
                "expanded_universe_count": manifest.get("expanded_universe_count"),
                "expanded_ticks": manifest.get("event_counts", {}).get("expanded_ticks"),
                "expanded_books": manifest.get("event_counts", {}).get("expanded_books"),
                "0050_ticks": manifest.get("event_counts", {}).get("market_context_ticks"),
                "0050_books": manifest.get("event_counts", {}).get("market_context_books"),
                "max_market_event_gap_seconds": analysis.get("max_market_event_gap_seconds"),
                "callback_errors": analysis.get("callback_errors"),
                "actual_orders": manifest.get("actual_orders"),
                "actual_fills": manifest.get("actual_fills"),
                "broker_order_calls": manifest.get("broker_order_calls"),
                "manifest_sha256": _sha(manifest_path),
            }
        )
    return {
        "archive_root": str(archive_root.resolve()),
        "dates": list(TRADING_DATES),
        "full_session_count": sum(row["status"] == "FULL_SESSION" for row in sessions),
        "sessions": sessions,
        "semantics": {
            "feature_cutoff": "received_at <= checkpoint",
            "exchange_time_field": "quote_time",
            "exchange_time_usage": "latency audit only",
            "tick_files": ["expanded_ticks.jsonl.gz", "market_context_ticks.jsonl.gz"],
            "book_files": ["expanded_books.jsonl.gz", "market_context_books.jsonl.gz"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build_inventory(args.archive_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
