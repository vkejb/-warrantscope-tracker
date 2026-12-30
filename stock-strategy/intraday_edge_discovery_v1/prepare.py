from pathlib import Path
import os, json, hashlib, subprocess, concurrent.futures as cf
import numpy as np
from yuanta_intraday_shadow_v01.collector import canonical_bytes

P = Path("..")
R = P / "yuanta_intraday_shadow_v01/runtime"
C = Path("cache")
read = lambda p: json.loads(p.read_bytes()) if p.exists() else {}


def sha(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def day(run):
    m = read(run / "run_manifest.json")
    a = read(R / "session_analyses" / run.name / "session_manifest.json")
    w = read(run / "watchlist.json")
    out = C / run.name
    out.mkdir(exist_ok=True)
    d = dict(
        run=run.name,
        date=run.name[:8],
        status=m.get("status"),
        coverage=a.get("coverage_status"),
        gap=a.get("max_market_event_gap_seconds"),
        primary=len(w.get("stocks", [])),
        expanded=m.get("expanded_universe_count"),
        seal=w.get("signal_date"),
        spec=a.get("spec_hash"),
        manifest=m.get("manifest_hash"),
    )
    ah = a.pop("analysis_hash", None)
    d["verified"] = bool(
        m
        and sha(run / "watchlist.json") == m["artifacts"].get("watchlist.json")
        and ah == hashlib.sha256(canonical_bytes(a)).hexdigest()
        and a.get("source_manifest_hash") == m["manifest_hash"]
        and a.get("stream_coverage_pass")
        and m["status"] == "COMPLETE"
        and not m["event_counts"]["callback_errors"]
        and all(
            m.get(k) == 0
            for k in ("actual_orders", "actual_fills", "broker_order_calls")
        )
    )
    for k in (
        "ticks",
        "books",
        "market_context_ticks",
        "market_context_books",
        "expanded_ticks",
        "expanded_books",
    ):
        p = run / (k + ".jsonl.gz")
        if not p.exists() or not m:
            continue
        dest = out / (k + ".bin")
        if sha(p) != m["artifacts"].get(p.name):
            d["verified"] = False
            d[k + "_error"] = "HASH"
            continue
        with dest.open("wb") as f:
            n = int(
                subprocess.run(
                    ["cache/decode", str(p)],
                    stdout=f,
                    stderr=subprocess.PIPE,
                    check=True,
                ).stderr
            )
        d[k + "_raw"] = n
        d[k] = dest.stat().st_size // (32 if "books" in k else 36)
        if n != m["event_counts"].get(k, 0):
            d["verified"] = False
    (out / "meta.json").write_text(json.dumps(d))
    print(run.name, d["coverage"], d["verified"], d.get("expanded_ticks"), flush=True)


if __name__ == "__main__":
    C.mkdir(exist_ok=True)
    subprocess.run(
        ["clang++", "-std=c++17", "-O3", "decode.cpp", "-lz", "-o", "cache/decode"],
        check=True,
    )
    with cf.ProcessPoolExecutor(3) as pool:
        list(
            pool.map(
                day,
                [
                    r
                    for r in sorted((R / "runs").iterdir())
                    if r.is_dir()
                    and r.name[:8] < "20261230"
                    and (r / "run_manifest.json").exists()
                ],
            )
        )
