"""Quote-only research replay using WarrantScope's intraday strategy."""
from collections import Counter, defaultdict
from copy import deepcopy
import fcntl
from itertools import chain
from operator import itemgetter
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
from signal_lab.vwap import IntradayVWAP
from dynamic_market_scanner_shadow_v01.realtime_expanded_shadow import (
    POLICY, PASS_REASONS, VOLUME_CONFIG, evaluate_volume_gate,
)
from yuanta_intraday_shadow_v01.collector import canonical_bytes
from yuanta_intraday_shadow_v01.direction_follow_backtest import SPEC, _exit_quote, _projected_net_pnl
from yuanta_intraday_shadow_v01.exploratory_backtest import _tick_size
from yuanta_live_runtime_v01.strategy import LiveDirectionEngine, ManagedPosition, TAIPEI


LAB_POLICY = {**POLICY, "research_long_retry": "NEW_BASE_EPISODE_AFTER_VOLUME_OR_RS_REJECTION"}
LAB_POLICY_HASH = sha256(canonical_bytes(LAB_POLICY)).hexdigest()


SHORT_MARKET_REGIMES = ("BEARISH", "NEUTRAL")
CHALLENGER_POLICY = {"baseline": LAB_POLICY_HASH, "allowed_short_market_regimes": SHORT_MARKET_REGIMES,
                     "first_forward_date": "20261207"}
CHALLENGER_HASH = sha256(canonical_bytes(CHALLENGER_POLICY)).hexdigest()


class Replay:
    def __init__(self, names, min_size):
        # All valid equity quote prices are below the engine's 99999 sentinel.
        # Only price affordability is bypassed; every simulated position is one lot.
        self.engine = LiveDirectionEngine(names, candidate_symbols=set(names)-{"0050"},
                                          benchmark_symbol="0050", capital_twd=100_000_000)
        self.vwaps = defaultdict(IntradayVWAP)
        self.min_size = min_size
        self.challenger_entries = set()
        self.ready_checks = []
        self.previous_long_passes = set()
        self.attempted_long = set()
        self.reserved_long = set()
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
        if c.get("retry"):
            row["long_retry"] = True
        if "vwap" in c:
            row.update(vwap=c["vwap"], signal_price=c["signal_price"])
        if "study" in c:
            row["study"] = c["study"]
        self.rows.append(row)
        self.active[c["stock_id"]].append((row, None))

    def decision(self, at):
        for sym in list(self.active):
            self.evaluate(sym, at, checkpoint=True)
        if clock.fromisoformat(SPEC["entry_start"]) <= at.time() <= clock.fromisoformat(SPEC["last_entry_time"]):
            self.vwap_signals(at)
        self.engine.choose_entry(at, allow_short=True)
        current_long_passes = set()
        for c in self.engine.last_entry_diagnostics.get("candidates", []):
            if c["gate_reason"] not in PASS_REASONS:
                continue
            sym = c["stock_id"]
            if c["side"] == "SHORT":
                self.signal(c, at, c["entry_price"])
                context = self.engine.last_entry_diagnostics.get("market_context") or {}
                if context.get("market_regime") in SHORT_MARKET_REGIMES:
                    self.challenger_entries.add((sym, at.isoformat()))
                continue
            current_long_passes.add(sym)
            if sym in self.previous_long_passes or sym in self.reserved_long:
                continue
            retry = sym in self.attempted_long
            prefix = "retry_" if retry else "first_"
            self.attempted_long.add(sym)
            self.counts[prefix + "long_candidates"] += 1
            ticks = self.engine._states[sym].ticks
            received = [dict(row, time=row["received_at"]) for row in ticks]
            gate = evaluate_volume_gate({"ticks": received}, at, POLICY["candidate_gate"], VOLUME_CONFIG)
            if not gate["passed"]:
                self.counts[prefix + "volume_rejected"] += 1
            elif c["relative_strength_5m"] < POLICY["challenger_relative_strength_5m_minimum"]:
                self.counts[prefix + "strength_rejected"] += 1
            else:
                self.reserved_long.add(sym)
                c = dict(c, retry=retry)
                self.ready_checks.append((at+timedelta(seconds=POLICY["challenger_continuation_seconds"]), c))
                self.counts["long_pending"] += 1
        self.previous_long_passes = current_long_passes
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
            if _projected_net_pnl("LONG", c["entry_price"], _exit_quote("LONG", tick), 1000)[3] <= 0:
                self.counts["continuation_net_rejected"] += 1
            elif price > POLICY["manual_review_price_cap_twd"]:
                self.counts["continuation_price_rejected"] += 1
            elif at.time() > clock.fromisoformat(SPEC["last_entry_time"]):
                self.counts["continuation_late"] += 1
            else:
                self.signal(c, at, price)

    def accepts_vwap_spread(self, bid, ask, spread):
        return 0 <= spread <= SPEC["maximum_spread_bps"]

    def vwap_signals(self, at):
        for sym, series in self.vwaps.items():
            if sym.startswith("00"):
                continue  # This rule uses the common-stock tick ladder.
            candidates = [
                (name, side) for name, side in (
                    ("vwap", series.setup(at)),
                    ("reclaim", series.reclaim(at)),
                    ("pullback", series.pullback(at)),
                ) if side
            ]
            if not candidates:
                continue
            state = self.engine._states[sym]
            book = state.latest_book
            if not book or not 0 <= (at-book["time"]).total_seconds() <= SPEC["maximum_book_staleness_seconds"]:
                continue
            bid, ask = book["best_bid"], book["best_ask"]
            spread = (ask-bid) / ((ask+bid)/2) * 10000
            if not self.accepts_vwap_spread(bid, ask, spread):
                continue
            for study, side in candidates:
                limit = ask+_tick_size(ask) if side == "LONG" else max(_tick_size(bid), bid-_tick_size(bid))
                candidate = dict(stock_id=sym, stock_name=state.stock_name, side=side, score=None,
                                 spread_bps=spread, volume_delta=None, vwap=series.average,
                                 signal_price=series.price)
                if study != "vwap":
                    candidate["study"] = study
                self.signal(candidate, at, round(limit, 2))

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

    def pattern_stamp(self, at, stamp, quote):
        return stamp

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
            self.vwaps[sym].observe(at, self.pattern_stamp(at, stamp, q), q)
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


