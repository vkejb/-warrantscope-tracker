"""Public notices only. Never reuse yesterday's receipt on failure."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import subprocess

from cash_short_intraday_research_v01.evidence_followup_v01.eligibility_audit import interval, roc_day

TZ = timezone(timedelta(hours=8))


def parse(table, start, end):
    title = table.get("title2") or table["title"]
    for d in (start, end):
        if f"{d.year-1911}/{d:%m/%d}" not in title:
            raise ValueError("notice period mismatch")
    if not table["data"]:
        raise ValueError("empty response")
    events, unknown = [], set()
    for values in table["data"]:
        row = dict(zip(table["fields"], values))
        symbol = row["證券代號"].strip()
        notice = roc_day(row["公布日期"])
        first, last = interval(row.get("處置起迄時間") or row.get("處置起訖時間"))
        if not symbol and row.get("處置內容") == "本日無處置資料":
            continue
        if not symbol:
            raise ValueError("missing symbol")
        if not (notice and first and last and first <= last):
            unknown.add(symbol)
            continue
        if notice <= end.strftime("%Y%m%d") and first <= end.strftime("%Y%m%d") <= last:
            events.append([symbol, notice, first, last])
    return events, sorted(unknown)


def snapshot(day):
    start = day - timedelta(days=120)
    urls = {
        "TWSE": "https://www.twse.com.tw/rwd/zh/announcement/punish"
                f"?response=json&startDate={start:%Y%m%d}&endDate={day:%Y%m%d}",
        "TPEX": "https://www.tpex.org.tw/www/zh-tw/bulletin/disposal"
                f"?startDate={start:%Y/%m/%d}&endDate={day:%Y/%m/%d}&response=json",
    }

    def query(market):
        result = dict(url=urls[market], status="UNKNOWN")
        try:
            raw = subprocess.check_output(
                ["/usr/bin/curl", "-q", "-fsS", "--max-time", "5", urls[market]], timeout=6)
            data = json.loads(raw)
            table = data if market == "TWSE" else data["tables"][0]
            result.update(sha256=sha256(raw).hexdigest(), rows=len(table["data"]))
            events, unknown = parse(table, start, day)
            result.update(status="OK", active=events, unknown=unknown)
        except Exception as exc:
            result["error"] = type(exc).__name__
        result["received_at"] = datetime.now(TZ).isoformat()
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(zip(urls, pool.map(query, urls)))
