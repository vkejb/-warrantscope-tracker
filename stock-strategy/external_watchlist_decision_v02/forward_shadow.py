from __future__ import annotations

import argparse
import hashlib
import json
import time as clock
import zlib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .decision_engine import evaluate_checkpoint
from .research import CHECKPOINTS, _checkpoint, load_watchlist

TAIPEI = ZoneInfo("Asia/Taipei")


def _events(path: Path, wanted: set[str]) -> list[dict]:
    if not path.exists():
        return []
    try:
        # zlib exposes already-flushed members even while the collector has not
        # written the gzip footer. gzip.open() raises EOFError in that valid live
        # state and would otherwise discard the entire checkpoint snapshot.
        raw = path.read_bytes()
        decoded = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw).decode("utf-8")
        rows = []
        for line in decoded.splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(row.get("stock_id")) in wanted:
                rows.append(row)
        return rows
    except (OSError, UnicodeDecodeError, zlib.error):
        # The collector may be between compressed flushes. The checkpoint fails
        # closed if no complete readable records are available.
        return []


def _today_run(archive_root: Path, session: str) -> Path | None:
    candidates = sorted((archive_root / "runs").glob(f"{session}T*"), key=lambda path: path.name)
    return candidates[-1] if candidates else None


def run_checkpoint(*, session: str, checkpoint_value: str, watchlist: list[dict], archive_root: Path) -> dict:
    checkpoint = _checkpoint(session, checkpoint_value)
    run = _today_run(archive_root, session)
    evaluated_at = datetime.now(TAIPEI)
    if run is None:
        decisions = [
            {
                "stock_id": row["stock_id"], "checkpoint": checkpoint.isoformat(),
                "decision": "MISSING_DATA", "candidate_direction": "NONE",
                "executable": False, "short_eligibility": row["short_eligibility"],
                "quality_score": None, "features": {}, "reasons": ["TODAY_RUN_NOT_FOUND"],
            }
            for row in watchlist
        ]
        run_id = None
    else:
        wanted = {row["stock_id"] for row in watchlist}
        ticks = _events(run / "expanded_ticks.jsonl.gz", wanted)
        books = _events(run / "expanded_books.jsonl.gz", wanted)
        benchmark = _events(run / "market_context_ticks.jsonl.gz", {"0050"})
        ticks_by = {stock_id: [row for row in ticks if str(row.get("stock_id")) == stock_id] for stock_id in wanted}
        books_by = {stock_id: [row for row in books if str(row.get("stock_id")) == stock_id] for stock_id in wanted}
        decisions = [
            evaluate_checkpoint(
                stock_id=row["stock_id"], checkpoint=checkpoint,
                stock_ticks=ticks_by[row["stock_id"]], stock_books=books_by[row["stock_id"]],
                benchmark_ticks=benchmark, short_eligibility=row["short_eligibility"],
            )
            for row in watchlist
        ]
        run_id = run.name
    eligible = sorted(
        (row for row in decisions if row["executable"]),
        key=lambda row: row["quality_score"], reverse=True,
    )
    chosen = {row["stock_id"] for row in eligible[:3]}
    for row in decisions:
        row["priority_selected"] = row["stock_id"] in chosen
    return {
        "session": session,
        "checkpoint": checkpoint_value,
        "checkpoint_at": checkpoint.isoformat(),
        "evaluated_at": evaluated_at.isoformat(),
        "evaluation_lag_seconds": (evaluated_at - checkpoint).total_seconds(),
        "source_run_id": run_id,
        "decisions": decisions,
        "selected": sorted(chosen),
        "actual_orders": 0,
        "actual_fills": 0,
        "broker_order_calls": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Tail the existing collector archive; never starts SPARK")
    parser.add_argument("--date", required=True, help="YYYYMMDD")
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--allow-replay", action="store_true", help="Allow running after a checkpoint for local validation")
    args = parser.parse_args()
    rows = [row for row in load_watchlist(args.watchlist) if row["date"] == args.date]
    if len(rows) != 10:
        raise SystemExit(f"expected exactly 10 rows for {args.date}, got {len(rows)}")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    log_path = args.output_dir / "checkpoint_decisions.jsonl"
    snapshots = []
    for checkpoint_value in CHECKPOINTS:
        target = _checkpoint(args.date, checkpoint_value)
        now = datetime.now(TAIPEI)
        if now > target and not args.allow_replay:
            raise SystemExit(f"checkpoint {checkpoint_value} already passed; refusing retrospective forward label")
        while datetime.now(TAIPEI) < target:
            clock.sleep(min(1.0, (target - datetime.now(TAIPEI)).total_seconds()))
        snapshot = run_checkpoint(
            session=args.date, checkpoint_value=checkpoint_value, watchlist=rows,
            archive_root=args.archive_root,
        )
        snapshot_path = args.output_dir / f"checkpoint_{checkpoint_value.replace(':', '')}.json"
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(snapshot, ensure_ascii=False, sort_keys=True) + "\n")
        snapshots.append(snapshot_path)
    manifest = {
        "mode": "FORWARD_SHADOW_EXISTING_ARCHIVE_ONLY",
        "date": args.date,
        "watchlist_sha256": hashlib.sha256(args.watchlist.read_bytes()).hexdigest(),
        "artifacts": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in [*snapshots, log_path]},
        "actual_orders": 0,
        "actual_fills": 0,
        "broker_order_calls": 0,
        "spark_connection_opened": False,
    }
    (args.output_dir / "forward_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