class SessionReader:
    """Tail each gzip member and restore event order across independently flushed files."""
    def __init__(self, path, depth_unit, follow=False):
        self.path = path
        self.depth_unit = depth_unit
        self.follow = follow
        watch = path / "watchlist.json"
        w = json.loads(watch.read_bytes())
        primary = {r["stock_id"]:r["stock_name"] for r in w["stocks"]} if w.get("stage_a_quotes_enabled",True) else {}
        expanded = {r["stock_id"]:r["stock_name"] for r in w.get("expanded_shadow_universe",{}).get("stocks",[])}
        self.names = {**primary, **expanded, "0050":"元大台灣50"}
        self.engine = Replay(self.names, 1 if depth_unit=="lots" else 1000)
        self.sources = []
        for stem, symbols in [("",set(primary)-{"0050"}),("expanded_",set(expanded)-set(primary)-{"0050"}),
                              ("market_context_",{"0050"})]:
            for kind in ("ticks", "books"):
                if symbols:
                    self.sources.append((Stream(path/(stem+kind+".jsonl.gz"), symbols), kind))
        self.highs = [""] * len(self.sources)
        self.regressions = 0
        day = datetime.strptime(path.name[:8], "%Y%m%d").date()
        self.decision = datetime.combine(day,clock.fromisoformat(SPEC["entry_start"]),TAIPEI)
        self.end = datetime.combine(day,clock(13,30),TAIPEI)
        self.interval = timedelta(seconds=SPEC["decision_interval_seconds"])
        self.last = None
        self.checkpoint = None
        self.recent = []
        self.next_checkpoint = None
        self.closed = False
        self.manifest_hash = None
        self.gaps = []

    def _events(self, index):
        stream, kind = self.sources[index]
        for line in stream.lines():
            q = json.loads(line)
            if q["stock_id"] not in stream.symbols:
                continue
            stamp = q["received_at"]
            if stamp < self.highs[index]:
                self.regressions += 1
                continue
            self.highs[index] = stamp
            yield (stamp,index), kind, q

    def _clone(self, engine):
        # Only this reader thread ever uses the cloned strategy state.
        lock = engine.engine._lock
        return deepcopy(engine, {id(lock):lock})

    def _apply(self, event):
        key,kind,q = event
        at = datetime.fromisoformat(key[0].replace("Z","+00:00")).astimezone(TAIPEI)
        if self.follow:
            if self.next_checkpoint is None or at >= self.next_checkpoint:
                self.checkpoint = self.last, self.decision, self._clone(self.engine)
                self.recent = []
                self.next_checkpoint = at + timedelta(minutes=3)
            self.recent.append(event)
        while self.decision < at and self.decision <= self.end:
            self.engine.decision(self.decision)
            self.decision += self.interval
        if at <= self.end:
            self.engine.event(at,kind,q)
        elif kind == "ticks" and "09:00" <= q.get("quote_time","") <= "13:30:00.000":
            # The closing auction may arrive after the last decision. Include it
            # in the displayed daily VWAP without advancing the trading engine.
            stamp = datetime.combine(at.date(),clock.fromisoformat(q["quote_time"]),TAIPEI)
            self.engine.vwaps[q["stock_id"]].observe(at,stamp,q)
        self.last = key

    def _seal(self, m):
        empty_failure = m.get("status") == "FAILED" and self.last is None and not any(
            m.get("event_counts", {}).get(stream.path.name.split(".")[0], 1) for stream, _ in self.sources)
        if ((m.get("status") not in {"COMPLETE","PARTIAL_SESSION"} and not empty_failure) or any(m.get(k)!=0 for k in ("actual_orders","actual_fills","broker_order_calls"))
                or sha256(canonical_bytes({k:v for k,v in m.items() if k!="manifest_hash"})).hexdigest()!=m["manifest_hash"]
                or sha256((self.path/"watchlist.json").read_bytes()).hexdigest()!=m["artifacts"]["watchlist.json"]):
            raise ValueError(f"Invalid manifest or watchlist in {self.path}")
        health_path = self.path/"quote_health.json"
        if health_path.exists() or m["status"] == "PARTIAL_SESSION":
            if sha256(health_path.read_bytes()).hexdigest() != m["artifacts"].get(health_path.name):
                raise ValueError(f"Unverified collector health: {health_path}")
        for stream,_ in self.sources:
            if not stream.decoder.eof or stream.partial or stream.digest.hexdigest()!=m["artifacts"].get(stream.path.name):
                raise ValueError(f"Unverified archive: {stream.path}")
        closed_at = datetime.fromisoformat(m["ended_at"].replace("Z", "+00:00")).astimezone(TAIPEI)
        while self.decision <= min(closed_at,self.end):
            self.engine.decision(self.decision)
            self.decision += self.interval
        for row in self.engine.rows:
            if row["net"] is None:
                row["status"] = "缺進場五檔" if row["entry"] is None else "出場未確認"
        self.closed = True
        self.manifest_hash = m["manifest_hash"]

    def refresh(self):
        manifest = self.path/"run_manifest.json"
        m = json.loads(manifest.read_bytes()) if manifest.exists() else {}
        health = self.path/"quote_health.json"
        if health.exists():
            self.gaps = json.loads(health.read_bytes())["gaps"]
        batch = merge(*(self._events(i) for i in range(len(self.sources))),key=itemgetter(0))
        first = next(batch,None)
        if first is not None:
            batch = chain((first,),batch)
            if self.last is not None and first[0] < self.last:
                boundary,decision,snapshot = self.checkpoint
                if boundary is not None and first[0] <= boundary:
                    # A very late flush precedes the retained checkpoint.
                    self.__init__(self.path,self.depth_unit,self.follow)
                    return self.refresh()
                self.last,self.decision,self.engine = boundary,decision,self._clone(snapshot)
                batch = merge(self.recent,batch,key=itemgetter(0))
                self.recent = []
            for event in batch:
                self._apply(event)
        if m.get("ended_at"):
            self._seal(m)
        return first is not None or self.closed

    def report(self):
        engine = self.engine
        diagnostics = dict(engine.counts)
        if self.regressions:
            diagnostics["receipt_regression"] = self.regressions
        rows = engine.rows
        if self.gaps:
            boundary = self.gaps[0]["start_at"]
            # Cumulative VWAP and any open trade path are incomplete after a gap.
            rows = [r if r["exited"] and r["exited"] <= boundary else
                    {**r, "exit":None, "exited":None, "net":None, "status":"行情缺口／無法評分"}
                    for r in rows if r["signal_at"] <= boundary]
        last = datetime.fromisoformat(self.last[0].replace("Z","+00:00")).astimezone(TAIPEI) if self.last else None
        incomplete = bool(self.gaps) or (self.closed and (not last or last.time() < clock(13,20)))
        vwap_rows = []
        for row in rows:
            if "vwap" in row:
                gap = engine.vwaps[row["symbol"]].gap_at
                if gap and (not row["exited"] or row["exited"] >= gap):
                    row = {**row, "exit":None, "exited":None, "net":None, "status":"逐筆序列缺口／無法評分"}
                vwap_rows.append(row)
        return dict(date=self.path.name[:8],run=self.path.name,closed=self.closed,
                    rows=[r for r in rows if "vwap" not in r],
                    vwap_rows=[r for r in vwap_rows if "study" not in r],
                    reclaim_rows=[r for r in vwap_rows if r.get("study")=="reclaim"],
                    pullback_rows=[r for r in vwap_rows if r.get("study")=="pullback"],
                    vwap_quotes={s:round(v.average, 4) for s,v in engine.vwaps.items()
                                 if not incomplete and v.valid and v.average is not None},
                    challenger_rows=[r for r in rows if "vwap" not in r and (r.get("side") == "LONG" or
                                     (r.get("symbol"), r["signal_at"]) in engine.challenger_entries)],
                    challenger_policy=CHALLENGER_HASH, first_forward_date=CHALLENGER_POLICY["first_forward_date"],
                    coverage_incomplete=incomplete,collection_gaps=self.gaps,
                    observed=len(engine.observed-{"0050"}),scope=len(self.names)-1,
                    benchmark="0050" in engine.observed,diagnostics=diagnostics,
                    latest_receipt=self.last[0] if self.last else None,
                    manifest=self.manifest_hash,policy=LAB_POLICY_HASH)


