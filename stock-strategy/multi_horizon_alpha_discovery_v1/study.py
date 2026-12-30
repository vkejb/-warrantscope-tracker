import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from statistics import pstdev

import numpy as np
import pandas as pd

from execution_data_audit_v1.local import (
    R,
    V,
    cost,
    daily,
    dates,
    number,
    read,
    runs,
    sha,
    tape,
    valid,
)
from stage_a_t1_extreme_upside_study_v01.entry_state import classify

O = Path(__file__).parent / "results"
U = R / "expanded_shadow_universe_v01/runtime"
H = {
    "5m": 0,
    "15m": 0,
    "30m": 0,
    "60m": 0,
    "1030": 0,
    "close": 1,
    "nextOpen": 2,
    "nextClose": 2,
    "D3": 3,
    "D5": 5,
    "D10": 10,
    "D20": 20,
}
CLOCK = {"auction": 0, "0900": 0, "0905": 300000, "0915": 900000, "0930": 1800000}


def grid(p, side):
    q = round(p * 100) + (0 if side > 0 else -1)
    return (
        next(
            v
            for t, v in [
                (1000, 1),
                (5000, 5),
                (10000, 10),
                (50000, 50),
                (100000, 100),
                (1e12, 500),
            ]
            if q < t
        )
        / 100
    )


