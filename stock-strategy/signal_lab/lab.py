"""Independent one-lot signal research from the collector's read-only tick streams."""
import argparse
from collections import deque
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
from pathlib import Path
import time
import zlib

HERE = Path(__file__).resolve().parent
RUNS = HERE.parent / "yuanta_intraday_shadow_v01/runtime/runs"
TAIPEI = timezone(timedelta(hours=8))
RULES = {"全部訊號": lambda r: True, "價差 ≤ 15 bp": lambda r: r["spread"] <= 15,
         "動能 ≥ 0.8%": lambda r: abs(r["move"]) >= 0.8}


def rate(rows):
    return sum(r["net"] > 0 for r in rows) / len(rows) if rows else None


class Symbol:
    def __init__(self):
        self.history = deque()
        self.pending = []
        self.zone = 0
        self.last = None

    def tick(self, t, bid, ask, price, symbol, name, rows, opening):
        if self.last is not None and t < self.last:
            return
        self.last = t
        for r in self.pending[:]:
            age = t - r["ts"]
            sign = 1 if r["side"] == "多" else -1
            if r["entry"] is None:
                if age <= 0:
                    continue
                if age > 5:
                    r["status"] = "缺進場報價"
                else:
                    r.update(entry=ask if sign == 1 else bid, entered=t, status="持倉中")
                    continue
            elif t < r["entered"] + 300:
                continue
            elif t <= r["entered"] + 310:
                a, b = r["entry"], bid if sign == 1 else ask
                cost = max(20, round(a * 1000 * .000855)) + max(20, round(b * 1000 * .000855))
                tax = int((b if sign == 1 else a) * 1000 * .0015)
                r.update(exit=b, exited=t, net=round(sign * (b-a)*1000-cost-tax, 2), status="已平倉")
            else:
                r["status"] = "缺出場報價"
            self.pending.remove(r)
        h = self.history
        while len(h) >= 2 and h[1][0] <= t-60:
            h.popleft()
        if h and 60 <= t-h[0][0] <= 65 and opening+60 <= t <= opening+4*3600+20*60:
            move = (price/h[0][1]-1)*100
            zone = 1 if move >= .5 else -1 if move <= -.5 else 0
            if zone and zone != self.zone:
                row = dict(ts=t, symbol=symbol, name=name, side="多" if zone>0 else "空",
                           spread=(ask-bid)*20000/(bid+ask), move=move, status="待進場",
                           entry=None, exit=None, net=None)
                rows.append(row)
                self.pending.append(row)
            self.zone = zone
        else:
            self.zone = 0
        h.append((t,price))


class Stream:
    def __init__(self, path, symbols):
        self.path, self.symbols = path, symbols
        self.offset = 0
        self.decoder = zlib.decompressobj(31)
        self.partial = b""
        self.digest = hashlib.sha256()

    def lines(self):
        if not self.path.exists():
            return
        with self.path.open("rb") as f:
            f.seek(self.offset)
            while chunk := f.read(65536):
                self.offset += len(chunk)
                self.digest.update(chunk)
                parts = (self.partial + self.decoder.decompress(chunk)).split(b"\n")
                self.partial = parts.pop()
                yield from parts


