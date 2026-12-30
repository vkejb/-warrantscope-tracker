"""Read sealed local evidence and emit only typed aggregate fields."""
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Asia/Taipei")
FIELDS = ("board", "disposition", "total_buy_volume", "total_sell_volume", "cumulative_volume")
ORDERS = ("actual_orders", "actual_fills", "broker_order_calls")
MIN_N = {"p50": 30, "p90": 100, "p95": 200, "p99": 1000}
DISK_LIMITS = {"CRITICAL": 10_000_000_000, "WARNING": 20_000_000_000}


def disk_alert(free):
    return next((level for level, limit in DISK_LIMITS.items() if free < limit), "OK")

NA = "NOT_ESTIMABLE"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(), parse_constant=lambda _: invalid())


def invalid():
    raise ValueError("invalid evidence")


def check(condition):
    if not condition:
        invalid()


def signed(obj, key, fields=None):
    content = {k: obj[k] for k in (fields or obj) if k != key}
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    check(hashlib.sha256(raw.encode()).hexdigest() == obj[key])
    return obj[key]


def count(n):
    check(type(n) is int and n >= 0)
    return n


def enum(value, choices):
    return value if value in choices else "UNKNOWN"


def seal(root, day):
    path = root/"stage_a_prospective_watchlist_v01/runtime/seals"/(day+".json")
    if not path.exists():
        return {"exists": False, "sha256": None}
    result = {"exists": True, "sha256": sha(path), "valid": False}
    try:
        s = read(path)
        result["identity"] = signed(s, "seal_hash", ("schema_version","signal_date","setup","mode",
            "stocks","model_hash","model_spec_hash","config_hash","input_hash","eligible_stock_count"))
        check(re.fullmatch("[0-9a-f]{64}",s["config_hash"]))
        result["config_hash"] = s["config_hash"]
        result["valid"] = (s["signal_date"] == day and len(s["stocks"]) == 30 and
                           all(s[k] == 0 for k in ("actual_orders","actual_fills","broker_connections")))
    except (ValueError, KeyError, TypeError):
        pass
    return result


def latency(n, stats=None):
    count(n)
    return dict(n=n, **{k: stats[k] if stats and n >= floor and type(stats.get(k)) in (float,int)
                        and 0 <= stats[k] < 86400000 else NA for k, floor in MIN_N.items()})


def gaps(health):
    result = []
    for g in health["gaps"]:
        def when(key):
            return datetime.fromisoformat(g[key]).astimezone(TZ).isoformat(timespec="seconds") if g.get(key) else None
        result.append(dict(reason=enum(g["reason"], ("BOTH_STREAMS_SILENT","STALE_BOOKS","STALE_TRADES")),
                           start=when("start_at"), detected=when("detected_at"), resumed=when("resumed_at")))
    return result


