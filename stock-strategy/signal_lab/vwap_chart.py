"""Render a verified full-session archive as an offline price/VWAP chart."""
import argparse
from collections import defaultdict
from datetime import datetime, time
import gzip
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from signal_lab.vwap import IntradayVWAP
from yuanta_intraday_shadow_v01.collector import canonical_bytes, sha256_file


def render(run, output):
    manifest = json.loads((run/"run_manifest.json").read_bytes())
    coverage = json.loads((run.parent.parent/"session_analyses"/run.name/"session_manifest.json").read_bytes())
    source_hash = manifest.pop("manifest_hash")
    coverage_hash = coverage.pop("analysis_hash")
    if not (sha256(canonical_bytes(manifest)).hexdigest() == source_hash == coverage["source_manifest_hash"]
            and sha256(canonical_bytes(coverage)).hexdigest() == coverage_hash
            and coverage["source_run_id"] == manifest["run_id"] == run.name
            and manifest["status"] == "COMPLETE" and coverage["coverage_status"] == "FULL_SESSION"
            and coverage["stream_coverage_pass"] and not coverage["callback_errors"]
            and all(manifest[k] == 0 for k in ("actual_orders", "actual_fills", "broker_order_calls"))):
        raise ValueError("Verified full session required")
    watch = run/"watchlist.json"
    if sha256_file(watch) != manifest["artifacts"][watch.name]:
        raise ValueError("Watchlist hash mismatch")
    w = json.loads(watch.read_bytes())
    primary = {i["stock_id"] for i in w["stocks"]} if w.get("stage_a_quotes_enabled", True) else set()
    expanded = {i["stock_id"] for i in w.get("expanded_shadow_universe", {}).get("stocks", [])}
    series = defaultdict(IntradayVWAP)
    points = defaultdict(dict)
    taipei = ZoneInfo("Asia/Taipei")
    for stem, symbols in [("ticks", primary-{"0050"}), ("expanded_ticks", expanded-primary-{"0050"}),
                          ("market_context_ticks", {"0050"})]:
        if not symbols:
            continue
        path = run/(stem+".jsonl.gz")
        if sha256_file(path) != manifest["artifacts"][path.name]:
            raise ValueError(f"Archive hash mismatch: {path.name}")
        with gzip.open(path) as f:
            for line in f:
                q = json.loads(line)
                sym = q["stock_id"]
                if sym not in symbols or not "09:00" <= q["quote_time"] < "13:31":
                    continue
                at = datetime.fromisoformat(q["received_at"].replace("Z","+00:00")).astimezone(taipei)
                stamp = datetime.combine(at.date(), time.fromisoformat(q["quote_time"]), taipei)
                state = series[sym]
                before = state.serial
                state.observe(at, stamp, q)
                if state.valid and state.serial > before:
                    minute = at.hour*60+at.minute
                    points[sym][minute] = [minute, state.price, round(state.average,4)]
    data = {s:list(points[s].values()) for s in sorted(points) if series[s].valid}
    if not data:
        raise ValueError("No continuous trade sequences")
    html = Path(__file__).with_name("vwap_chart.html").read_text()
    output.write_text(html.replace("ARCHIVE_DATE",run.name[:8]).replace("/*DATA*/",json.dumps(data,separators=(",",":"))))
    return len(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(render(args.run,args.output))
