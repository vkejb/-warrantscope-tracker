from events import *
import pandas as pd

NAMES = ["ret5", "vwap_gap", "volatility", "spread_bp", "volume5", "depth"]


def stream(folder):
    ts = readraw(folder, "ticks")
    bs = readraw(folder, "books")
    for s in sorted(ts.keys() & bs.keys()):
        a, b = ts[s], bs[s]
        dt = a[:, 1] - a[:, 8]
        t = a[(dt >= -500) & (dt <= 5000)]
        if not len(t):
            continue
        t[:, 1] = np.maximum.accumulate(np.maximum(t[:, 1], t[:, 8]))
        b[:, 1] = np.maximum.accumulate(b[:, 1])
        yield s, t, b


def snapshot(t, b, ds):
    # All matching features exclude the decision ms, including its breakout print.
    bt = b[:, 1]
    k = bt.searchsorted(ds) - 1
    tt = t[:, 1]
    j = tt.searchsorted(ds) - 1
    i = tt.searchsorted(ds - 300000)
    ok = (
        (k >= 0)
        & (j >= i)
        & (ds - tt[j] <= 5000)
        & (ds - bt[k] <= 3000)
        & goodbook(b)[k]
    )
    out = np.full((len(ds), 7), np.nan)
    if not ok.any():
        return out
    i, j, k = i[ok], j[ok], k[ok]
    pv = (t[:, 2].astype(float) * t[:, 3]).cumsum()
    v = np.r_[0, t[:, 3].cumsum()]
    p = t[j, 2]
    bid, ask = b[k, 2], b[k, 3]
    mid = (bid + ask) / 2
    rg = np.fromiter((np.ptp(t[l : r + 1, 2]) for l, r in zip(i, j)), float)
    out[ok] = np.column_stack(
        [
            p / t[i, 2] - 1,
            p * v[j + 1] / pv[j] - 1,
            rg / p,
            (ask - bid) / mid * 1e4,
            v[j + 1] - v[i],
            b[k, 6] + b[k, 7],
            np.searchsorted([1000, 5000, 10000, 50000, 100000], mid, "right"),
        ]
    )
    return out


def scaled(a):
    v = a[..., :6].copy()
    v[..., :3] *= 100
    v[..., 3] /= 20
    v[..., 4:] = np.log1p(v[..., 4:])
    return v


def unpack():
    events = []
    audit = []
    quality = []
    for day, pool, *_ in jobs():
        with (C / (day + pool) / "events.pkl").open("rb") as f:
            e, a, q = pickle.load(f)
        events += e
        audit += a
        quality += q
    for i, r in enumerate(events):
        r["id"] = i
    return events, audit, quality


def begin():
    es, a, q = unpack()
    assert len({(r["date"], r["pool"], r["stock"], r["kind"]) for r in es}) == len(es)
    save("quality", q)
    save("decomposition", a)
    with (C / "all.pkl").open("wb") as f:
        pickle.dump(es, f)


def task(job):
    day, pool, *_ = job
    folder = C / (day + pool)
    es = [r for r in pickle.load((C / "all.pkl").open("rb")) if r["pool"] == pool]
    local = [r for r in es if r["date"] == day]
    later = defaultdict(list)
    trig = {}
    for r in es:
        if r["date"] > day:
            later[r["stock"]].append(r)
        if r["date"] == day:
            trig[r["kind"], r["stock"]] = r["ms"]
    ds = np.unique([r["ms"] for r in local]).astype("int64")
    syms = []
    mats = []
    prior = []
    for s, t, b in stream(folder):
        syms.append(s)
        extra = later[s]
        a = snapshot(
            t, b, np.r_[ds, np.array([r["ms"] for r in extra], dtype=np.int64)]
        )
        mats.append(a[: len(ds)])
        for r, x in zip(extra, a[len(ds) :]):
            if np.isfinite(x[0]) and trig.get((r["kind"], s), END + 1) > r["ms"]:
                prior.append((r["id"], day, x))
    mat = np.array(mats)
    z = scaled(mat)
    out = []
    for r in local:
        d = r["ms"]
        k = ds.searchsorted(d)
        s = r["stock"]
        idx = syms.index(s)
        x = mat[idx, k]
        row = dict(
            **r, **dict(zip(NAMES, x)), tier=x[6], same_reason="SELF_UNTRADEABLE"
        )
        if np.isfinite(x[0]):
            valid = np.isfinite(mat[:, k, 0]) & np.array(
                [o != s and trig.get((r["kind"], o), END + 1) > d for o in syms]
            )
            elig = np.flatnonzero(valid & (mat[:, k, 6] == x[6]))
            row.update(
                n_visible=int(valid.sum()),
                n_tier=len(elig),
                same_reason="NO_TIER" if valid.any() else "NO_OTHER",
            )
            if len(elig):
                dist = np.linalg.norm(z[elig, k] - z[idx, k], axis=1)
                j = elig[dist.argmin()]
                row.update(
                    same=syms[j],
                    same_distance=dist.min(),
                    same_reason="MATCH",
                    **{"same_" + n: v for n, v in zip(NAMES, mat[j, k])},
                    **{
                        "pre_" + n: v
                        for n, v in zip(NAMES, mat[elig, k, :6].mean(axis=0))
                    },
                )
        out.append(row)
    with (folder / "features.pkl").open("wb") as f:
        pickle.dump((out, prior), f)
    print(day, pool, len(out), flush=True)


def finish():
    es = {}
    prior = defaultdict(list)
    for d, p, *_ in jobs():
        rows, a = pickle.load((C / (d + p) / "features.pkl").open("rb"))
        es.update({r["id"]: r for r in rows})
        for i, day, x in a:
            prior[i].append((day, x))
    rises = defaultdict(list)
    br = {}
    for r in es.values():
        key = (r["date"], r["pool"])
        if r["kind"] == "RISE":
            rises[key].append(r)
        if r["kind"] == "BREAK":
            br[key + (r["stock"],)] = r["id"]
    for i, r in es.items():
        key = (r["date"], r["pool"])
        x = np.array([r[k] for k in NAMES] + [r["tier"]])
        candidates = [
            (np.linalg.norm(scaled(v) - scaled(x)), day, v)
            for day, v in prior[i]
            if x[6] == v[6]
        ]
        r["other_reason"] = (
            "SELF_UNTRADEABLE"
            if np.isnan(x[0])
            else "NO_TIER"
            if prior[i]
            else "NO_PRIOR_ELIGIBLE"
        )
        if candidates:
            dist, day, v = min(candidates, key=lambda t: t[:2])
            r.update(
                other=day,
                other_distance=dist,
                other_reason="MATCH",
                **{"other_" + k: z for k, z in zip(NAMES, v)},
                **{
                    "prior_" + n: w
                    for n, w in zip(NAMES, np.mean([c[2] for c in candidates], axis=0))
                },
            )
        if r["kind"] == "ABSORB":
            cand = [
                (abs(np.log(r["active_buy"] / b["active_buy"])), b["id"])
                for b in rises[key]
                if 0.5 <= r["active_buy"] / b["active_buy"] <= 2
            ]
            if cand:
                r["rise_dist"], r["rise_id"] = min(cand)
        if r["kind"] == "RECLAIM":
            r["break_id"] = br[key + (r["stock"],)]
    save("events", list(es.values()))
    with (C / "matches.pkl").open("wb") as f:
        pickle.dump(es, f)


if __name__ == "__main__":
    begin()
    with futures.ProcessPoolExecutor(2) as ex:
        list(ex.map(task, jobs()))
    finish()
