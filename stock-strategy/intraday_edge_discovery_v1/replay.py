from signals import *
from yuanta_live_runtime_v01.strategy import ManagedPosition
from yuanta_intraday_shadow_v01.exploratory_backtest import _tick_size
from cost_model_v01.orders import round_trip
from bisect import bisect_left

H = [30, 60, 180, 300, 600, 900, 1800, 3600]
CUT = 5400000
HARD = 15600000
SEED = 20261230


def money(e, x, q=1000):
    return round_trip("LONG", float(e), float(x), int(q))


def up(p):
    return round(p + _tick_size(p), 2)


def down(p):
    return round(p - _tick_size(p - 1e-7), 2)


def bucket(d):
    return ["0900", "0905", "0910", "0915", "0930", "1000", "1030+"][
        np.searchsorted([300, 600, 900, 1800, 3600, 5400], d / 1000, "right")
    ]


def bid(st, d, side=2, age=3000):
    b = st.b
    i = b[:, 1].searchsorted(d, "right") - 1
    if i >= 0 and d - b[i, 1] <= age and b[i, side + 4] > 0:
        return b[i, side] / 100


def after(st, d, side=2, lots=1):
    b = st.b
    i, j = b[:, 1].searchsorted([d, d + 5000], "right")
    for r in b[i:j]:
        if r[side + 4] >= lots:
            return int(r[1]), r[side] / 100
    return None, None


def start(t, d):
    return min(t[:, 1].searchsorted(d, "right"), t[:, 8].searchsorted(d, "right"))


def features(st, d):
    t = st.t
    b = st.b
    j = start(t, d)
    k = b[:, 1].searchsorted(d, "right") - 1
    if not j or k < 0 or d - b[k, 1] > 10000 or d - t[j - 1, 8] > 5000:
        return
    lo = t[:, 8].searchsorted([d - 300000, d - 120000, d - 60000])
    hist = t[lo[0] : j]
    last = t[lo[2] : j]
    prev = t[lo[1] : lo[2]]
    if not len(last) or not len(hist):
        return
    high, low = hist[:, 2].max(), hist[:, 2].min()
    v = float(last[:, 3].sum())
    v0 = float(prev[:, 3].sum())
    p = t[j - 1, 2]
    q = b[k]
    return dict(
        vol=(high - low) / p,
        depth=int(q[4] + q[5]),
        asklots=int(q[7]),
        bidlots=int(q[6]),
        flow=v,
        vol_ratio=v / v0 if v0 else None,
        accel=p / last[0, 2] - last[0, 2] / prev[0, 2] if len(prev) else None,
        location=(p - low) / (high - low) if high > low else None,
        open_ret=p / t[0, 2] - 1,
        spread=(q[3] - q[2]) / q[2] * 10000,
        low=low / 100,
        mid=(q[3] + q[2]) / 200,
        age_ms=int(d - q[1]),
        serial1=t[0, 7] == 1,
    )


def quote_path(st, day, s):
    # Merge by local receipt (ticks before books before decisions), prefer newer exchange stamp.
    t, b = st.t, st.b
    dec = np.arange(300000, 16200001, 30000)
    r = np.r_[t[:, 1], b[:, 1], dec]
    order = np.argsort(r, kind="stable")
    ds = r[order]
    ti = np.cumsum(order < len(t)) - 1
    bi = np.cumsum((order >= len(t)) & (order < len(t) + len(b))) - 1
    ist = (ti >= 0) & ((bi < 0) | (t[ti, 8] >= b[bi, 1]))
    stamp = np.where(ist, t[ti, 8], b[bi, 1])
    bp = np.where(ist, t[ti, 4], b[bi, 2])
    ap = np.where(ist, t[ti, 5], b[bi, 3])
    good = (
        ((ti >= 0) | (bi >= 0))
        & (ds - stamp <= 3000)
        & ((ap - bp) * 20000 <= (ap + bp) * 300)
    )
    eng = LiveDirectionEngine({s: s})
    short = set()
    for d in st.possible(dec, -1):
        st.snap(day, d, eng._states[s])
        if (eng._signal_for(s, clock(day, d)) or {}).get("side") == "SHORT":
            short.add(d)
    rev = np.isin(ds, [d for d in short if d - 30000 in short]) & (
        order >= len(t) + len(b)
    )
    return ds[good], bp[good] / 100, rev[good]


