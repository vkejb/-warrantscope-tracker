"""Offline causal replay. Milliseconds from 09:00 Taipei, prices in cents in cache."""

from prepare import *
from datetime import datetime, timedelta, timezone
from collections import deque, Counter
from yuanta_live_runtime_v01.strategy import LiveDirectionEngine, SPEC
from functools import lru_cache
from dataclasses import asdict
import pickle, sys

GRID = np.arange(300000, 15000001, 30000)


@lru_cache(100000)
def clock(day, ms):
    return datetime.strptime(day, "%Y%m%d").replace(
        hour=9, tzinfo=timezone(timedelta(hours=8))
    ) + timedelta(milliseconds=int(ms))


def load(p, key):
    path = p / (key + ".bin")
    if not path.exists():
        return {}
    a = np.fromfile(path, np.int32).reshape(-1, 9 if "ticks" in key else 8)
    if not len(a):
        return {}
    idx = (
        np.lexsort((a[:, 7], a[:, 1], a[:, 0]))
        if "ticks" in key
        else np.lexsort((a[:, 1], a[:, 0]))
    )
    a = a[idx]
    return {
        str(x[0, 0]).zfill(4): x
        for x in np.split(a, np.flatnonzero(np.diff(a[:, 0])) + 1)
    }


def accepted(a):
    dt = a[:, 1] - a[:, 8]
    a = a[(dt >= -500) & (dt <= 5000)]
    if len(a) < 2:
        return a
    if (np.diff(a[:, 7]) > 0).all() and (np.diff(a[:, 8]) >= 0).all():
        return a
    good = []
    last = -1
    seq = 0
    for i, (t, n) in enumerate(zip(a[:, 8].tolist(), a[:, 7].tolist())):
        if (
            t < last
            or (n and n <= seq)
            or (
                good
                and not n
                and t == last
                and np.array_equal(a[good[-1], 2:6], a[i, 2:6])
            )
        ):
            continue
        last = t
        seq = max(n, seq)
        good.append(i)
    return a[good]


class Stock:
    def __init__(self, a, b):
        self.t = t = accepted(a)
        self.b = b
        self.v = np.cumsum(t[:, 3])
        self.pv = np.cumsum(t[:, 2] / 100 * t[:, 3])

    def snap(self, day, d, state):
        t = self.t
        b = self.b
        j = t[:, 1].searchsorted(d, "right")
        if j == 0:
            return
        i = t[:, 8].searchsorted(t[j - 1, 8] - 360000)
        state.ticks = deque(
            dict(
                time=clock(day, x),
                received_at=clock(day, r),
                price=p / 100,
                volume=v,
                bid=bid / 100,
                ask=ask / 100,
                flag=str(flag),
                serial=sn,
            )
            for _, r, p, v, bid, ask, flag, sn, x in t[i:j].tolist()
        )
        state.session_open_price = t[0, 2] / 100
        state.session_open_time = clock(day, t[0, 8])
        state.cumulative_volume = float(self.v[j - 1])
        state.cumulative_pv = float(self.pv[j - 1])
        k = b[:, 1].searchsorted(d, "right") - 1
        if k >= 0:
            _, r, bid, ask, u, v, *_ = b[k].tolist()
            state.latest_book = dict(
                time=clock(day, r),
                best_bid=bid / 100,
                best_ask=ask / 100,
                buy_volume=u,
                sell_volume=v,
            )

    def possible(self, grid, side=1):
        t = self.t
        b = self.b
        if len(t) < 10 or not len(b) or t[0, 8] > 300000:
            return []
        j = (
            np.minimum(
                t[:, 1].searchsorted(grid, "right"), t[:, 8].searchsorted(grid, "right")
            )
            - 1
        )
        i = t[:, 8].searchsorted(grid - 60000)
        k = b[:, 1].searchsorted(grid, "right") - 1
        mask = (
            (j - i >= 9)
            & (grid - t[j, 8] <= 5000)
            & (k >= 0)
            & (grid - b[k, 1] <= 10000)
            & ((b[k, 4] - b[k, 5]) * side > 0)
            & ((b[k, 3] - b[k, 2]) * 20000 <= (b[k, 2] + b[k, 3]) * 40)
            & ((t[j, 2] * self.v[j] / 100 - self.pv[j]) * side >= 0)
        )
        if side == 1:
            mask &= t[j, 5] < 19000
        if not mask.any():
            return []
        v = np.where(
            (t[:, 6] == 1) | ((t[:, 6] != 0) & (t[:, 2] * 2 >= t[:, 4] + t[:, 5])),
            t[:, 3],
            -t[:, 3],
        )
        cv = np.r_[0, v.cumsum()]
        vol = np.r_[0, self.v]
        mask &= (cv[j + 1] - cv[i]) * side >= 0.35 * (vol[j + 1] - vol[i]) - 1e-9
        ds = []
        for d, l in zip(grid[mask], j[mask]):
            a = t[:, 8].searchsorted(d - 180000)
            z = t[:, 8].searchsorted(d - 30000, "right")
            if a < z and (t[l, 2] * side > (t[a:z, 2] * side).max()):
                ds.append(int(d))
        return ds