def timestamp(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def cutoff(d):
    return timestamp(f"{d[:4]}-{d[4:6]}-{d[6:]}T09:00:00+08:00")


def seal(d):
    p = R / f"stage_a_prospective_watchlist_v01/runtime/seals/{d}.json"
    if not p.exists():
        return
    j = read(p)
    data = {
        k: j[k]
        for k in "schema_version signal_date setup mode stocks model_hash model_spec_hash config_hash input_hash eligible_stock_count".split()
    }
    assert (
        hashlib.sha256(
            json.dumps(
                data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        == j["seal_hash"]
    )
    assert (
        j["signal_date"] == d
        and sorted(r["rank"] for r in j["stocks"]) == list(range(1, 31))
        and len({r["stock_id"] for r in j["stocks"]}) == 30
    )
    return j


def master(d, entry):
    p = U / f"seals/{d}.json"
    out = {}
    if not p.exists() or timestamp(read(p)["created_at"]) >= cutoff(entry):
        return out
    for k, i in read(p)["company_master_sources"].items():
        f = U / "sources" / k.lower() / Path(i["path"]).name
        if not f.exists():
            continue
        assert sha(f) == i["sha256"]
        if k.startswith("TWSE"):
            for r in read(f):
                out[r["公司代號"]] = (
                    "twse" + str(r["產業別"]),
                    number(r.get("已發行普通股數或TDR原股發行股數")),
                )
        else:
            for r in read(f)["tables"][0]["data"]:
                out[r[0]] = ("tpex" + r[3], 0)
    return out


def complete(b):
    return b and min(b.open, b.low, b.close, b.high, b.shares) > 0


def action(b, last):
    if "X" in b.flag or "除" in b.flag:
        return True
    diff = number(re.sub("<.*?>", "", b.flag).strip())
    return abs((b.close - last.close) - diff) > 0.011


def limit(b, last, side):
    if b.market == "tpex" and last.upper and last.lower:
        return last.upper if side > 0 else last.lower
    val = last.close * (1 + side * 0.1)
    step = grid(val, side)
    return round(
        (math.floor(val / step + 1e-7) if side > 0 else math.ceil(val / step - 1e-7))
        * step,
        2,
    )


def features(i, c, info):
    bars = [D[t].get(c) for t in range(i - 25, i)]
    if not all(map(complete, bars)) or any(
        pit[t].get(b.market, 1e20) >= cutoff(dates[i])
        for t, b in enumerate(bars, i - 25)
    ):
        return "UNKNOWN", None
    try:
        state = classify(bars, dates[i - 1]).classification
    except ValueError:
        state = "UNKNOWN"
    if c not in info or any(action(b, a) for a, b in zip(bars, bars[1:])):
        return state, None
    ind, n = info[c]
    cap = (n or bars[-1].outstanding) * bars[-1].close
    turn = sum(b.amount for b in bars[-20:]) / 20
    vol = pstdev(b.close / a.close - 1 for a, b in zip(bars[-21:], bars[-20:]))
    if min(cap, turn, vol) <= 0:
        return state, None
    return state, (ind, math.log(cap), math.log(turn), math.log(vol))


def match(c, f, peers):
    if not f:
        return None, {}
    cand = [
        (sum((x - y) ** 2 for x, y in zip(f[1:], v[1:])), k, v)
        for k, v in peers.items()
        if v and v[0] == f[0]
    ]
    if not cand:
        return None, {}
    dist, k, v = min(cand)
    return k, dict(
        industry=f[0],
        distance=math.sqrt(dist),
        cap_ratio=math.exp(f[1] - v[1]),
        turn_ratio=math.exp(f[2] - v[2]),
        vol_ratio=math.exp(f[3] - v[3]),
    )


def quote(w, t, side):
    if w is None:
        return
    i = w[:, 1].searchsorted(t, "right")
    if i < len(w) and w[i, 1] <= t + 5000:
        return (
            w[i, side] / 100,
            int(w[i, 1]),
            w[i, side + 4],
            (int(w[i, 2]) + int(w[i, 3])) / 200,
        )


def measures(e, x, path, day):
    a = round(e * 1000)
    z = round(x * 1000)
    fee = cost(a, z, day)
    aa = round((e + grid(e, 1)) * 1000)
    zz = round((x - grid(x, -1)) * 1000)
    p = np.array([e, *path, x])
    return dict(
        gross=(z / a - 1) * 1e4,
        net=(z - a - fee) * 1e4 / a,
        stress=(zz - aa - cost(aa, zz, day)) * 1e4 / aa,
        tax30=(z - a - cost(a, z, False)) * 1e4 / a,
        pnl=z - a - fee,
        mfe=(p.max() / e - 1) * 1e4,
        mae=(p.min() / e - 1) * 1e4,
        dd=(p / np.maximum.accumulate(p) - 1).min() * 1e4,
    )


def outcome(i, c, clock, h, w=None, marks=False):
    t = CLOCK[clock]
    n = H[h]
    j = i + max(n - 1, 0)
    auction = clock == "auction"
    b = D[i].get(c)
    last = D[i - 1].get(c)
    if auction:
        if not b or not b.open or not last or not last.close:
            return dict(status="OPEN_UNKNOWN")
        e = b.open
        if not marks and e >= limit(b, last, 1):
            return dict(status="LIMIT_BUY")
        et = 0
        mid = e
        qty = None
    else:
        q = quote(w, t, 3)
        if not q:
            return dict(status="NO_TAPE" if w is None else "NO_ASK")
        e, et, qty, mid = q
    row = dict(entry=e, qty=qty, entry_ms=et, end_index=j)

    def fail(reason):
        return dict(**row, status=reason)

    if j >= len(dates):
        return fail("IMMATURE")
    path = []
    high = []
    low = []
    if not n:
        end = 5400000 if h == "1030" else t + int(h[:-1]) * 60000
        q = quote(w, end, 2)
        if not q:
            return fail("NO_BID")
        x, xt, v, xmid = q
        row.update(exit_qty=v, exit_ms=xt)
    else:
        if not complete(b) or not complete(last):
            return fail("BAR_GAP")
        if auction and action(b, last):
            return fail("REFERENCE_UNKNOWN")
        if auction:
            high.append(b.high)
            low.append(b.low)
        path.append(b.close)
        for k in range(i + 1, j + 1):
            z = D[k].get(c)
            a = D[k - 1][c]
            if not complete(z):
                return fail("HALT_OR_GAP")
            if action(z, a):
                return fail("CORPORATE_OR_REF")
            path.append(z.open)
            if k == i + 1:
                row["gap_bp"] = (z.open / a.close - 1) * 1e4
            if h != "nextOpen":
                path.append(z.close)
                high.append(z.high)
                low.append(z.low)
        x = xmid = path[-1]
        xt = 16200000
        if not marks and x <= limit(D[j][c], D[j - 1][c], -1):
            return fail("LIMIT_SELL")
    if w is not None:
        p = w[w[:, 1].searchsorted(et) : w[:, 1].searchsorted(xt, "right"), 2] / 100
        path = [*p, *path]
    m = measures(e, x, path, n <= 1)
    if high:
        m.update(
            mfe=max(m["mfe"], (max(high) / e - 1) * 1e4),
            mae=min(m["mae"], (min(low) / e - 1) * 1e4),
        )
    return dict(**row, **m, status="OK", exit=x, mid_bp=(xmid / mid - 1) * 1e4)


def market(i, h):
    j = i + H[h] - 1
    if j >= len(dates):
        return None
    vals = []
    for c, prev in D[i - 1].items():
        if (
            c == "0050"
            or not complete(prev)
            or pit[i - 1].get(prev.market, 1e20) >= cutoff(dates[i])
        ):
            continue
        for k in range(i, j + 1):
            b = D[k].get(c)
            if not complete(b) or action(b, prev):
                break
            prev = b
        else:
            vals.append(
                ((b.open if h == "nextOpen" else b.close) / D[i][c].open - 1) * 1e4
            )
    return np.mean(vals) if vals else None


D = {}
pit = {}


def run():
    sources = []
    events = []
    inventory = []
    picks = []
    start = dates.index("20260916")
    for k in range(start - 24, len(dates)):
        D[k], src = daily(dates[k], True)
        sources.extend(src)
        pit[k] = {m: timestamp(ts) for d, m, ts, _ in src if k + 1 < len(dates)}
    pd.DataFrame(sources, columns=["date", "market", "retrieved", "sha256"]).to_csv(
        O / "inputs.csv", index=False
    )
    for k in range(start, len(dates)):
        d = dates[k]
        s = seal(d)
        i = k + 1
        a = dict(
            signal=d, entry_day=dates[i] if i < len(dates) else None, source="MISSING"
        )
        inventory.append(a)
        if not s:
            continue
        src = "native" if s["created_at"][:10].replace("-", "") == d else "recovered"
        a.update(
            source=src,
            created=s["created_at"],
            seal=s["seal_hash"],
            model=s["model_hash"],
        )
        if i == len(dates):
            continue
        date = dates[i]
        assert timestamp(s["created_at"]) < cutoff(date)
        tape_ok = (
            date in runs
            and read(runs[date] / "watchlist.json")["stage_a_seal_hash"]
            == s["seal_hash"]
        )
        a.update(tape=tape_ok)
        books = {}
        if tape_ok:
            for name in ["books", "market_context_books"]:
                arr = tape(date, name)
                arr = arr[valid(arr)]
                for code in np.unique(arr[:, 0]):
                    w = arr[arr[:, 0] == code]
                    w[:, 1] = np.maximum.accumulate(w[:, 1])
                    books[str(code).zfill(4)] = w
        uni = {r["stock_id"] for r in s["stocks"]}
        info = master(d, date)
        peers = {c: features(i, c, info)[1] for c in info if c not in uni}
        extra = {}
        otherbooks = {}
        expanded = V / "cache" / (date + "expanded")
        if (
            tape_ok
            and info
            and read(runs[date] / "watchlist.json").get("expanded_shadow_universe")
        ):
            ex = read(runs[date] / "watchlist.json")["expanded_shadow_universe"]
            if ex["seal_hash"] == read(U / f"seals/{d}.json")["seal_hash"]:
                extra = {
                    r["stock_id"]: peers.get(r["stock_id"])
                    for r in ex["stocks"]
                    if r["stock_id"] not in uni
                }
                ar = (
                    np.memmap(expanded / "books.bin", dtype="i", mode="r").reshape(
                        -1, 8
                    )
                    if (expanded / "books.bin").exists()
                    else tape(date, "expanded_books")
                )
                arr = ar[valid(ar)]
                arr = arr[np.argsort(arr[:, 0], kind="stable")]
                for code in extra:
                    lo, hi = arr[:, 0].searchsorted([int(code), int(code) + 1])
                    if hi > lo:
                        w = arr[lo:hi]
                        w[:, 1] = np.maximum.accumulate(w[:, 1])
                        otherbooks[code] = w
        market_bp = {h: market(i, h) for h in H if H[h]}
        etf = {}
        regime = "UNKNOWN"
        if all(
            complete(D[t].get("0050")) and pit[t].get("twse", 1e20) < cutoff(date)
            for t in range(i - 21, i)
        ):
            regime = "UP" if D[k]["0050"].close > D[i - 21]["0050"].close else "DOWN"
        for r in s["stocks"]:
            c = r["stock_id"]
            state, f = features(i, c, info)
            peer, bal = match(c, f, peers)
            qp, qbal = match(c, f, extra)
            prev = D[k].get(c)
            ceiling = (
                limit(prev, prev, 1)
                if prev and prev.close and pit[k].get(prev.market, 1e20) < cutoff(date)
                else None
            )
            base = dict(
                ceiling=ceiling,
                qpeer=qp,
                signal=d,
                date=date,
                source=src,
                code=c,
                rank=r["rank"],
                state=state,
                regime=regime,
                peer=peer,
            )
            picks.append(
                dict(
                    **base, **bal, **{"quote_" + key: val for key, val in qbal.items()}
                )
            )
            for clock in CLOCK:
                for h, n in H.items():
                    if clock == "auction" and not n:
                        continue
                    row = outcome(
                        i, c, clock, h, books.get(c) if clock != "auction" else None
                    )
                    if row["status"] == "OK":
                        key = clock, h
                        if key not in etf:
                            etf[key] = outcome(
                                i,
                                "0050",
                                clock,
                                h,
                                books.get("0050") if clock != "auction" else None,
                            )
                        if "mid_bp" in etf[key]:
                            row["vs0050"] = row["mid_bp"] - etf[key]["mid_bp"]
                        if clock != "auction" and qp:
                            other = outcome(i, qp, clock, h, otherbooks.get(qp))
                            if "net" in other:
                                row["vsPeer"] = row["net"] - other["net"]
                        if clock == "auction":
                            if market_bp[h] != None:
                                row["vsMarket"] = row["gross"] - market_bp[h]
                            if peer:
                                other = outcome(i, peer, clock, h)
                                if "net" in other:
                                    row["vsPeer"] = row["net"] - other["net"]
                    events.append(dict(**base, clock=clock, h=h, **row))
        print(date, len(info), len(books), flush=True)
    for name, rows in [("inventory", inventory), ("picks", picks), ("events", events)]:
        pd.DataFrame(rows).to_csv(O / (name + ".csv"), index=False, float_format="%.7f")


if __name__ == "__main__":
    run()