def exit_trade(sig, st, path, mode="fixed", size="one", stress="base", force=False):
    d = sig["ms"]
    e = sig["entry_price"]
    s = sig["stock_id"]
    day = sig["date"]
    a = d
    end = CUT if force else HARD
    result = dict(status="UNRESOLVED")
    if stress == "tick":
        e = up(e)
    cap = int(190 / e)
    if stress.startswith("delay"):
        delay = int(stress[5:])
        a, e = after(
            st, d + delay, 3, 1 if size == "one" else int(sig["quantity"] / 1000)
        )
        if a is None or a >= end or e > sig["entry_price"]:
            return dict(status="NO_FILL")
        cap = min(cap, int(190 / e))
    if not cap:
        return dict(status="CAP")
    lots = 1 if size == "one" else cap
    stop = down(min(sig["low"], sig["entry_price"]))
    if mode != "fixed" and stop >= e:
        return dict(status="STRUCTURE_INVALID")
    if mode == "range":
        stop = round(e - max(_tick_size(e), e * sig["vol"]), 6)
    if mode == "sized":
        while lots and money(e, stop, lots * 1000)[3] < -3500:
            lots -= 1
        if not lots:
            return dict(status="RISK_SKIP")
    q = lots * 1000
    eng = LiveDirectionEngine({s: s})
    pos = ManagedPosition(
        stock_id=s,
        stock_name=s,
        side="LONG",
        quantity=q,
        entry_price=e,
        entry_order_id="OFFLINE",
        entry_time=clock(day, a),
    )
    if mode == "fixed":
        stop = eng._derive_initial_stop_price(pos)
    else:
        pos.initial_stop_price = stop
        pos.mfe_basis_quantity = q
        pos.mfe_basis_entry_price = e
    ds, px, rev = path
    l = ds.searchsorted(a, "right")
    result.update(
        lots=lots,
        entry=e,
        stop=stop,
        r_pct=(e - stop) / e,
        risk=-money(e, stop, q)[3],
        entry_ms=a,
    )
    if l >= len(ds):
        return result
    idx = (
        np.flatnonzero(
            np.r_[True, np.diff(px[l:]) != 0]
            | rev[l:]
            | ((ds[l:] >= end) & np.r_[True, ds[l:-1] < end])
        )
        + l
    )
    for i in idx:
        at = int(ds[i])
        x = float(px[i])
        net = eng.projected_net(pos, x)
        eng._observe_mfe(pos, price=x, projected_net_pnl=net, at=clock(day, at))
        reason = None
        if net <= -3500 if mode == "fixed" else x <= stop:
            reason = "STOP_LOSS"
        elif eng._mfe_floor_breached(pos, x):
            reason = "MFE_PROFIT_PROTECTION"
        elif rev[i] and at >= d + 60000:
            reason = "SIGNAL_REVERSAL"
        elif at >= end:
            reason = "FORCE_1030" if force else "HARD_EXIT"
        if reason:
            if stress == "tick":
                x = down(x)
            elif stress.startswith("delay"):
                at, x = after(st, at + delay, 2, lots)
                if at is None:
                    return result
            gross, fee, tax, net = money(e, x, q)
            y = px[l : i + 1]
            first = np.flatnonzero(y > e)
            peak = money(e, float(y.max()), q)[3]
            result.update(
                status="CLOSED",
                exit_ms=at,
                exit=x,
                reason=reason,
                gross=gross,
                cost=fee + tax,
                net=net,
                mfe=y.max() / e - 1,
                mae=y.min() / e - 1,
                peak_net=peak,
                first_green_s=(ds[l + first[0]] - a) / 1000 if len(first) else None,
                giveback=(peak - net) / peak if peak > 0 else None,
                failed_3m=bool(
                    (
                        px[l : ds.searchsorted(min(at, a + 180000), "right")]
                        < sig["breakout_boundary_price"]
                    ).any()
                ),
            )
            break
    return result