def build(date, commit, disk, root=ROOT):
    day = date.strftime("%Y%m%d")
    runtime = root/"yuanta_intraday_shadow_v01/runtime"
    calendar = root/"shadow_daily_runner/runtime/trading_calendar.csv"
    r = dict(date=date.isoformat(), status="FAILED", git_commit=commit, disk_free_bytes=disk, disk_alert=disk_alert(disk),
             config_sha256=None, previous_session=None, today_seal=None, previous_seal=None,
             streams="UNKNOWN", gaps=[], reconnects=None, coverage=dict.fromkeys(FIELDS),
             order_counters=None, zero_orders=None, recording="NOT_READY",
             native_subscription_failures=None, g4_ms=dict(latency(0),n=None),
             failure=None, last_success="START")
    def fail(step, reason):
        r["failure"] = dict(step=step, reason=reason)
        return r
    step = "CALENDAR"
    try:
        metadata = read(calendar.with_suffix(".metadata.json"))
        check(sha(calendar) == metadata["calendar_sha256"])
        with calendar.open() as f:
            dates = [x["date"].replace("-", "") for x in csv.DictReader(f)]
        check(dates == sorted(set(dates)) and dates[0] < day and int(metadata["year"]) >= date.year)
        previous = max(d for d in dates if d < day)
        check(datetime.strptime(previous,"%Y%m%d").strftime("%Y%m%d") == previous)
        r.update(previous_session=previous, last_success=step)
        step = "SEAL"
        r.update(today_seal=seal(root, day), previous_seal=seal(root, previous))
        if day not in dates:
            r.update(status="NO_SESSION", recording="NA", streams="NO_SESSION")
            return r
        if not r["previous_seal"].get("valid"):
            return fail(step,"PREVIOUS_SEAL_MISSING_OR_INVALID")
        r["last_success"] = step
        step = "COLLECTION"
        runs = list((runtime/"runs").glob(day+"T*"))
        if len(runs) != 1:
            return fail(step,"MISSING_RUN" if not runs else "AMBIGUOUS_RUN")
        folder, = runs
        rid = folder.name
        path = folder/"run_manifest.json"
        if not path.is_file():
            return fail(step,"MANIFEST_PENDING")
        m = read(path)
        source = signed(m,"manifest_hash")
        check(m["run_id"] == rid and datetime.fromisoformat(m["started_at"]).astimezone(TZ).date() == date)
        check(m["signal_date"] == previous and m["stage_a_seal_hash"] == r["previous_seal"]["identity"])
        r["source_manifest_sha256"] = source
        health = m.get("stream_health") or {}
        r["gaps"] = gaps(health)
        r["reconnects"] = len(health["attempts"])
        counts = m["event_counts"]
        r["streams"] = ("INTERRUPTED" if r["gaps"] else "BOTH_PRESENT"
                        if counts["ticks"] and counts["books"] else "INCOMPLETE")
        r["order_counters"] = {k: count(m[k]) for k in ORDERS}
        if any(r["order_counters"].values()):
            r["zero_orders"] = False
            return fail("SAFETY","NONZERO_COUNTER")
        r["last_success"] = "MANIFEST"
        step = "RECORDING"
        def artifact(name):
            check(sha(folder/name) == m["artifacts"][name])
            return read(folder/name)
        rec = artifact("g4_recording.json")
        check(rec["run"] == rid)
        r["collector_code_sha256"] = rec["code_sha256"] if re.fullmatch("[0-9a-f]{64}",rec["code_sha256"]) else None
        native = rec.get("native")
        if native:
            r["native_subscription_failures"] = count(native["counts"].get("subscription_failures",0))
        c = rec["counts"]
        for k in FIELDS:
            n, denom = count(c.get(k,0)), count(c.get(k+"_expected",0))
            check(n <= denom)
            r["coverage"][k] = n/denom if denom else None
        obs = artifact("realtime_expanded_shadow_summary.json")
        check(obs["run_id"] == rid)
        r["zero_orders"] = all(count(obs[k]) == 0 for k in ORDERS)
        if not r["zero_orders"]:
            return fail("SAFETY","NONZERO_COUNTER")
        probe = artifact("g4_traces.json")
        n = sum(bool(x["mock"]) for x in probe["traces"])
        r["g4_ms"] = latency(n)
        if m["status"] == "PARTIAL_SESSION" or r["gaps"]:
            r["status"] = "PARTIAL_SESSION"
            return fail("WATCHDOG", enum(health.get("failure"), ("QUOTE_RECOVERY_EXHAUSTED",
                        "PRIOR_QUOTE_CONNECTION_CLOSE_UNCONFIRMED","QUOTE_RECOVERY_IDENTITY_CHANGED"))
                        if health.get("failure") else "COLLECTION_GAP")
        check(m["status"] == "COMPLETE" and r["streams"] == "BOTH_PRESENT")
        r["last_success"] = "COLLECTION"
        step = "AUDIT"
        audit = runtime/"g4"/rid
        if not (audit/"run_manifest.json").exists():
            return fail(step,"AUDIT_PENDING")
        chain = read(audit/"run_manifest.json")
        session = read(runtime/"session_analyses"/rid/"session_manifest.json")
        check(chain["session"] == signed(session,"analysis_hash") and chain["source"] == source
              and chain["summary"] == sha(audit/"summary.json") and chain["code"] == r["collector_code_sha256"]
              and session["source_manifest_hash"] == source and session["source_run_id"] == rid
              and session["session_date"] == day and session["coverage_status"] == "FULL_SESSION")
        s = read(audit/"summary.json")
        check(s["run"] == rid and s["source_manifest_hash"] == source and s["session"] == day
              and s["field_coverage"] == r["coverage"] and all(s["counters"][k] == [0,0] for k in ORDERS))
        stats = s["latency_ms"]["decision_to_mock_boundary"]
        check(n == stats["n"] == s["ready"])
        if s["local_timing"] == "OBSERVED":
            r["g4_ms"] = latency(n,stats)
        r.update(status="FULL_SESSION",last_success=step,recording=enum(s["recording"],("PASS","NOT_READY")))
        if r["recording"] != "PASS":
            return fail("RECORDING","COVERAGE_OR_QUALITY_NOT_READY")
        if not r["today_seal"].get("valid"):
            return fail("EOD_SEAL","SEAL_PENDING_OR_INVALID")
        return r
    except (OSError, KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError):
        return fail(step,"MISSING_OR_INVALID_EVIDENCE")


def markdown(r):
    def pct(x):
        return "NA" if x is None else f"{100*x:.3f}%"
    def show(s):
        return "無" if not s or not s["exists"] else ("有效" if s["valid"] else "異常")+" "+s["sha256"]
    c, t, f = r["coverage"], r["g4_ms"], r["failure"]
    issue = f["step"]+" / "+f["reason"] if f else "無"
    events = "\n".join(f"- {g['reason']} {g['start']} → {g['resumed'] or '未恢復'}（{g['detected']} 偵測）" for g in r["gaps"])
    return (f"""# {r['date']} · {r['status']}

|項目|結果|
|---|---|
|錄製／雙流／重連次數|{r['recording']} / {r['streams']} / {r['reconnects']}|
|板別／處置|{pct(c['board'])} / {pct(c['disposition'])}|
|原生總買／總賣／累計|{' / '.join(pct(c[k]) for k in FIELDS[2:])}|
|原生量訂閱失敗次數|{r["native_subscription_failures"]}|
|零委託、成交及下單呼叫|{r['zero_orders']}|
|G4 本機 n / p50 / p90 / p95 / p99（ms）|{t['n']} / {t['p50']} / {t['p90']} / {t['p95']} / {t['p99']}|
|當日 seal|{show(r['today_seal'])}|
|前一交易日 {r['previous_session']} seal|{show(r['previous_seal'])}|
|異常／最後成功步驟|{issue} / {r['last_success']}|
|磁碟告警|{r['disk_alert']}|
|可用磁碟 bytes|{r['disk_free_bytes']}|
|程式版本|{r['git_commit']}|
|設定 SHA-256|{r['config_sha256']}|

{events}
""").replace("None", "NA")
