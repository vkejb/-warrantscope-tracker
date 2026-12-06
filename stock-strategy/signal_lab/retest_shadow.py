"""Read-only, paired post-close replay of the frozen one-tick retest candidate.

Usage: python3.11 -m signal_lab.retest_shadow <collector run directory>
"""
import argparse
import json
from bisect import bisect_right
from collections import defaultdict, deque
from datetime import datetime, time
from hashlib import sha256
from pathlib import Path

from signal_lab.strategy_replay import (
    ManagedPosition, Replay, SessionReader, SPEC, TAIPEI, _projected_net_pnl,
    _tick_size, canonical_bytes,
)
from yuanta_intraday_shadow_v01.direction_follow_backtest import _percentile90, _signed_volume


def qualifies(ticks, now, side, entry):
    direction = 1 if side == "LONG" else -1
    recent = [trade for at, trade in ticks if at >= now - 60]
    if len(recent) < SPEC["minimum_ticks_in_direction_window"]:
        return False
    cutoff = _percentile90([trade["volume"] for at, trade in ticks if at >= now - 300])
    large = [trade for trade in recent if trade["volume"] >= cutoff]
    if not large or direction * sum(map(_signed_volume, large)) < 0.25 * sum(t["volume"] for t in large):
        return False

    end = int((now - 120) // 60)
    bars = {}
    for at, trade in ticks:
        minute = int(at // 60)
        if end - 30 <= minute < end:
            price = direction * trade["price"]
            bars[minute] = max(bars.get(minute, price), price)
    levels = [p for m, p in bars.items() if m - 1 in bars and m + 1 in bars
              and p > max(bars[m - 1], bars[m + 1], direction * entry)]
    if not levels:
        return False
    front = direction * min(levels)
    return _projected_net_pnl(side, entry, front, 1000)[3] >= entry * 2.5


class PairedReplay(Replay):
    def __init__(self, names):
        super().__init__(names, 1)
        self.trades = defaultdict(deque)
        self.latest = {}
        self.exit_quotes = {}
        self.pending = defaultdict(list)

    def event(self, at, kind, q):
        super().event(at, kind, q)
        sym = q["stock_id"]
        if kind == "books":
            sides = []
            for side in ("buy", "sell"):
                prices, volumes = q[side + "_prices"], q[side + "_volumes"]
                valid = (prices and volumes and float(volumes[0]) >= 1
                         and self.engine.exit_price_is_valid(sym, prices[0], at))
                sides.append(float(prices[0]) if valid else None)
            quote = (at.timestamp(), sides)
            self.latest[sym] = quote
            if sym in self.exit_quotes:
                self.exit_quotes[sym].append(quote)
            return
        if int(q["serial_no"]) < 1 or not "09:00" <= q["quote_time"] < "13:31":
            return
        stamp = datetime.combine(at.date(), time.fromisoformat(q["quote_time"]), TAIPEI)
        price, volume = float(q["deal_price"]), float(q["deal_volume"])
        if price <= 0 or volume <= 0 or not 0 <= (at - stamp).total_seconds() <= 5:
            return
        ticks = self.trades[sym]
        now = at.timestamp()
        while ticks and ticks[0][0] < now - 33 * 60:
            ticks.popleft()
        ticks.append((now, dict(price=price, volume=volume, flag=str(q["in_out_flag"]),
                                bid=float(q["buy_price"]), ask=float(q["sell_price"]))))

    def decision(self, at):
        for sym in list(self.active):
            self.evaluate(sym, at, checkpoint=True)
        if time.fromisoformat(SPEC["entry_start"]) <= at.time() <= time.fromisoformat(SPEC["last_entry_time"]):
            self.vwap_signals(at)

    def signal(self, candidate, at, limit):
        if candidate.get("study") != "pullback" or candidate["signal_price"] > 190:
            return
        sym, side = candidate["stock_id"], candidate["side"]
        now = at.timestamp()
        if sym not in self.latest:
            return
        stamp, prices = self.latest[sym]
        long = side == "LONG"
        entry = prices[1 if long else 0]
        if now - stamp > 3 or entry is None or entry > 190:
            return
        if not qualifies(self.trades[sym], now, side, entry):
            return
        self.exit_quotes.setdefault(sym, [])
        book = self.engine._states[sym].latest_book
        reference = book["best_ask" if long else "best_bid"]
        tick = _tick_size(reference - 0.000001 if long else reference)
        retest = round(reference - tick if long else reference + tick, 2)
        for mode, ceiling, seconds in (("original", limit, 5), ("retest", retest, 30)):
            row = dict(symbol=sym, name=candidate["stock_name"], side=side, mode=mode,
                       signal_at=at.isoformat(), limit=ceiling, entered=None, entry=None,
                       triggered=None, reason=None, exited=None, exit=None, net=None)
            self.rows.append(row)
            self.pending[sym].append((at, seconds, row))

    def fills(self, sym, at, book):
        super().fills(sym, at, book)
        pending = self.pending.pop(sym, [])
        for start, seconds, row in pending:
            age = (at - start).total_seconds()
            if age > seconds:
                continue
            long = row["side"] == "LONG"
            side = "sell" if long else "buy"
            price = float(book[side + "_prices"][0])
            if (age <= 0 or float(book[side + "_volumes"][0]) < 1 or price > 190
                    or not self.engine.exit_price_is_valid(sym, price, at)
                    or (price > row["limit"] if long else price < row["limit"])):
                self.pending[sym].append((start, seconds, row))
                continue
            row.update(entry=price, entered=at.isoformat())
            position = ManagedPosition(sym, row["name"], row["side"], 1000, price, "SIM", at)
            self.active[sym].append((row, position))

    def finalize(self):
        for row in self.rows:
            if row["entered"] is None:
                row["status"] = "NO_FILL"
                continue
            entered = datetime.fromisoformat(row["entered"])
            cutoff = (datetime.fromisoformat(row["triggered"]) if row["triggered"]
                      else entered.replace(hour=13, minute=20, second=0, microsecond=0))
            quotes = self.exit_quotes[row["symbol"]]
            times = [t for t, _ in quotes]
            index = 0 if row["side"] == "LONG" else 1
            check = (int(entered.timestamp()) // 30 + 1) * 30
            while check < cutoff.timestamp():
                i = bisect_right(times, check) - 1
                if i >= 0 and times[i] > entered.timestamp() and check - times[i] <= 3:
                    limit = quotes[i][1][index]
                    if limit is not None and _projected_net_pnl(row["side"], row["entry"], limit, 1000)[3] >= row["entry"] * 2.5:
                        for j in range(bisect_right(times, check), bisect_right(times, check + 5)):
                            if times[j] >= cutoff.timestamp():
                                break
                            p = quotes[j][1][index]
                            if p is not None and (p >= limit if index == 0 else p <= limit):
                                row.update(reason="FIXED_TP", triggered=datetime.fromtimestamp(check, TAIPEI).isoformat(),
                                           exited=datetime.fromtimestamp(times[j], TAIPEI).isoformat(), exit=p,
                                           net=_projected_net_pnl(row["side"], row["entry"], p, 1000)[3])
                                break
                        if row["reason"] == "FIXED_TP":
                            break
                check += 30
            gap = self.vwaps[row["symbol"]].gap_at
            if gap and (not row["exited"] or row["exited"] >= gap):
                row["net"] = None
            row["status"] = "CLOSED" if row["net"] is not None else "UNCONFIRMED"


def replay(path):
    day = path.name[:8]
    source = path.parent.parent / "session_analyses" / path.name / "session_manifest.json"
    evidence = json.loads(source.read_bytes())
    digest = evidence.pop("analysis_hash")
    manifest = json.loads((path / "run_manifest.json").read_bytes())
    watch = json.loads((path / "watchlist.json").read_bytes())
    names = {r["stock_id"]: r["stock_name"] for r in watch["stocks"]}
    if (sha256(canonical_bytes(evidence)).hexdigest() != digest
            or evidence["source_run_id"] != path.name or manifest["run_id"] != path.name
            or evidence["source_manifest_hash"] != manifest["manifest_hash"]
            or evidence["coverage_status"] != "FULL_SESSION" or not evidence["stream_coverage_pass"]
            or manifest["event_counts"]["callback_errors"] != 0 or manifest["status"] != "COMPLETE"
            or len(names) != 30 or watch["signal_date"] >= day or watch["run_id"] != path.name
            or datetime.fromisoformat(watch["created_at"].replace("Z", "+00:00")).astimezone(TAIPEI)
            >= datetime.combine(datetime.strptime(day, "%Y%m%d").date(), time(9), TAIPEI)
            or not watch.get("stage_a_quotes_enabled", True)):
        raise ValueError("Unverified session or primary Top30 watchlist")
    reader = SessionReader(path, "lots")
    reader.sources = [(s, k) for s, k in reader.sources if s.path.name in {"ticks.jsonl.gz", "books.jsonl.gz"}]
    if len(reader.sources) != 2:
        raise ValueError("Missing primary quote streams")
    reader.engine = study = PairedReplay({**names, "0050": reader.names["0050"]})
    reader.refresh()
    if not reader.closed or reader.gaps or not reader.last or datetime.fromisoformat(reader.last[0].replace("Z","+00:00")).astimezone(TAIPEI).time() < time(13,20):
        raise ValueError("Incomplete sealed primary session")
    study.finalize()
    counts = {}
    for mode in ("original", "retest"):
        rows = [r for r in study.rows if r["mode"] == mode]
        closed = [r["net"] for r in rows if r["net"] is not None]
        counts[mode] = dict(signals=len(rows), entered=sum(r["entry"] is not None for r in rows),
                            closed=len(closed), wins=sum(n > 0 for n in closed),
                            net=sum(closed) if closed else None)
    return dict(run=path.name, summary=counts, manifest=reader.manifest_hash, analysis=digest,
                period="historical" if day < "20261207" else "post_freeze_replay",
                policy_source=sha256(Path(__file__).read_bytes()).hexdigest(), rows=study.rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.run), ensure_ascii=False, indent=2))