def horizons(st, d, e):
    b = st.b
    first = b[:, 1].searchsorted(d, "right")
    out = {}
    for h in H:
        z = d + h * 1000
        if z > 16200000:
            continue
        x = bid(st, z)
        if x is None:
            continue
        y = b[first : b[:, 1].searchsorted(z, "right")]
        y = y[y[:, 6] > 0, 2] / 100
        if not len(y):
            continue
        g, c, t, n = money(e, x)
        peak = money(e, y.max())[3]
        hits = np.flatnonzero(abs(y / e - 1) >= 0.005 - 1e-10)
        mid0 = st.b[st.b[:, 1].searchsorted(d, "right") - 1, 2:4].sum() / 200
        mid1 = st.b[st.b[:, 1].searchsorted(z, "right") - 1, 2:4].sum() / 200
        out[h] = dict(
            mid_bp=1e4 * (mid1 / mid0 - 1),
            gross=g,
            net=n,
            gross_bp=g * 10 / e,
            net_bp=n * 10 / e,
            mfe_bp=(y.max() / e - 1) * 1e4,
            mae_bp=(y.min() / e - 1) * 1e4,
            first=int(np.sign(y[hits[0]] - e)) if len(hits) else 0,
            cover=int(peak >= 0),
        )
    return out


def matches(st, sig):
    d = sig["ms"]
    peers = []
    for a in range(max(300000, d - 900000), min(15000000, d + 900000) + 1, 30000):
        if a == d:
            continue
        f = features(st, a)
        if not f or not f["asklots"] or f["spread"] > 40 or not bid(st, a, 3):
            continue
        delta = [
            abs(np.log((f[k] + v) / (sig[k] + v)))
            for k, v in [("vol", 0.001), ("depth", 1), ("flow", 1), ("spread", 1)]
        ]
        if max(delta) > np.log(3):
            continue
        j = start(st.t, a)
        e = up(st.t[j - 1, 5] / 100)
        if e <= 190:
            peers.append((sum(delta) + abs(a - d) / 900000, a, e))
    return sorted(peers)[:10]


def market(stocks, m, info, d):
    obs = {}
    groups = {}
    for s, st in stocks.items():
        j = start(st.t, d)
        if not j or d - st.t[j - 1, 8] > 30000:
            continue
        obs[s] = st.t[j - 1, 2] / st.t[0, 2] - 1
        g = info.get(s, {})
        sector = g.get("industry") or g.get("industry_code")
        if sector:
            groups.setdefault(sector, []).append(s)
    t = m.t[: start(m.t, d)]
    x = t[t[:, 8] >= d - 300000]
    return (
        dict(
            breadth=np.mean([v > 0 for v in obs.values()]) if obs else None,
            visible=len(obs),
            mkt_volume=x[:, 3].sum(),
            mkt_range=np.ptp(x[:, 2]) / x[-1, 2] if len(x) else None,
            concentration=sum(
                (len(a) / sum(map(len, groups.values()))) ** 2 for a in groups.values()
            )
            if groups
            else None,
        ),
        groups,
        obs,
    )


def picks(stocks, primary):
    ranked = []
    for s, st in stocks.items():
        t = st.t[: start(st.t, 300000)]
        if not len(t) or t[0, 8] > 60000 or t[-1, 8] < 295000:
            continue
        e = bid(st, 300000, 3)
        if not e or up(e) > 190:
            continue
        ranked.append((-t[-1, 2] / t[0, 2], s, up(e)))
    rows = []
    for rank, (neg, s, e) in enumerate(sorted(ranked), 1):
        row = dict(stock_id=s, rank=rank, top=s in primary, ret5=-neg - 1)
        for h in (30, 60, 90):
            x = bid(stocks[s], 300000 + 60000 * h)
            if x:
                row["bp" + str(h)] = money(e, x)[3] * 10 / e
        rows.append(row)
    return rows