def universe(p, prefix):
    t = load(p, prefix + "ticks")
    b = load(p, prefix + "books")
    return {s: Stock(t[s], b[s]) for s in sorted(t.keys() & b.keys())}


def bench(p):
    m = universe(p, "market_context_").get("0050")
    return m


def scan(p):
    d = read(p / "meta.json")
    day = d["date"]
    w = read(R / "runs" / p.name / "watchlist.json")
    if (
        not d["verified"]
        or d["coverage"] != "FULL_SESSION"
        or not d.get("market_context_ticks")
    ):
        return
    assert str(w["signal_date"]).replace("-", "") < day
    market = bench(p)
    if market is None or not len(market.t):
        return
    results = []
    diag = []
    covers = []
    for name, prefix in [("primary", ""), ("expanded", "expanded_")]:
        if not d.get(prefix + "ticks"):
            continue
        stocks = universe(p, prefix)
        sealed = {
            s["stock_id"]
            for s in (w if not prefix else w["expanded_shadow_universe"])["stocks"]
        }
        assert set(stocks) <= sealed
        eng = LiveDirectionEngine(
            {s: s for s in list(stocks) + ["0050"]}, benchmark_symbol="0050"
        )
        possible = {}
        for s, st in stocks.items():
            for ms in st.possible(GRID):
                possible.setdefault(ms, set()).add(s)
        counts = Counter()
        for ms, syms in sorted(possible.items()):
            eng._candidate_symbols = syms
            for s in syms:
                stocks[s].snap(day, ms, eng._states[s])
            market.snap(day, ms, eng._states["0050"])
            sig = eng.choose_entry(clock(day, ms), allow_short=False)
            for row in eng.last_entry_diagnostics["candidates"]:
                counts[row["gate_reason"]] += 1
                if row["gate_reason"] == "MARKET_GATE_PASSED":
                    assert sig
                    results.append(
                        dict(
                            date=day,
                            pool=name,
                            ms=ms,
                            **{
                                k: v
                                for k, v in row.items()
                                if k not in ("decision_time", "entry_buy_concentration")
                            },
                            buy_share=row["entry_buy_concentration"]["concentration"],
                            selected=row["stock_id"] == sig.stock_id,
                        )
                    )
        diag.append(
            dict(
                date=day,
                pool=name,
                watch=len(sealed),
                both=len(stocks),
                accepted=sum(len(o.t) for o in stocks.values()),
                **counts,
            )
        )
        for s in sorted(sealed):
            st = stocks.get(s)
            t = st.t if st else []
            covers.append(
                (
                    day,
                    name,
                    s,
                    len(t),
                    len(st.b) if st else None,
                    int(t[0, 7]) if len(t) else None,
                    int((np.diff(t[:, 7]) != 1).sum()) if len(t) else None,
                )
            )
    with (p / "signals.pkl").open("wb") as f:
        pickle.dump((results, diag, covers), f)
    print(day, len(results), flush=True)


if __name__ == "__main__":
    with cf.ProcessPoolExecutor(2) as pool:
        list(pool.map(scan, [p.parent for p in sorted(C.glob("*/meta.json"))]))
