from ingest import C, V, O, jobs, futures
import numpy as np
import json, csv, pickle
from collections import deque, defaultdict
from replay import up, down, money
from signals import accepted

END = 16200000
CUT = 5400000
H = (600, 60, 300, 900)
DELAYS = (0, 250, 1000)
TYPES = ("V1", "BREAK", "ABSORB", "RISE", "RECLAIM", "SNAP60", "CROSS")


def tick(p):
    return (
        1
        if p < 1000
        else 5
        if p < 5000
        else 10
        if p < 10000
        else 50
        if p < 50000
        else 100
        if p < 100000
        else 500
    )


def readraw(folder, k):
    a = np.fromfile(folder / (k + ".bin"), np.int32).reshape(
        -1, 9 if k == "ticks" else 8
    )
    if not len(a):
        return {}
    a = a[np.argsort(a[:, 0], kind="stable")]
    return {
        str(v[0, 0]).zfill(4): v
        for v in np.split(a, np.flatnonzero(np.diff(a[:, 0])) + 1)
    }


def save(name, rows):
    with (O / (name + ".csv")).open("w", newline="") as f:
        out = csv.DictWriter(
            f,
            fieldnames=list(dict.fromkeys(k for r in rows for k in r)),
            restval="NA",
            lineterminator="\n",
        )
        out.writeheader()
        for r in rows:
            out.writerow(
                {
                    k: (
                        "NA"
                        if v is None or (isinstance(v, float) and np.isnan(v))
                        else round(float(v), 8)
                        if isinstance(v, float)
                        else v
                    )
                    for k, v in r.items()
                }
            )


def readv1():
    by = defaultdict(list)
    for r in csv.DictReader((V / "results/signals.csv").open()):
        by[(r["date"], r["pool"], r["stock_id"])].append(r)
    return by


def goodbook(b):
    return (
        (b[:, 2] > 0)
        & (b[:, 3] >= b[:, 2])
        & (b[:, 3] < 9999900)
        & (b[:, 6] > 0)
        & (b[:, 7] > 0)
    )


def breakout(t):
    q = deque()
    for i, (ms, price) in enumerate(zip(t[:, 1].tolist(), t[:, 2].tolist())):
        while q and q[0][0] < ms - 300000:
            q.popleft()
        if ms >= 300000 and q and price >= q[0][1] + tick(q[0][1]):
            return i, q[0][1]
        while q and q[-1][1] <= price:
            q.pop()
        q.append((ms, price))
    return None, None


def pull(t, i, level, gaps):
    low = level - tick(level - 1)
    high = level + tick(level)
    ret = None
    for j in range(i + 1, len(t)):
        ms, p = t[j, 1:3]
        if ms > (t[i, 1] + 300000 if ret is None else ret + 120000):
            break
        if gaps[j]:
            return "GAP", ret, None
        if ret is None:
            if low <= p <= high:
                ret = ms
        elif p >= high:
            return "CONFIRMED", ret, ms
    end = t[i, 1] + 300000 if ret is None else ret + 120000
    return (
        ("CENSORED" if end > END else "NO_RETURN" if ret is None else "UNCONFIRMED"),
        ret,
        None,
    )


