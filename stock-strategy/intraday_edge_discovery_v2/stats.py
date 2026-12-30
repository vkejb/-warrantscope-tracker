from score import *
from baseline import verify


def group_stats(series, days):
    good = np.isfinite(series)
    if not np.any(good):
        return dict(n=0, days=0)
    val = np.array(series)[good]
    day = np.array(days)[good]
    ids, idx = np.unique(day, return_inverse=True)
    sums = np.bincount(idx, weights=val)
    counts = np.bincount(idx)
    best = np.argmax(sums)
    z = dict(
        n=len(val),
        days=len(ids),
        mean=val.mean(),
        total=val.sum(),
        win=(val > 0).mean(),
        best_day=ids[best],
    )
    if len(ids) > 1:
        sample = np.random.default_rng(20261230).integers(
            0, len(ids), size=(2000, len(ids))
        )
        q = sums[sample].sum(axis=1) / counts[sample].sum(axis=1)
        z.update(
            lo=np.quantile(q, 0.025),
            hi=np.quantile(q, 0.975),
            drop_best=(val.sum() - sums[best]) / (len(val) - counts[best]),
        )
    return z


def compile_scores():
    es = pickle.load((C / "matches.pkl").open("rb"))
    acc = []
    table = defaultdict(dict)
    for d, p, *_ in jobs():
        with (C / (d + p) / "score.pkl").open("rb") as f:
            out, a = pickle.load(f)
        acc += a
        for ids, v in out:
            for i, side in ids:
                table[i][side] = v
    save("daily", acc)
    metrics = []
    states = []
    paired = []
    budgets = []
    balances = []
    ledger = []
    ad = pd.DataFrame(acc)
    for (pool, kind, delay), g in ad.groupby(["pool", "kind", "delay"]):
        score = g.net.where(g.state == "CLOSED")
        budgets.append(
            dict(
                pool=pool,
                kind=kind,
                delay=delay,
                sessions=len(g),
                **g.state.value_counts().to_dict(),
                **group_stats(score, g.date),
            )
        )
    save("account", budgets)
    events = pd.DataFrame(list(es.values())).set_index("id")
    for (pool, kind), g in events.groupby(["pool", "kind"]):
        for scope, end in [("AM", CUT), ("DAY", END)]:
            g = g.copy()
            e = g[g.ms + 600000 <= end]
            for key, prefix, pre in [
                ("same_reason", "same_", "pre_"),
                ("other_reason", "other_", "prior_"),
            ]:
                states.append(
                    dict(
                        pool=pool,
                        kind=kind,
                        scope=scope,
                        control=key,
                        events=len(e),
                        **e[key].value_counts().to_dict(),
                    )
                )
                z = e[e[key] == "MATCH"]
                for k in NAMES:
                    a = z[k]
                    b = z[prefix + k]
                    c = z[pre + k]
                    denom = np.sqrt((a.var() + b.var()) / 2)
                    balances.append(
                        dict(
                            pool=pool,
                            kind=kind,
                            scope=scope,
                            control=key,
                            feature=k,
                            n=len(z),
                            signal=a.mean(),
                            pre=c.mean(),
                            post=b.mean(),
                            pre_delta=(a - c).mean(),
                            post_delta=(a - b).mean(),
                            smd=(a - b).mean() / denom if denom > 0 else None,
                        )
                    )
    save("coverage", states)
    save("balance", balances)
    # Keep the base ten-minute record as an uncompressed CSV. Other endpoint rows use gzip.
    with gzip.GzipFile(
        filename=str(O / "all_marks.csv.gz"), mode="wb", mtime=0, compresslevel=4
    ) as zipped:
        for h, lag in [(h, l) for h in H for l in DELAYS] + [(600, -1)]:
            rows = []
            for i, r in es.items():
                event = table[i]["event"][h, lag]
                row = dict(
                    id=i,
                    date=r["date"],
                    pool=r["pool"],
                    kind=r["kind"],
                    ms=r["ms"],
                    stock=r["stock"],
                    h=h,
                    delay=lag,
                    **event,
                )
                for side in ["same", "other", "rise", "break"]:
                    ref = None
                    if side in table[i]:
                        ref = table[i][side][h, lag]
                    elif side + "_id" in r:
                        j = r[side + "_id"]
                        ref = table[j]["event"][h, lag]
                        row[side + "_ms"] = es[j]["ms"]
                    if ref is not None:
                        for k in ("state", "mid_bp", "net_bp", "net"):
                            row[side + "_" + k] = ref.get(k)
                rows.append(row)
            df = pd.DataFrame(rows)
            if h == 600 and lag == 0:
                save("ten", rows)
            zipped.write(
                df.reindex(columns=MARK_COLS)
                .to_csv(
                    index=False,
                    header=h == 600 and lag == 0,
                    na_rep="NA",
                    float_format="%.7g",
                )
                .encode()
            )
            for (pool, kind), g in df.groupby(["pool", "kind"]):
                for scope, end in [("AM", CUT), ("DAY", END)]:
                    e = g[g.ms + h * 1000 <= end]
                    lab = dict(pool=pool, kind=kind, scope=scope, h=h, delay=lag)
                    ledger.append(dict(**lab, state="DISCOVERY", endpoint="net_TWD"))
                    for k in ("mid_bp", "net_bp", "net"):
                        metrics.append(
                            dict(
                                **lab,
                                metric=k,
                                events=len(e),
                                **e.state.value_counts().to_dict(),
                                **group_stats(e[k], e.date),
                                **{
                                    col: e[col].mean()
                                    for col in [
                                        "in_half_bp",
                                        "out_half_bp",
                                        "in_slip_bp",
                                        "out_slip_bp",
                                        "gross",
                                        "fee",
                                    ]
                                },
                            )
                        )
                    for key in ["same", "other"] + (
                        ["rise"]
                        if kind == "ABSORB"
                        else ["break"]
                        if kind == "RECLAIM"
                        else []
                    ):
                        a = (
                            e
                            if key in ("same", "other")
                            else e[e[key + "_ms"] + h * 1000 <= end]
                        )
                        for k in ("mid_bp", "net_bp", "net"):
                            delta = a[k] - a[key + "_" + k]
                            ok = delta.notna()
                            paired.append(
                                dict(
                                    **lab,
                                    control=key,
                                    metric=k,
                                    candidates=len(e),
                                    signal=a.loc[ok, k].mean(),
                                    control_mean=a.loc[ok, key + "_" + k].mean(),
                                    **group_stats(delta, a.date),
                                )
                            )
            print(h, lag, flush=True)
    save("statistics", metrics)
    save("contrasts", paired)
    for a in budgets:
        ledger.append(
            dict(
                pool=a["pool"],
                kind=a["kind"],
                scope="ACCOUNT",
                h=600,
                delay=a["delay"],
                state="DISCOVERY",
                endpoint="net_TWD",
            )
        )
    save("ledger", [dict(id=f"IED2-{i + 1:04}", **r) for i, r in enumerate(ledger)])


MARK_COLS = (
    "id date pool kind ms stock h delay state start_mid end_mid mid_bp offer fill_ms bid exit_ms in_half_bp out_half_bp in_slip_bp out_slip_bp gross fee net net_bp".split()
    + [
        side + "_" + k
        for side in ["same", "other", "rise", "break"]
        for k in ["state", "mid_bp", "net_bp", "net"]
    ]
    + ["rise_ms", "break_ms"]
)
if __name__ == "__main__":
    verify()
    compile_scores()
