from stats import *


def trace(job):
    day, pool, *_ = job
    folder = C / (day + pool)
    rows = pickle.load((folder / "events.pkl").open("rb"))[2]
    ts = readraw(folder, "ticks")
    out = []
    for row in rows:
        if row["state"] != "CONFIRMED":
            continue
        a = ts[row["stock"]]
        dt = a[:, 1] - a[:, 8]
        t = a[(dt >= -500) & (dt <= 5000)]
        t[:, 1] = np.maximum.accumulate(np.maximum(t[:, 1], t[:, 8]))
        i, l = breakout(t)
        lower = l - tick(l - 1)
        upper = l + tick(l)
        j = next(j for j in range(i + 1, len(t)) if lower <= t[j, 2] <= upper)
        k = next(k for k in range(j + 1, len(t)) if t[k, 2] >= upper)
        assert (
            row["break_ms"] == t[i, 1]
            and row["return_ms"] == t[j, 1]
            and row["confirm_ms"] == t[k, 1]
        )
        out.append(
            dict(
                date=day,
                pool=pool,
                stock=row["stock"],
                retrace=t[j, 2] < max(t[i:j, 2]),
                rebound=t[k, 2] > min(t[j:k, 2]),
                tie=t[j, 1] == t[k, 1],
                break_px=t[i, 2] / 100,
                ret_px=t[j, 2] / 100,
                confirm_px=t[k, 2] / 100,
            )
        )
    return out


def check():
    with futures.ProcessPoolExecutor(2) as ex:
        r = pd.DataFrame([row for group in ex.map(trace, jobs()) for row in group])
    r.stock = r.stock.astype(int)
    r.date = r.date.astype(int)
    t = pd.read_csv(O / "ten.csv")
    path = t[t.kind == "RECLAIM"].merge(
        r, on=["stock", "pool", "date"], validate="one_to_one"
    )
    assert len(path) == len(r)
    path["clear"] = path.retrace & path.rebound & ~path.tie
    path[
        ["id", "break_px", "ret_px", "confirm_px", "retrace", "rebound", "tie", "clear"]
    ].to_csv(O / "path.csv", index=False)
    z = []
    for (pool, flag), g in path[path.ms <= 4800000].groupby(["pool", "clear"]):
        z.append(
            dict(pool=pool, clear=flag, events=len(g), **group_stats(g.net_bp, g.date))
        )
    save("path_summary", z)
    s = pd.read_csv("../regime_labels_v01/discovery/eligibility.csv").rename(
        columns={"symbol": "stock"}
    )
    q = t[t.kind == "ABSORB"][["date", "stock", "pool"]].merge(
        s[["date", "stock", "short_eligible", "pit_eligible"]],
        on=["date", "stock"],
        how="left",
        validate="many_to_one",
    )
    q.fillna("MISSING_DATA").groupby(
        ["pool", "short_eligible", "pit_eligible"]
    ).size().reset_index(name="n").to_csv(O / "short_check.csv", index=False)
    # A single matched sample for an additive implementation-cost bridge.
    bridge = []
    for (pool, kind), g in t[t.ms <= 4800000].groupby(["pool", "kind"]):
        a = g.dropna(subset=["mid_bp", "net_bp"])
        m = a.start_mid
        scale = 1e4 / m
        cost = a.fee / 1000 * scale
        entry = (a.offer - m) * scale
        exit_ = (a.end_mid - a.bid) * scale
        net = a.net / 1000 * scale
        assert np.allclose(net, a.mid_bp - entry - exit_ - cost, atol=2e-5)
        bridge.append(
            dict(
                pool=pool,
                kind=kind,
                n=len(a),
                mid_bp=a.mid_bp.mean(),
                entry_half=a.in_half_bp.mean(),
                entry_slip=a.in_slip_bp.mean(),
                exit_half=(a.out_half_bp * a.end_mid / m).mean(),
                exit_slip=(a.out_slip_bp * a.end_mid / m).mean(),
                fee_bp=cost.mean(),
                net_on_mid_bp=net.mean(),
                net_on_fill_bp=a.net_bp.mean(),
            )
        )
    save("bridge", bridge)
    # Quote-defined events need an additional view anchored at the triggering book.
    rows = []
    e = pd.read_csv(O / "events.csv")
    z = e[e.kind.isin(["CROSS", "SNAP60"])].merge(
        t[["id", "end_mid", "mid_bp"]], on="id"
    )
    for (day, pool), g in z.groupby(["date", "pool"]):
        books = readraw(C / (str(day) + pool), "books")
        for item in g.itertuples():
            b = books[str(item.stock)]
            book = Tape(b)
            if item.kind == "CROSS":
                j, k = (
                    book.t.searchsorted(item.ms),
                    book.t.searchsorted(item.ms, "right"),
                )
                idx = next(
                    i
                    for i in range(j, k)
                    if book.g[i] and b[i, 2:4].mean() / 100 < item.level - 1e-8
                )
                price = b[idx, 2:4].mean() / 100
            else:
                price = book.mark(item.ms, "right")[0] / 100
            assert price < item.level
            rows.append(
                dict(
                    id=item.id,
                    pool=pool,
                    day=day,
                    kind=item.kind,
                    ms=item.ms,
                    level=item.level,
                    trigger_mid=price,
                    prior_quote_bp=item.mid_bp,
                    trigger_bp=(item.end_mid / price - 1) * 1e4,
                )
            )
    save("crossings", rows)


if __name__ == "__main__":
    check()