def classification(t, b, good, d):
    # Quote must predate both the exchange print and its local receipt.
    bt = b[:, 1]
    lo, hi = t[:, 1].searchsorted([d - 60000, d])
    a = t[lo:hi]
    k = bt.searchsorted(np.minimum(a[:, 9], a[:, 8])) - 1
    use = (k >= 0) & good[k] & (a[:, 1] - bt[k] <= 3000) & (b[k, 3] > b[k, 2])
    buys = use & (a[:, 2] >= b[k, 3])
    sells = use & (a[:, 2] <= b[k, 2])
    u, v = a[buys, 3].sum(), a[sells, 3].sum()
    x, y = bt.searchsorted([d - 60000, d]) - 1
    refill = 0
    if y > x and x >= 0:
        z = b[x : y + 1]
        refill = int(
            (
                (z[1:, 3] == z[:-1, 3])
                & (np.diff(z[:, 7]) > 0)
                & good[x:y]
                & good[x + 1 : y + 1]
                & (np.diff(z[:, 1]) <= 3000)
            ).sum()
        )
    r = dict(
        active_buy=u,
        active_sell=v,
        unknown=a[:, 3].sum() - u - v,
        refill=refill,
        buy_ratio=u / (u + v) if u + v else None,
    )
    if (
        x >= 0
        and y >= 0
        and good[x]
        and good[y]
        and d - 60000 - bt[x] <= 3000
        and d - bt[y] <= 3000
    ):
        m = b[x, 2:4].mean()
        r["move_ticks"] = (b[y, 2:4].mean() - m) / tick(m)
    return r


def v1_audit(rows, raw, b, good, ids, events):
    a = raw[(raw[:, 4] > 0) & (raw[:, 5] >= raw[:, 4])]
    a = accepted(a[np.lexsort((a[:, 7], a[:, 1]))])
    report = []
    first = {}
    for r in sorted(rows, key=lambda r: int(r["ms"])):
        d = int(r["ms"])
        e = float(r["entry_price"])
        m = float(r["mid"])
        boundary = float(r["breakout_boundary_price"])
        j = min(a[:, 1].searchsorted(d, "right"), a[:, 8].searchsorted(d, "right")) - 1
        price = a[j, 2] / 100
        ask = a[j, 5] / 100
        bt = b[:, 1]
        k = bt.searchsorted(d, "right") - 1
        q = dict(
            **ids,
            uid=r["uid"],
            ms=d,
            mid=m,
            last=price,
            tick_ask=ask,
            limit=e,
            last_bp=(price - m) * 1e4 / m,
            tick_ask_minus_last_bp=(ask - price) * 1e4 / m,
            increment_bp=(e - ask) * 1e4 / m,
            limit_bp=(e - m) * 1e4 / m,
            limit_ok=abs(up(ask) - e) < 1e-6,
            boundary=boundary,
        )
        if k >= 0 and good[k] and d - bt[k] <= 3000:
            q.update(
                ask=b[k, 3] / 100,
                ask_bp=(b[k, 3] / 100 - m) * 1e4 / m,
                tick_vs_book_bp=(ask - b[k, 3] / 100) * 1e4 / m,
            )
        for delay in DELAYS:
            i = bt.searchsorted(d + delay, "right")
            j2 = bt.searchsorted(d + delay + 5000, "right")
            idx = np.flatnonzero(good[i:j2])
            if len(idx):
                off = b[i + idx[0], 3] / 100
                q[f"offer{delay}"] = off
                q[f"within{delay}"] = off <= e
                q[f"offer_bp{delay}"] = (off - m) * 1e4 / m

        def emit(kind, ms):
            if ms <= END and (kind not in first or ms < first[kind]["ms"]):
                first[kind] = dict(
                    **ids, kind=kind, ms=int(ms), v1_uid=r["uid"], level=boundary
                )

        emit("V1", d)
        z = bt.searchsorted(d + 60000, "right") - 1
        if (
            k >= 0
            and good[k]
            and d - bt[k] <= 3000
            and b[k, 2:4].mean() > boundary * 100 + 1e-7
        ):
            if (
                z >= 0
                and good[z]
                and d + 60000 - bt[z] <= 3000
                and b[z, 2:4].mean() < boundary * 100 - 1e-7
            ):
                emit("SNAP60", d + 60000)
                q["snapshot"] = 1
            for l in range(k + 1, z + 1):
                if not good[l] or bt[l] - bt[l - 1] > 3000:
                    q["cross_gap"] = 1
                    break
                if b[l, 2:4].mean() < boundary * 100 - 1e-7:
                    q["cross_ms"] = int(bt[l])
                    emit("CROSS", bt[l])
                    break
        report.append(q)
    events.extend(first.values())
    return report