def run(p):
    day = p.name[:8]
    w = read(R / "runs" / p.name / "watchlist.json")
    info = {
        s["stock_id"]: s
        for s in (w.get("expanded_shadow_universe") or {}).get("stocks", [])
    }
    primary = {s["stock_id"] for s in w["stocks"]}
    market_st = bench(p)
    signals, diag, covers = pickle.load(open(p / "signals.pkl", "rb"))
    trades = []
    horiz = []
    variants = []
    ranks = []
    peers = []
    for block in diag:
        pool = block["pool"]
        stocks = universe(p, "" if pool == "primary" else "expanded_")
        if pool == "expanded":
            ranks = [dict(date=day, **x) for x in picks(stocks, primary)]
        paths = {}
        for sig in (q for q in signals if q["pool"] == pool):
            d = sig["ms"]
            s = sig["stock_id"]
            st = stocks[s]
            e = sig["entry_price"]
            uid = f"{day}_{pool}_{s}_{d}"
            sig.update(
                uid=uid,
                slot=bucket(d),
                time=clock(day, d).strftime("%H:%M:%S"),
                primary=s in primary,
                intra=any(x["stock_id"] == s and x["rank"] <= 30 for x in ranks),
            )
            sig.update(features(st, d))
            ctx, groups, obs = market(stocks, market_st, info, d)
            ind = info.get(s, {})
            sector = ind.get("industry") or ind.get("industry_code")
            others = [obs[o] > 0 for o in groups.get(sector, []) if o != s]
            sig.update(
                **ctx,
                sector=sector,
                sync=np.mean(others) if others else None,
                gap=st.t[0, 2] / 100 / ind["close"] - 1
                if ind.get("close") and sig["serial1"]
                else None,
            )
            ft, fp = after(st, d, 3)
            sig.update(
                first_offer=fp,
                offer_ms=ft,
                fillable_5s=fp is not None and fp <= e,
                valid_serial_prefix=bool(
                    sig["serial1"] and (np.diff(st.t[: start(st.t, d), 7]) == 1).all()
                ),
            )
            sig["entry_wedge"] = round((e - sig["mid"]) * 1000, 2)
            if s not in paths:
                paths[s] = quote_path(st, day, s)
            path = paths[s]
            normal = exit_trade(sig, st, path)
            trades.append({**sig, **normal})
            for mode in ["fixed", "structure", "range", "sized"]:
                for size in ["one", "capital"]:
                    for stress in ["base", "tick", "delay0", "delay250", "delay1000"]:
                        for force in (
                            [False, True] if mode == "fixed" and d < CUT else [False]
                        ):
                            v = exit_trade(sig, st, path, mode, size, stress, force)
                            variants.append(
                                dict(
                                    uid=uid,
                                    mode=mode,
                                    size=size,
                                    stress=stress,
                                    force=force,
                                    **v,
                                )
                            )
            hs = horizons(st, d, e)
            matched = matches(st, sig)
            for dist, a, price in matched:
                hit = horizons(st, a, price)
                peers.append(
                    dict(
                        uid=uid,
                        control_ms=a,
                        distance=dist,
                        price=price,
                        **{"net" + str(h): v["net"] for h, v in hit.items()},
                        **{"mid" + str(h): v["mid_bp"] for h, v in hit.items()},
                    )
                )
            for h in H:
                horiz.append(
                    dict(
                        uid=uid,
                        date=day,
                        pool=pool,
                        slot=sig["slot"],
                        h=h,
                        controls=len(matched),
                        **hs.get(h, {}),
                    )
                )
    with (p / "replay.pkl").open("wb") as f:
        pickle.dump((trades, horiz, variants, ranks, peers), f)
    print(day, len(trades), flush=True)


if __name__ == "__main__":
    with cf.ProcessPoolExecutor(2) as pool:
        list(pool.map(run, [p.parent for p in sorted(C.glob("*/signals.pkl"))]))
