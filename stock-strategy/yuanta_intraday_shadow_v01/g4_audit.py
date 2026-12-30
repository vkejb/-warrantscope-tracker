"""Daily G4 audit. Runs after existing session coverage validation."""
from collections import defaultdict
from hashlib import sha256
import json
from math import ceil

from .collector import canonical_bytes, sha256_file
from .g4_probe import FIELDS
from dynamic_market_scanner_shadow_v01.realtime_expanded_shadow import SUMMARY_NAME


def ratio(n, d):
    return n / d if d else None


def distribution(values):
    v = sorted(values)
    return dict(n=len(v), over_250_rate=ratio(sum(x > 250 for x in v), len(v)),
                **{f"p{p}": v[ceil(len(v)*p/100)-1] if v else None for p in (50, 90, 95, 99)})


def native_verified(native, coverage):
    from .native_volumes import FLAGS
    counts = native.get("counts", {})
    return bool(counts.get("submitted_batches") and counts["submitted_batches"] == counts.get("requested_batches")
                and len(native.get("batches", [])) == counts["submitted_batches"]
                and all(b["symbols_observed"] > 0 for b in native["batches"])
                and not counts.get("subscription_failures")
                and not counts.get("invalid") and native.get("flags") == FLAGS
                and all(native["positive"].get(k, 0) and (coverage.get(k) or 0) > .99
                        for k in FLAGS.values()))


def publish(folder, session):
    manifest = json.loads((folder/"run_manifest.json").read_text())
    digest = manifest.pop("manifest_hash")
    session = dict(session)
    session_hash = session.pop("analysis_hash")
    if sha256(canonical_bytes(session)).hexdigest() != session_hash:
        raise ValueError("session digest mismatch")
    if (sha256(canonical_bytes(manifest)).hexdigest() != digest
            or session["source_manifest_hash"] != digest
            or folder.name != manifest["run_id"] or folder.name != session["source_run_id"]
            or session["coverage_status"] != "FULL_SESSION" or manifest["status"] != "COMPLETE"):
        raise ValueError("unsealed or incomplete session")

    def read(name):
        path = folder/name
        if sha256_file(path) != manifest["artifacts"][name]:
            raise ValueError(name)
        return json.loads(path.read_text())

    rec = read("g4_recording.json")
    probe = read("g4_traces.json")
    observer = read(SUMMARY_NAME)
    if any(sha256_file(folder/name) != expected_hash for name, expected_hash in manifest["artifacts"].items()
           if name.endswith((".jsonl.gz", ".jsonl")) and ("ticks." in name or "books." in name)):
        raise ValueError("sealed stream mismatch")
    if rec["run"] != folder.name or observer["run_id"] != folder.name:
        raise ValueError("run mismatch")
    counts = rec["counts"]
    coverage = {f: ratio(counts.get(f, 0), counts.get(f+"_expected", 0)) for f in FIELDS}
    dropped = observer["dropped_events"]
    offered = observer["offered_events"]
    processed = observer["processed_events"]
    expected = sum(manifest["event_counts"][k] for k in
                   ("expanded_ticks", "expanded_books", "market_context_ticks", "market_context_books"))
    calls = {k: [source[k] for source in (manifest, observer)]
             for k in ("actual_orders", "actual_fills", "broker_order_calls")}
    stats = dict(probe["stats"])
    lags = defaultdict(list)
    ids = set()
    for trace in probe["traces"]:
        if (trace["run"] != folder.name or trace["code_sha256"] != rec["code_sha256"]
                or trace["trace_id"] in ids):
            raise ValueError("invalid trace")
        if trace["stage"] == "THREE_MINUTE_CONTINUATION" and trace["selection_id"] not in ids:
            stats["missing_selection"] = stats.get("missing_selection", 0) + 1
        ids.add(trace["trace_id"])
        if trace["mock"] is None:
            continue
        points = trace["points"]
        chain = ("callback", "enqueue", "dequeue", "evaluation_start", "trigger", "decision",
                 "assembly_start", "assembly_end", "planned_send", "mock_boundary")
        for a, b in [*zip(chain, chain[1:]), ("decision", "mock_boundary")]:
            ms = (points[b][0]-points[a][0])/1e6
            if ms < 0:
                raise ValueError("clock regression")
            lags[a+"_to_"+b].append(ms)
    n = len(lags["decision_to_mock_boundary"])
    ready = sum(bool(row.get("manual_review_ready")) for row in observer["continuation_attempts"])
    clean = (ready == n and not any(any(pair) for pair in calls.values()) and not any(stats.values())
             and observer["status"] == "VALID_SHADOW_EVIDENCE"
             and not manifest["event_counts"]["callback_errors"]
             and not any(counts.get(k) for k in ("field_errors", "callback_regressions", "trace_write_errors"))
             and expected == offered == processed > 0 and dropped == 0)
    native_ok = native_verified(rec.get("native", {}), coverage)
    summary = dict(native_status="PASS" if native_ok else "NOT_READY",
                   stream_health=manifest.get("stream_health"), run=folder.name, session=session["session_date"], source_manifest_hash=digest,
                   field_coverage=coverage, counters=calls, callback_count=counts["callbacks"],
                   drop_rate=ratio(dropped, offered+dropped), processed=processed, expected=expected,
                   callback_reversal_rate=ratio(counts.get("callback_regressions", 0), counts["callbacks"]),
                   observer_rates={k: ratio(stats.get(k, 0), processed)
                                   for k in ("reversed", "duplicate", "missing", "receive_regressions")},
                   errors=stats, ready=ready, missing_pair_rate=ratio(abs(ready-n), ready),
                   traces=len(ids), latency_ms={k: distribution(v) for k,v in lags.items()},
                   recording="PASS" if clean and native_ok and all(v == 1 for v in coverage.values()) else "NOT_READY",
                   local_timing="OBSERVED" if clean and n else "NOT_READY", actual_send="NA")
    directory = folder.parent.parent / "g4" / folder.name
    directory.mkdir(parents=True, exist_ok=False)
    with (directory/"summary.json").open("x") as stream:
        json.dump(summary, stream, indent=2, sort_keys=True)
    with (directory/"run_manifest.json").open("x") as stream:
        json.dump(dict(source=digest, session=session_hash, code=rec["code_sha256"],
                       summary=sha256_file(directory/"summary.json")), stream)
    return summary