def process(job):
    day, pool, _, _ = job
    f = C / (day + pool)
    stocks = json.loads((f / "sealed.json").read_text())
    ts = readraw(f, "ticks")
    bs = readraw(f, "books")
    assert not (set(ts) | set(bs)) - set(stocks)
    events = []
    audit = []
    quality = []
    v1 = readv1()
    for s in stocks:
        ids = dict(date=day, pool=pool, stock=s)
        a = ts.get(s)
        b = bs.get(s)
        q = dict(
            **ids,
            state="NO_STREAM",
            ticks=len(a) if a is not None else 0,
            books=len(b) if b is not None else 0,
        )
        quality.append(q)
        if a is None or b is None:
            continue
        dt = a[:, 1] - a[:, 8]
        valid = (dt >= -500) & (dt <= 5000)
        good = goodbook(b)
        q.update(
            tick_back=int((np.diff(a[:, 1]) < 0).sum()),
            book_back=int((np.diff(b[:, 1]) < 0).sum()),
            tick_ties=int((np.diff(a[:, 1]) == 0).sum()),
            clock_lead=int((dt < 0).sum()),
            future=int((dt < -500).sum()),
            stale=int((dt > 5000).sum()),
            invalid_book=int((~good).sum()),
            breaks=int((np.diff(a[:, 7]) != 1).sum()),
            serial_start=a[0, 7],
            book_ties=int((np.diff(b[:, 1]) == 0).sum()),
        )
        if q["book_back"]:
            b[:, 1] = np.maximum.accumulate(b[:, 1])
        good = goodbook(b)
        if (day, pool, s) in v1:
            audit += v1_audit(v1[day, pool, s], a, b, good, ids, events)
        t = np.column_stack((a[valid], a[valid, 1]))
        if not len(t):
            q["state"] = "BAD_CLOCK"
            continue
        gaps = np.r_[
            (t[0, 7] != 1 or not valid[0]),
            (np.diff(t[:, 7]) != 1)
            | (np.diff(t[:, 8]) < 0)
            | (np.diff(t[:, 1]) < 0)
            | (np.diff(np.flatnonzero(valid)) > 1),
        ]
        t[:, 1] = np.maximum.accumulate(np.maximum(t[:, 1], t[:, 8]))
        i, level = breakout(t)
        if i is None:
            q["state"] = "NO_BREAK"
            continue
        d = int(t[i, 1])
        q.update(break_ms=d, level=level / 100)
        if gaps[t[:, 1].searchsorted(d - 300000) : i + 1].any():
            q["state"] = "HISTORY_GAP"
            continue
        cl = classification(t, b, good, d)
        q.update(cl)
        detail = dict(**ids, level=level / 100)
        events.append(dict(**detail, kind="BREAK", ms=d))
        if (cl["buy_ratio"] or 0) >= 0.6 and cl.get("move_ticks", -1) >= 0:
            events.append(
                dict(
                    **detail,
                    kind="ABSORB" if cl["move_ticks"] <= 1 else "RISE",
                    ms=d,
                    active_buy=cl["active_buy"],
                )
            )
        state, ret, conf = pull(t, i, level, gaps)
        q.update(state=state, return_ms=ret, confirm_ms=conf)
        if conf is not None:
            events.append(dict(**detail, kind="RECLAIM", ms=int(conf)))
    with (f / "events.pkl").open("wb") as fp:
        pickle.dump((events, audit, quality), fp)
    print(day, pool, len(events), flush=True)


if __name__ == "__main__":
    with futures.ProcessPoolExecutor(2) as ex:
        list(
            ex.map(
                process,
                [j for j in jobs() if (C / (j[0] + j[1]) / "sealed.json").exists()],
            )
        )
