"""Quote-only research replay using WarrantScope's intraday strategy."""
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, time as clock
from hashlib import sha256
from heapq import merge
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from signal_lab.lab import Stream
from dynamic_market_scanner_shadow_v01.realtime_expanded_shadow import (
    POLICY, POLICY_HASH, PASS_REASONS, VOLUME_CONFIG, evaluate_volume_gate,
)
from yuanta_intraday_shadow_v01.collector import canonical_bytes
from yuanta_intraday_shadow_v01.direction_follow_backtest import SPEC, _exit_quote, _projected_net_pnl
from yuanta_intraday_shadow_v01.exploratory_backtest import _tick_size
from yuanta_live_runtime_v01.strategy import LiveDirectionEngine, ManagedPosition, TAIPEI


class Replay:
    def __init__(self, names, min_size):
        # All valid equity quote prices are below the engine's 99999 sentinel.
        # Only price affordability is bypassed; every simulated position is one lot.
        self.engine = LiveDirectionEngine(names, candidate_symbols=set(names)-{"0050"},
                                          benchmark_symbol="0050", capital_twd=100_000_000)
        self.min_size = min_size
        self.ready_checks = []
        self.seen_long = set()
        self.active = defaultdict(list)
        self.rows = []
        self.counts = Counter()
        self.observed = set()

    def signal(self, c, at, limit):
        row = dict(symbol=c["stock_id"], name=c["stock_name"], side=c["side"],
                   signal_at=at.isoformat(), limit=limit, score=c["score"],
                   spread=c["spread_bps"], volume_delta=c["volume_delta"],
                   status="待進場", entered=None, entry=None, exited=None, exit=None,
                   reason=None, net=None, triggered=None)
        self.rows.append(row)
        self.active[c["stock_id"]].append((row, None))

    def decision(self, at):
        for sym in list(self.active):
            self.evaluate(sym, at, checkpoint=True)
        self.engine.choose_entry(at, allow_short=True)
        for c in self.engine.last_entry_diagnostics.get("candidates", []):
            if c["gate_reason"] not in PASS_REASONS:
                continue
            sym = c["stock_id"]
            if c["side"] == "SHORT":
                self.signal(c, at, c["entry_price"])
                continue
            if sym in self.seen_long:
                continue
            self.seen_long.add(sym)
            ticks = self.engine._states[sym].ticks
            received = [dict(row, time=row["received_at"]) for row in ticks]
            gate = evaluate_volume_gate({"ticks": received}, at, POLICY["candidate_gate"], VOLUME_CONFIG)
            if gate["passed"] and c["relative_strength_5m"] >= POLICY["challenger_relative_strength_5m_minimum"]:
                self.ready_checks.append((at+timedelta(seconds=POLICY["challenger_continuation_seconds"]), c))
                self.counts["long_pending"] += 1
        for due, c in self.ready_checks[:]:
            if due > at:
                continue
            self.ready_checks.remove((due,c))
            state = self.engine._states[c["stock_id"]]
            tick = state.ticks[-1] if state.ticks else None
            book = state.latest_book
            if (not tick or not book or (at-tick["received_at"]).total_seconds() > SPEC["maximum_tick_staleness_seconds"]
                    or (at-book["time"]).total_seconds() > SPEC["maximum_book_staleness_seconds"]):
                self.counts["continuation_missing"] += 1
                continue
            price = round(book["best_ask"] + _tick_size(book["best_ask"]), 2)
            if (_projected_net_pnl("LONG", c["entry_price"], _exit_quote("LONG", tick), 1000)[3] > 0
                    and price <= POLICY["manual_review_price_cap_twd"]
                    and at.time() <= clock.fromisoformat(SPEC["last_entry_time"])):
                self.signal(c, at, price)

    def evaluate(self, sym, at, checkpoint=False):
        for row, position in self.active.get(sym, ()):
            if position is None and (at - datetime.fromisoformat(row["signal_at"])).total_seconds() > 5:
                row["status"] = "缺進場五檔"
            if position is None or row["reason"]:
                continue
            reversal = checkpoint and self.engine.opposite_signal(position, at)
            decision = self.engine.evaluate_exit(position, at, reversal=reversal)
            if decision:
                row.update(triggered=at.isoformat(), reason=decision.reason,
                           exit_limit=decision.price, status="待出場")
            elif clock(13,23) <= at.time() < clock(13,29,50):
                row.update(triggered=at.isoformat(), reason="HARD_EXIT_MARKET_FALLBACK",
                           exit_limit=None, status="待出場")

    def fills(self, sym, at, book):
        positions = self.active.get(sym)
        if not positions or at.time() >= clock(13,29,50):
            return
        for i in range(len(positions)-1,-1,-1):
            row, pos = positions[i]
            buying = (row["side"] == "LONG") == (pos is None)
            key = "sell" if buying else "buy"
            price = float(book[key+"_prices"][0])
            if pos is None:
                age = (at-datetime.fromisoformat(row["signal_at"])).total_seconds()
                if age > 5:
                    row["status"] = "缺進場五檔"
                    positions.pop(i)
                    continue
                if age <= 0:
                    continue
                limit = row["limit"]
            else:
                if not row["triggered"] or at <= datetime.fromisoformat(row["triggered"]):
                    continue
                limit = row["exit_limit"]
            if not self.engine.exit_price_is_valid(sym, price, at) or float(book[key+"_volumes"][0]) < self.min_size:
                continue
            # At the runtime's 13:23 forced-flat market fallback, a queued exit
            # can cross at the next available displayed price.
            fallback = pos is not None and at.time() >= clock(13,23)
            if not fallback and (price > limit if buying else price < limit):
                continue
            if pos is None:
                position = ManagedPosition(sym,row["name"],row["side"],1000,price,"SIM",at)
                positions[i] = (row,position)
                row.update(entry=price,entered=at.isoformat(),status="持倉中")
            else:
                row.update(exit=price,exited=at.isoformat(),status="已平倉",
                           net=self.engine.projected_net(pos,price), fallback=fallback)
                positions.pop(i)
        if not positions:
            del self.active[sym]

    def event(self, at, kind, q):
        sym = q["stock_id"]
        if kind == "ticks":
            try:
                stamp = datetime.combine(at.date(), clock.fromisoformat(q["quote_time"]), TAIPEI)
            except (TypeError,ValueError,KeyError):
                return
            if str(q.get("serial_no")) == "-1":
                self.engine.record_exit_price_limits(sym, at=stamp, received_at=at,
                    lower_limit=q["sell_price"], upper_limit=q["buy_price"])
                return
            self.engine.record_exit_quote(sym,at=stamp,received_at=at,bid=q["buy_price"],ask=q["sell_price"])
            accepted = self.engine.record_tick(sym,at=stamp,received_at=at,price=q["deal_price"],
                    volume=q["deal_volume"],bid=q["buy_price"],ask=q["sell_price"],
                    flag=q["in_out_flag"],serial=q["serial_no"])
            if accepted:
                self.observed.add(sym)
        else:
            keys = ("buy_prices","buy_volumes","sell_prices","sell_volumes")
            if not all(q.get(k) for k in keys):
                return
            def executable(side):
                return next((p for p, v in zip(q[side+"_prices"], q[side+"_volumes"])
                             if float(v) > 0), 0)
            self.engine.record_exit_quote(sym, at=at, received_at=at,
                                          bid=executable("buy"), ask=executable("sell"))
            outcome = self.engine.ingest_book_combined(sym,at=at,**{k:q[k] for k in keys})
            if outcome.accepted:
                self.fills(sym,at,q)
        if sym in self.active:
            self.evaluate(sym,at)


