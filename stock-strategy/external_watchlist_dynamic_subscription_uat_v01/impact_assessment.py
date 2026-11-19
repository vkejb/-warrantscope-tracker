from __future__ import annotations

import json
from pathlib import Path


QUOTE_FILES = (
    "ticks.jsonl.gz", "books.jsonl.gz", "expanded_ticks.jsonl.gz",
    "expanded_books.jsonl.gz", "market_context_ticks.jsonl.gz",
    "market_context_books.jsonl.gz",
)


def assess(run_dir: Path, ladder: tuple[int, ...] = (3, 5, 8)) -> dict:
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    symbols = int(manifest["subscription_count"])
    counts = manifest["event_counts"]
    events = sum(int(counts.get(name.removesuffix(".jsonl.gz"), 0)) for name in QUOTE_FILES)
    compressed_bytes = sum((run_dir / name).stat().st_size for name in QUOTE_FILES)
    projections = []
    for additional in ladder:
        fraction = additional / symbols
        projections.append({
            "additional_symbols": additional,
            "estimated_callback_increase_percent": fraction * 100,
            "estimated_additional_events": round(events * fraction),
            "estimated_additional_compressed_bytes": round(compressed_bytes * fraction),
            "function_units_added": additional * 2,
        })
    return {
        "mode": "UNIFORM_PER_SYMBOL_ESTIMATE_NOT_LIVE_UAT",
        "source_run_id": run_dir.name,
        "baseline_symbols": symbols,
        "baseline_quote_events": events,
        "baseline_compressed_bytes": compressed_bytes,
        "projections": projections,
        "shared_path_risks": [
            "Callbacks share the collector callback thread.",
            "All gzip writes share AppendOnlyRun._lock and flush every 100 events.",
            "High-activity external symbols can exceed the uniform estimate.",
            "Formal LONG delay impact requires approved same-session measurement.",
        ],
    }
