"""Read-only, fixed-date shadow acceptance. No replay or broker imports."""
import hashlib
import json
import sys

from cost_model_v01.evidence import ROOT, digest
from cost_model_v01.settlement_pending_v1.artifacts import publish
from yuanta_intraday_shadow_v01.collector import canonical_bytes

BASE = ROOT / "yuanta_intraday_shadow_v01/runtime"
DAYS = ("20261214", "20261215", "20261216")
FIELDS = ("board", "disposition", "total_buy_volume", "total_sell_volume", "cumulative_volume")
ZERO = ("actual_orders", "actual_fills", "broker_order_calls")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def verified(obj, key):
    data = {k: v for k, v in obj.items() if k != key}
    require(hashlib.sha256(canonical_bytes(data)).hexdigest() == obj[key], key)
    return obj[key]


def eligible(status, coverage, recording, zero):
    return int(status == "COMPLETE" and coverage == "FULL_SESSION" and recording == "PASS" and zero)


def inspect(day, log, paths):
    def load(path):
        paths.append(path)
        return json.loads(path.read_text())

    row = dict(day=day, run=None, recording_exists=False, summary_exists=False,
               coverage=None, recording=None, orders=None, fills=None, calls=None,
               **dict.fromkeys(FIELDS), offered=None, drop=None, callback_reverse=None,
               stream_reverse=None, receive_reverse=None, trace_count=None, ready_n=None,
               p50=None, p90=None, p99=None, qualified=0, reason=log.get("reason"),
               log_sha256=hashlib.sha256(canonical_bytes(log)).hexdigest())
    folders = list((BASE/"runs").glob(day+"T*"))
    if not folders:
        require(log["status"] == "FAILED" and not list((BASE/"g4").glob(day+"T*")), day)
        return row
    folder, = folders
    rid = folder.name
    m = load(folder/"run_manifest.json")
    source = verified(m, "manifest_hash")
    require(m["run_id"] == rid and log.get("run_id", rid) == rid, rid)
    for name, sha in m["artifacts"].items():
        require(digest(folder/name) == sha, name)

    def artifact(name):
        require(name in m["artifacts"], name)
        return load(folder/name)

    rec = artifact("g4_recording.json")
    obs = artifact("realtime_expanded_shadow_summary.json")
    traces = artifact("g4_traces.json")
    require(rec["run"] == obs["run_id"] == rid, rid)
    counts, stats = rec["counts"], traces["stats"]
    for k in ZERO:
        require(m[k] == obs[k] == log[k], k)
    rates = {f: counts.get(f, 0)/counts[f+"_expected"] for f in FIELDS}
    ready = sum(bool(x.get("manual_review_ready")) for x in obs["continuation_attempts"])
    require(ready == sum(bool(x["mock"]) for x in traces["traces"]), "pair mismatch")
    processed = obs["processed_events"]
    row.update(run=rid, recording_exists=True, **rates, orders=m["actual_orders"],
               fills=m["actual_fills"], calls=m["broker_order_calls"], offered=obs["offered_events"],
               drop=obs["dropped_events"]/(obs["offered_events"]+obs["dropped_events"]),
               callback_reverse=counts.get("callback_regressions", 0)/counts["callbacks"],
               stream_reverse=stats.get("reversed", 0)/processed,
               receive_reverse=stats.get("receive_regressions", 0)/processed,
               trace_count=len(traces["traces"]), ready_n=ready)
    audit = BASE/"g4"/rid
    if m["status"] == "PARTIAL_SESSION":
        gap, = artifact("quote_health.json")["gaps"]
        require(not (audit/"summary.json").exists() and not gap["resumed_at"], rid)
        row.update(coverage=m["status"], reason=gap["reason"]+" "+gap["detected_at"])
        return row
    session = load(BASE/"session_analyses"/rid/"session_manifest.json")
    chain = load(audit/"run_manifest.json")
    s = load(audit/"summary.json")
    require(chain["summary"] == digest(audit/"summary.json") and
            chain["source"] == source == session["source_manifest_hash"] == s["source_manifest_hash"]
            and chain["session"] == verified(session, "analysis_hash")
            and chain["code"] == rec["code_sha256"] and s["run"] == session["source_run_id"] == rid
            and s["session"] == session["session_date"] == day, "linkage")
    latency = s["latency_ms"]["decision_to_mock_boundary"]
    require(rates == s["field_coverage"] and s["ready"] == latency["n"] == ready and
            row["callback_reverse"] == s["callback_reversal_rate"] and row["drop"] == s["drop_rate"]
            and row["stream_reverse"] == s["observer_rates"]["reversed"]
            and row["receive_reverse"] == s["observer_rates"]["receive_regressions"]
            and all(s["counters"][k] == [m[k], obs[k]] for k in ZERO), "summary mismatch")
    row.update(summary_exists=True, coverage=session["coverage_status"], recording=s["recording"],
               reason=",".join(k for k in rates if rates[k] < 1),
               qualified=eligible(m["status"], session["coverage_status"], s["recording"],
                                  all(m[k] == 0 for k in ZERO)),
               **{k: latency[k] for k in ("p50", "p90", "p99")})
    return row