def replay(path, depth_unit):
    session = SessionReader(path,depth_unit)
    session.refresh()
    return session.report()


def atomic_write(path, text):
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile(mode="w",dir=path.parent,delete=False,encoding="utf-8") as out:
        out.write(text)
    Path(out.name).replace(path)


def monitor(args):
    completed, readers = {}, {}
    revision = None
    output = args.output
    while True:
        paths = sorted(args.sessions or [p.parent for p in args.runs.glob("*/watchlist.json")
                       if p.parent.name[:8]>=args.since and (p.parent/"expanded_ticks.jsonl.gz").exists()])
        if (not paths and not args.follow) or len({p.name[:8] for p in paths})!=len(paths):
            raise ValueError("Select one collector run per day")
        pending = [p for p in paths if p not in completed]
        sealed = [p for p in pending if p not in readers and (p/"run_manifest.json").exists()]
        if sealed:
            with ProcessPoolExecutor(max_workers=min(5,len(sealed))) as pool:
                jobs = {p:pool.submit(replay,p,args.depth_unit) for p in sealed}
                for path,job in jobs.items():
                    result = job.result()
                    if result["closed"]:
                        completed[path] = result
        for path in pending:
            if path in completed:
                continue
            if path not in readers:
                readers[path] = SessionReader(path,args.depth_unit,follow=True)
            reader = readers[path]
            reader.refresh()
            if reader.closed:
                completed[path] = reader.report()
                del readers[path]
        # Post-close analysis can arrive after the quote archive has been sealed.
        for path, day in completed.items():
            if day.get("verified_full_session") or day["coverage_incomplete"]:
                continue
            coverage = path.parent.parent / "session_analyses" / path.name / "session_manifest.json"
            if coverage.is_file():
                try:
                    evidence = json.loads(coverage.read_bytes())
                except json.JSONDecodeError:
                    continue
                digest = evidence.pop("analysis_hash", None)
                day["verified_full_session"] = (
                    digest == sha256(canonical_bytes(evidence)).hexdigest()
                    and evidence.get("source_manifest_hash") == day["manifest"]
                    and evidence.get("source_run_id") == day["run"]
                    and evidence.get("coverage_status") == "FULL_SESSION"
                    and evidence.get("stream_coverage_pass") is True
                    and evidence.get("callback_errors") == 0)
        data = dict(days=[completed[p] if p in completed else readers[p].report() for p in paths],
                    depth_unit=args.depth_unit)
        payload = json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
        new_revision = sha256(payload.encode()).hexdigest()
        if revision != new_revision:
            html = (HERE/"strategy.html").read_text().replace("/*REPORT*/",payload)
            atomic_write(output,html)
            if args.follow:
                atomic_write(output.with_suffix(".live.js"),"window.receiveSignalReport("+payload+");")
            revision = new_revision
            print(output,flush=True)
        if not args.follow:
            return
        heartbeat = json.dumps(dict(at=time.time(),revision=revision))
        atomic_write(output.with_suffix(".status.js"),"window.receiveSignalStatus("+heartbeat+");")
        time.sleep(1)


def run(args):
    args.output.parent.mkdir(exist_ok=True,parents=True)
    with args.output.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("此研究頁已有更新程式執行中。",flush=True)
            return
        monitor(args)