def events(stream, kind, counters):
    previous = ""
    for line in stream.lines():
        q = json.loads(line)
        if q["stock_id"] not in stream.symbols:
            continue
        stamp = q["received_at"]
        if stamp < previous:
            counters["receipt_regression"] += 1
            continue
        previous = stamp
        yield stamp,kind,q


def replay(path, depth_unit):
    watch = path/"watchlist.json"
    w = json.loads(watch.read_bytes())
    primary = {r["stock_id"]:r["stock_name"] for r in w["stocks"]} if w.get("stage_a_quotes_enabled",True) else {}
    expanded = {r["stock_id"]:r["stock_name"] for r in w.get("expanded_shadow_universe",{}).get("stocks",[])}
    replay = Replay({**primary,**expanded,"0050":"元大台灣50"},1 if depth_unit=="lots" else 1000)
    path_manifest = path/"run_manifest.json"
    m = json.loads(path_manifest.read_bytes()) if path_manifest.exists() else {}
    closed = bool(m.get("ended_at"))
    streams, sources = [], []
    for stem, symbols in [("",set(primary)-{"0050"}),("expanded_",set(expanded)-set(primary)-{"0050"}),
                          ("market_context_",{"0050"})]:
        for kind in ("ticks","books"):
            if not symbols:
                continue
            file = path/(stem+kind+".jsonl.gz")
            stream = Stream(file,symbols)
            streams.append(stream)
            sources.append(events(stream,kind,replay.counts))
    date = datetime.strptime(path.name[:8],"%Y%m%d").date()
    decision = datetime.combine(date,clock.fromisoformat(SPEC["entry_start"]),TAIPEI)
    end = datetime.combine(date,clock(13,30),TAIPEI)
    interval = timedelta(seconds=SPEC["decision_interval_seconds"])
    for stamp,kind,q in merge(*sources,key=lambda e:e[0]):
        at = datetime.fromisoformat(stamp.replace("Z","+00:00")).astimezone(TAIPEI)
        while decision < at and decision <= end:
            replay.decision(decision)
            decision += interval
        if at <= end:
            replay.event(at,kind,q)
    if closed:
        if (m.get("status")!="COMPLETE" or any(m.get(k)!=0 for k in ("actual_orders","actual_fills","broker_order_calls"))
                or sha256(canonical_bytes({k:v for k,v in m.items() if k!="manifest_hash"})).hexdigest()!=m["manifest_hash"]
                or sha256(watch.read_bytes()).hexdigest()!=m["artifacts"]["watchlist.json"]):
            raise ValueError(f"Invalid manifest or watchlist in {path}")
        for stream in streams:
            if not stream.decoder.eof or stream.partial or stream.digest.hexdigest()!=m["artifacts"].get(stream.path.name):
                raise ValueError(f"Unverified archive: {stream.path}")
        closed_at = datetime.fromisoformat(m["ended_at"].replace("Z", "+00:00")).astimezone(TAIPEI)
        while decision <= min(closed_at, end):
            replay.decision(decision)
            decision += interval
        for row in replay.rows:
            if row["net"] is None:
                row["status"] = "缺進場五檔" if row["entry"] is None else "出場未確認"
    return dict(date=path.name[:8],run=path.name,closed=closed,rows=replay.rows,
                observed=len(replay.observed-{"0050"}),scope=len((set(primary)|set(expanded))-{"0050"}),
                benchmark="0050" in replay.observed,diagnostics=replay.counts,
                manifest=m.get("manifest_hash"),policy=POLICY_HASH)


def run(args):
    completed = {}
    while True:
        paths = sorted(args.sessions or [p.parent for p in args.runs.glob("*/watchlist.json")
                       if p.parent.name[:8]>=args.since and (p.parent/"expanded_ticks.jsonl.gz").exists()])
        if not paths or len({p.name[:8] for p in paths})!=len(paths):
            raise ValueError("Select one collector run per day")
        pending = [p for p in paths if p not in completed]
        if pending:
            with ProcessPoolExecutor(max_workers=min(5,len(pending))) as pool:
                jobs = {p:pool.submit(replay,p,args.depth_unit) for p in pending}
                reports = {p:job.result() for p,job in jobs.items()}
            data = dict(days=[(completed|reports)[p] for p in paths],depth_unit=args.depth_unit)
            html = (HERE/"strategy.html").read_text().replace("/*REPORT*/",json.dumps(data,ensure_ascii=False).replace("<","\\u003c"))
            args.output.parent.mkdir(exist_ok=True,parents=True)
            tmp = args.output.with_suffix(".tmp")
            tmp.write_text(html)
            tmp.replace(args.output)
            completed.update({p:r for p,r in reports.items() if r["closed"]})
            print(args.output,flush=True)
        if not args.follow:
            return
        time.sleep(5)