def main(out):
    paths = [ROOT/"claude_handoff"/name for name in
             ("2026-12-14_deploy_review_next.md", "2026-12-16_audit_two_sessions.md")]
    paths.extend(ROOT/"yuanta_intraday_shadow_v01"/name for name in ("collector.py", "g4_audit.py"))
    logs = [r for r in map(json.loads, (BASE/"automatic_runs.jsonl").read_text().splitlines())
            if r["date"] in DAYS and r["status"] in ("COMPLETE", "FAILED")]
    rows = []
    for day in DAYS:
        log, = [r for r in logs if r["date"] == day]
        rows.append(inspect(day, log, paths))
    total = sum(r["qualified"] for r in rows)
    report = f"# G1 合格日 {total}/5 · 2026-12-14 至 16\n\n"
    report += """日期|recording 檔／summary|場次／錄製驗收|板別／處置 %|總買／總賣／累計 %|委託／成交／下單呼叫|拒收 %|逆序 %¹|全部 trace／ready n|本機 p50／90／99 ms|計日
---|---|---|---|---|---|---|---|---|---|---:
"""
    for r in rows:
        def values(keys, scale=1):
            return "/".join("NA" if r[k] is None else f"{r[k]*scale:g}" for k in keys)
        cells = [r["day"][4:], "/".join("有" if r[k] else "無" for k in ("recording_exists","summary_exists")),
                 (r["coverage"] or "FAILED")+"/"+(r["recording"] or "NA"),
                 values(FIELDS[:2],100), values(FIELDS[2:],100), values(("orders","fills","calls")),
                 values(["drop"],100), values(("callback_reverse","stream_reverse","receive_reverse"),100),
                 values(("trace_count","ready_n")), values(("p50","p90","p99")), str(r["qualified"])]
        report += "|".join(cells)+"\n"
    report += """
- 12/14 FULL_SESSION，三項原生量覆蓋均為 0%，recording NOT_READY。板別齊全不證明單位。
- 12/15 08:50 Stage A 需 12/14，僅有 12/11。啟動失敗，缺封存及 summary。
- 12/16 12:24:01 BOTH_STREAMS_SILENT，未恢復，部分場僅作診斷，排除計日。
- ¹ callback 單調鐘／各流序號／observer 接收時間。拒收僅計 observer，無法量上游掉包。處置 UNKNOWN 不納入 G1。
- 有效本機延遲樣本 0，實際送單 NA。G1 未觸發，EXP-102 未改，EXP-201–207 凍結。
"""
    publish(out, "cost_model_v01.session_audit_20261216", paths, rows,
            dict(qualified=total, target=5, sessions=rows), report)


if __name__ == "__main__":
    main(sys.argv[1])