class Session:
    def __init__(self, path):
        self.path = path
        w = json.loads((path/"watchlist.json").read_text())
        primary = {s["stock_id"] for s in w["stocks"]} if w.get("stage_a_quotes_enabled", True) else set()
        expanded = {s["stock_id"] for s in w.get("expanded_shadow_universe",{}).get("stocks",[])}
        self.streams = [Stream(path/(stem+"ticks.jsonl.gz"), ids) for stem, ids in
                        [("",primary), ("expanded_",expanded-primary)] if ids]
        self.symbols = {}
        self.rows = []
        self.date = path.name[:8]
        start = datetime.strptime(self.date,"%Y%m%d").replace(hour=9,tzinfo=TAIPEI)
        self.opening = start.timestamp()
        self.closed = False

    def refresh(self):
        manifest = self.path/"run_manifest.json"
        m = json.loads(manifest.read_text()) if manifest.exists() else {}
        for s in self.streams:
            for line in s.lines():
                q = json.loads(line)
                symbol = q["stock_id"]
                if symbol not in s.symbols:
                    continue
                stamp = datetime.fromisoformat(q["received_at"].replace("Z","+00:00"))
                t = stamp.timestamp()
                if not self.opening <= t <= self.opening + 16200:
                    continue
                clock = q.get("quote_time","")
                try:
                    secs = int(clock[:2])*3600 + int(clock[3:5])*60 + float(clock[6:])
                    lag = t-self.opening+32400-secs
                    bid, ask, price = (float(q[k]) for k in ("buy_price","sell_price","deal_price"))
                    if not (0 <= lag <= 5 and 0 < bid <= ask and price > 0 and
                            math.isfinite(ask+price) and float(q["deal_volume"]) > 0):
                        continue
                except (ValueError,TypeError,KeyError):
                    continue
                if symbol not in self.symbols:
                    self.symbols[symbol] = Symbol()
                self.symbols[symbol].tick(t,bid,ask,price,symbol,q.get("stock_name",""),self.rows,self.opening)
        if m.get("ended_at"):
            if m.get("status") != "COMPLETE" or any(m.get(k) != 0 for k in ("actual_orders","actual_fills","broker_order_calls")):
                raise ValueError(f"{self.path.name}: source session incomplete or order counters invalid")
            unsigned = {k:v for k,v in m.items() if k != "manifest_hash"}
            if hashlib.sha256(json.dumps(unsigned, sort_keys=True, ensure_ascii=False, separators=(",",":")).encode()).hexdigest() != m["manifest_hash"]:
                raise ValueError(f"{self.path.name}: manifest hash mismatch")
            for s in self.streams:
                if not s.decoder.eof or s.partial or s.digest.hexdigest() != m["artifacts"].get(s.path.name):
                    raise ValueError(f"{s.path.name}: incomplete or hash mismatch")
            if hashlib.sha256((self.path/"watchlist.json").read_bytes()).hexdigest() != m["artifacts"]["watchlist.json"]:
                raise ValueError("watchlist hash mismatch")
            for state in self.symbols.values():
                for row in state.pending:
                    row["status"] = "缺進場報價" if row["entry"] is None else "缺出場報價"
            self.closed = True


def report(sessions):
    rows, prior, policies, coverage = [], [], [], []
    for session in sessions:
        coverage.append([session.date,len(session.symbols),sum(len(s.symbols) for s in session.streams),session.closed])
        for side in ("多","空"):
            train = [r for r in prior if r["side"] == side and r["net"] is not None]
            policy = "全部訊號"
            best = rate(train)
            if len({r["date"] for r in train}) >= 2:
                for name, check in RULES.items():
                    kept = [r for r in train if check(r)]
                    if len(kept) >= max(50,len(train)*.25) and rate(kept) > best:
                        policy, best = name, rate(kept)
            policies.append([session.date,side,policy,len(train)])
            for r in session.rows:
                if r["side"] == side:
                    r.update(date=session.date,keep=RULES[policy](r))
                    rows.append(r)
        if session.closed:
            prior.extend(session.rows)
    return dict(rows=sorted(rows,key=lambda r:r["ts"],reverse=True),coverage=coverage,policies=policies)


def publish(sessions, output):
    data = json.dumps(report(sessions),ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    html = (HERE/"page.html").read_text().replace("/*REPORT*/",data)
    output.parent.mkdir(parents=True,exist_ok=True)
    tmp = output.with_suffix(".tmp")
    tmp.write_text(html)
    tmp.replace(output)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sessions",nargs="*",type=Path)
    parser.add_argument("--since", default="20261125", help="first research date (YYYYMMDD)")
    parser.add_argument("--runs",type=Path,default=RUNS)
    parser.add_argument("--output",type=Path,default=Path.home()/"Downloads/台股多空訊號研究.html")
    parser.add_argument("--follow",action="store_true",help="poll active collector runs and publish updates")
    args = parser.parse_args()
    sessions = []
    while True:
        paths = sorted(args.sessions or [p for p in args.runs.glob("*/watchlist.json")
                                       if p.parent.name[:8] >= args.since and
                                       (p.parent/"expanded_ticks.jsonl.gz").exists()])
        if not args.sessions:
            paths = [p.parent for p in paths]
        if not paths:
            parser.error("no collector sessions found")
        if len({p.name[:8] for p in paths}) != len(paths):
            parser.error("multiple runs on one date: select one verified run per day explicitly")
        changed = False
        for path in paths:
            session = next((s for s in sessions if s.path == path),None)
            if session is None:
                session = Session(path)
                sessions.append(session)
            if not session.closed:
                session.refresh()
                changed = True
        if changed:
            publish(sessions,args.output)
            print(args.output,flush=True)
        if not args.follow:
            break
        time.sleep(5)


if __name__ == "__main__":
    main()
