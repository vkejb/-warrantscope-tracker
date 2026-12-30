from replay import *
import pandas as pd
import itertools, shutil

OUT = Path("results")
OUT.mkdir(exist_ok=True)
N = 2000


def save(name, rows):
    df = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
    df.to_csv(OUT / (name + ".csv"), index=False, float_format="%.9g", na_rep="NA")
    return df


def inventory():
    allruns = []
    for p in sorted(C.glob("*/meta.json")):
        d = read(p)
        d.update(
            used=(p.parent / "signals.pkl").exists(),
            callbacks=read(R / "runs" / p.parent.name / "run_manifest.json")[
                "event_counts"
            ]["callback_errors"],
        )
        allruns.append(d)
    df = save("sessions", allruns)
    others = []
    for r in sorted(
        Path.home().glob(
            "Downloads/*/stock-strategy/yuanta_intraday_shadow_v01/runtime/runs"
        )
    ):
        if r.resolve() == (R / "runs").resolve():
            continue
        for f in sorted(r.glob("*/run_manifest.json")):
            m = read(f)
            others.append(
                dict(
                    run=f.parent.name,
                    status=m["status"],
                    duplicate=m.get("manifest_hash") in set(df.manifest),
                    coverage=read(
                        r.parent
                        / "session_analyses"
                        / f.parent.name
                        / "session_manifest.json"
                    ).get("coverage_status"),
                    **m["event_counts"],
                )
            )
    save("other_runs", others)
    cal = pd.read_csv(
        P / "shadow_daily_runner/runtime/trading_calendar.csv"
    ).date.str.replace("-", "")
    days = []
    for day in cal[(cal >= "20260916") & (cal <= "20261229")]:
        subset = df[df.date == day]
        days.append(
            dict(
                date=day,
                seal_after_close=(
                    P / f"stage_a_prospective_watchlist_v01/runtime/seals/{day}.json"
                ).exists(),
                runs=len(subset),
                state="USED"
                if subset.used.any()
                else "|".join(sorted(set(subset.coverage.fillna(subset.status))))
                or "MISSING_DATA",
            )
        )
    save("calendar", days)
    hist = P / "trial_ledger_v01/muse_v1"
    shutil.copyfile(hist / "inventory.tsv", OUT / "prior.tsv")
    legacy = pd.read_csv(hist / "discovery/trades.csv")
    save(
        "prior_samples",
        legacy.groupby(["source", "side", "state"], dropna=False)
        .size()
        .reset_index(name="n"),
    )
    ab = []
    for f in sorted((R / "ab_forward_v01/days").glob("*/FORWARD_DAILY.json")):
        m = read(f)
        ab.append(
            dict(
                date=m["day"],
                status=m["status"],
                category=m["difference_category"],
                a=m["a"]["net_twd"],
                b=m["b"]["net_twd"],
                a_reason=m["a"]["no_trade_reason"],
            )
        )
    save("forward", ab)
    papers = []
    tracks = []
    for module in ("paper_shadow_v01", "expanded_shadow_universe_v01"):
        for p in sorted((P / module / "runtime/days").glob("*/*/paper_trades.jsonl")):
            m = read(p.parent / "manifest.json")
            key = dict(
                pool=module,
                day=p.parent.parent.name,
                run=p.parent.name,
                contract=m.get("paper_contract_hash"),
                linked=m.get("source_manifest_hash") in set(df.manifest),
            )
            ls = p.read_text().splitlines()
            tracks.append(dict(**key, rows=len(ls), sha256=sha(p)))
            for l in ls:
                q = json.loads(l)
                papers.append(
                    dict(
                        **key,
                        **{
                            k: q.get(k)
                            for k in (
                                "strategy_variant",
                                "stock_id",
                                "entry_time",
                                "entry_price",
                                "quantity",
                                "exit_time",
                                "exit_price",
                                "exit_reason",
                                "net_pnl",
                            )
                        },
                    )
                )
    save("paper_sources", tracks)
    save("archived_paper", papers)
    return df


def boot(days, values):
    x = pd.DataFrame(dict(d=np.array(days), v=np.array(values))).dropna()
    if x.d.nunique() < 2:
        return np.nan, np.nan
    z = x.groupby("d").v.agg(["sum", "size"]).values
    sample = np.random.default_rng(SEED).integers(len(z), size=(N, len(z)))
    a = z[sample].sum(axis=1)
    return np.quantile(a[:, 0] / a[:, 1], [0.025, 0.975])


def stats(g):
    x = g.dropna(subset=["net"])
    n = x.net
    w = n[n > 0]
    loss = n[n < 0]
    lo, hi = boot(x.date, n)
    return dict(
        attempts=len(g),
        n=len(x),
        days=x.date.nunique(),
        gross=x.gross.sum(min_count=1),
        net=n.sum(min_count=1),
        ev=n.mean(),
        median=n.median(),
        p10=n.quantile(0.1),
        p25=n.quantile(0.25),
        p75=n.quantile(0.75),
        p90=n.quantile(0.9),
        win=(n > 0).mean(),
        payoff=-w.mean() / loss.mean(),
        ci_lo=lo,
        ci_hi=hi,
    )


def horizon_summary(h, peers):
    rng = np.random.default_rng(SEED)
    out = []
    pairs = []
    controls = peers.set_index("uid")
    for (pool, sec), g in h.groupby(["pool", "h"]):
        x = g.dropna(subset=["net"])
        row = dict(pool=pool, h=sec, **stats(g))
        for k in ["gross", "gross_bp", "net_bp", "mfe_bp", "mae_bp"]:
            for q, val in [
                ("mean", x[k].mean()),
                ("med", x[k].median()),
                ("q10", x[k].quantile(0.1)),
                ("q25", x[k].quantile(0.25)),
                ("q75", x[k].quantile(0.75)),
                ("q90", x[k].quantile(0.9)),
            ]:
                row[k + "_" + q] = val
        row.update(
            up=(x["first"] == 1).mean(),
            down=(x["first"] == -1).mean(),
            neither=(x["first"] == 0).mean(),
            covered=x.cover.mean(),
            gross_win=(x.gross > 0).mean(),
        )
        draws = []
        dates = []
        actual = []
        for r in x.itertuples():
            if r.uid not in controls.index:
                continue
            a = controls.loc[[r.uid], "net" + str(sec)].dropna().to_numpy()
            if len(a) < 2:
                continue
            draws.append(rng.choice(a, N))
            dates.append(r.date)
            actual.append(r.net)
            mid = controls.loc[[r.uid], "mid" + str(sec)].mean()
            pairs.append(
                dict(
                    mid_strategy=r.mid_bp,
                    mid_peer=mid,
                    mid_diff=r.mid_bp - mid,
                    uid=r.uid,
                    h=sec,
                    n=len(a),
                    strategy=r.net,
                    random_mean=a.mean(),
                    diff=r.net - a.mean(),
                )
            )
        if draws:
            mat = np.array(draws)
            delta = np.array(actual) - mat.mean(axis=1)
            lo, hi = boot(dates, delta)
            row.update(
                matched=len(actual),
                matched_days=len(set(dates)),
                strategy=np.mean(actual),
                random=mat.mean(),
                edge=delta.mean(),
                edge_lo=lo,
                edge_hi=hi,
                random_ge=(1 + (mat.mean(axis=0) >= np.mean(actual)).sum()) / (N + 1),
            )
        out.append(row)
    save("paired", pairs)
    return save("horizons", out)


def audit(t):
    rows = []
    for l in open(
        next((P / "signal_lab/price_first_study").glob("擴大池同規則一張逐日*"))
    ):
        d = json.loads(l)
        a = d["arms"]["expanded"]
        old = a["trade"]
        z = t[(t.date == d["date"]) & (t.pool == "expanded") & t.selected].sort_values(
            "ms"
        )
        r = z.iloc[0] if len(z) else None
        status = "NO_SIGNAL" if r is None else r.status
        ok = (
            status == "CLOSED"
            and old is not None
            and old["stock_id"] == r.stock_id
            and old["entry_time"][11:19] == r.time
            and abs(old["entry_price"] - r.entry) < 1e-6
            and abs(old["gross_pnl"] - r.gross) < 0.01
            and old["exit_reason"] == r.reason
        ) or (
            not old
            and (
                (status == "UNRESOLVED" and a["reason"].startswith("EXIT_"))
                or (status == "NO_SIGNAL" and a["reason"].startswith("NO_"))
            )
        )
        rows.append(
            dict(
                date=d["date"],
                old_status=a["reason"],
                old_net=old and old["net_pnl"],
                entry=old and old["entry_time"][11:19],
                stock=old and old["stock_id"],
                reason=old and old["exit_reason"],
                current_net=None if r is None else r.net,
                status=status,
                match=ok,
            )
        )
    return save("audit_1210", rows)


RULES = {
    "all": (300000, 15000001),
    "0910": (600000, 15000001),
    "0915": (900000, 15000001),
    "0920": (1200000, 15000001),
    "0930": (1800000, 15000001),
    "before1030": (300000, CUT),
    "flat1030": (300000, CUT),
}


def accounts(t, v, diag, ranks):
    rows = []
    dates = sorted(diag[diag.pool == "expanded"].date)
    idx = v.set_index(["uid", "mode", "size", "stress", "force"]).to_dict("index")
    for rule in [*RULES, "top30", "momentum30", "top30_common", "primary_native"]:
        start_, stop = RULES.get(rule, RULES["all"])
        f = t[
            (t.ms >= start_)
            & (t.ms < stop)
            & (t.pool == ("primary" if rule == "primary_native" else "expanded"))
        ]
        if rule == "top30":
            f = f[f.primary]
        if rule == "momentum30":
            f = f[f.intra]
        if rule == "top30_common":
            common = set(zip(ranks.date, ranks.stock_id))
            f = f[
                f.primary
                & pd.Series(
                    [(r.date, r.stock_id) in common for r in f.itertuples()],
                    index=f.index,
                )
            ]
        f = f.assign(notional=f.entry_price * f.quantity).sort_values(
            ["date", "ms", "score", "notional", "stock_id"],
            ascending=[True, True, False, False, True],
        )
        eligible = (
            sorted(diag[diag.pool == "primary"].date)
            if rule == "primary_native"
            else dates
        )
        if rule in ("momentum30", "top30_common"):
            eligible = sorted(ranks.date.unique())
        for day in eligible:
            z = f[f.date == day]
            for mode, size, stress in itertools.product(
                ["fixed", "structure", "range", "sized"]
                if rule == "all"
                else ["fixed"],
                ["one", "capital"],
                ["base", "tick", "delay0", "delay250", "delay1000"],
            ):
                data = dict(status="NO_SIGNAL", net=0, gross=0)
                sel = {}
                for r in z.itertuples():
                    data = idx[r.uid, mode, size, stress, rule == "flat1030"]
                    sel = dict(
                        uid=r.uid,
                        stock_id=r.stock_id,
                        ms=r.ms,
                        time=r.time,
                        slot=r.slot,
                    )
                    if data["status"] not in ("CAP", "RISK_SKIP", "STRUCTURE_INVALID"):
                        break
                rows.append(
                    dict(
                        date=day,
                        rule=rule,
                        mode=mode,
                        size=size,
                        stress=stress,
                        **sel,
                        **data,
                    )
                )
    acc = save("daily", rows)
    out = []
    rolling = []
    for keys, g in acc.groupby(["rule", "mode", "size", "stress"]):
        closed = g[g.status == "CLOSED"]
        rec = dict(zip(["rule", "mode", "size", "stress"], keys))
        top = closed.net.max()
        out.append(
            dict(
                **rec,
                **stats(
                    g[
                        ~g.status.isin(
                            [
                                "NO_SIGNAL",
                                "CAP",
                                "RISK_SKIP",
                                "STRUCTURE_INVALID",
                                "NO_FILL",
                            ]
                        )
                    ]
                ),
                sessions=len(g),
                no_signal=(g.status == "NO_SIGNAL").sum(),
                no_fill=(g.status == "NO_FILL").sum(),
                unresolved=(g.status == "UNRESOLVED").sum(),
                risk_skip=g.status.isin(
                    ["RISK_SKIP", "STRUCTURE_INVALID", "CAP"]
                ).sum(),
                ex_best=closed.net.sum() - top,
                ex_best_day=closed.net.sum() - top,
                avg_stop=closed.r_pct.mean(),
                avg_lots=closed.lots.mean(),
                pre1210=closed[closed.date <= "20261210"].net.sum(min_count=1),
                later=closed[closed.date > "20261210"].net.sum(min_count=1),
            )
        )
        for j in range(10, len(g), 5):
            future = g.iloc[j : j + 5]
            c = future[future.status == "CLOSED"]
            rolling.append(
                dict(
                    **rec,
                    history_end=g.date.iloc[j - 1],
                    start=future.date.iloc[0],
                    end=future.date.iloc[-1],
                    days=len(future),
                    n=len(c),
                    net=c.net.sum(min_count=1),
                    ev=c.net.mean(),
                    unresolved=(future.status == "UNRESOLVED").sum(),
                )
            )
    save("rolling", rolling)
    dates = set(pd.read_csv(OUT / "audit_1210.csv", dtype=str).date)
    base = acc[
        (acc.stress == "base")
        & (acc["mode"] == "fixed")
        & (acc["size"] == "one")
        & acc.date.isin(dates)
    ]
    uids = set(base[base.rule == "all"].uid.dropna())
    save(
        "reselection_1210",
        [
            dict(
                rule=k,
                new=len(set(g.uid.dropna()) - uids),
                **stats(g[g.status.isin(["CLOSED", "UNRESOLVED"])]),
            )
            for k, g in base.groupby("rule")
        ],
    )
    return acc, save("accounts", out)


def loss(t, h):
    t = t.copy()
    quick = h[h.h == 30].set_index("uid").gross
    t["gross30"] = t.uid.map(quick)
    t["C_cost_uncovered"] = (t.net < 0) & (t.mfe > 0) & (t.peak_net <= 0)
    t["loss_type"] = np.select(
        [
            t.net.isna(),
            t.net >= 0,
            t.peak_net > 0,
            (t.net + t.entry_wedge >= 0) & (t.entry_wedge > 0),
            t.C_cost_uncovered,
            t.gross30 < 0,
            t.reason.eq("STOP_LOSS"),
        ],
        ["NA", "NONLOSS", "B", "D", "C", "A", "E"],
        "F",
    )
    t["D_execution_sensitive"] = (t.net < 0) & (
        (t.net + t.entry_wedge >= 0) | ~t.fillable_5s
    )
    t["stop_flag"] = t.reason.eq("STOP_LOSS")
    t["tail"] = False
    for _, g in t[t.net < 0].groupby("pool"):
        t.loc[g.nsmallest(int(np.ceil(len(g) * 0.2)), "net").index, "tail"] = True
    save("signals", t)
    main = t[t.pool == "expanded"]

    def segment(key, group):
        return dict(
            segment=key,
            **stats(group),
            wedge=group.entry_wedge.mean(),
            spread=group.spread.mean(),
            false_break=group.failed_3m.dropna().astype(float).mean(),
            mfe=group.mfe.mean(),
            mae=group.mae.mean(),
            score=group.score.mean(),
            stop=group.stop_flag.sum(),
        )

    slots = [
        segment(s, main[main.slot == s])
        for s in ["0900", "0905", "0910", "0915", "0930", "1000", "1030+"]
    ]
    save("slots", slots)
    save("loss_types", [segment(k, g) for k, g in main.groupby("loss_type")])
    cols = "ms gap open_ret vwap_gap accel flow vol_ratio volume_delta large_trade_delta depth spread asklots bidlots relative_strength_5m sync location vol first_green_s mfe mae giveback entry_wedge r_pct age_ms".split()
    save(
        "features",
        [
            dict(
                group=name,
                feature=k,
                n=g[k].count(),
                median=g[k].median(),
                mean=g[k].mean(),
            )
            for name, g in [
                ("win", main[main.net > 0]),
                ("loss", main[main.net < 0]),
                ("tail", main[main["tail"]]),
            ]
            for k in cols
        ],
    )
    market_rows = []
    for k, level in [
        ("market_regime", None),
        ("benchmark_vwap_gap", 0),
        ("benchmark_return_5m", 0),
        ("mkt_range", 0.005),
        ("breadth", 0.5),
        ("mkt_volume", 1000),
        ("concentration", 0.15),
        ("sync", 0.5),
    ]:
        labels = (
            main[k]
            if level is None
            else np.where(
                main[k].isna(),
                "NA",
                np.where(main[k] >= level, ">=" + str(level), "<" + str(level)),
            )
        )
        for val, g in main.groupby(labels):
            market_rows.append(segment(k + "_" + val, g))
    save("market", market_rows)


def main():
    sessions = inventory()
    for row in sessions.itertuples():
        m = read(R / "runs" / row.run / "run_manifest.json")
        assert (
            m.pop("manifest_hash")
            == row.manifest
            == hashlib.sha256(canonical_bytes(m)).hexdigest()
        )
        if row.used:
            assert (
                row.verified
                and row.coverage == "FULL_SESSION"
                and row.market_context_ticks > 0
            )
    assert not sessions[sessions.used].date.duplicated().any()
    objs = [pickle.load(open(p, "rb")) for p in sorted(C.glob("*/replay.pkl"))]
    t, h, v, ranks, peers = [
        pd.DataFrame([row for obj in objs for row in obj[i]]) for i in range(5)
    ]
    files = [pickle.load(open(p, "rb")) for p in sorted(C.glob("*/signals.pkl"))]
    diag = save("funnel", [q for obj in files for q in obj[1]])
    save(
        "coverage",
        pd.DataFrame(
            [q for obj in files for q in obj[2]],
            columns=[
                "date",
                "pool",
                "stock",
                "ticks",
                "books",
                "first_serial",
                "serial_breaks",
            ],
        ),
    )
    save("marks", h)
    save("controls", peers)
    save("ranks", ranks)
    save(
        "selection",
        [
            dict(
                group=k,
                horizon=m,
                n=g["bp" + str(m)].count(),
                days=g.date.nunique(),
                avg=g["bp" + str(m)].mean(),
                win=(g["bp" + str(m)].dropna() > 0).mean(),
                continuation=(g.loc[g.ret5 > 0, "bp" + str(m)].dropna() > 0).mean(),
                persistent=(
                    (g[["bp30", "bp60", "bp90"]].dropna() > 0).all(axis=1)
                ).mean(),
            )
            for k, g in [
                ("all", ranks),
                ("top30", ranks[ranks.top]),
                ("momentum30", ranks[ranks["rank"] <= 30]),
            ]
            for m in (30, 60, 90)
        ],
    )
    audit(t)
    loss(t, h)
    horizon_summary(h, peers)
    acc, arms = accounts(t, v, diag, ranks)
    ledger = [
        dict(family="account", variant="_".join(k))
        for k in arms[["rule", "mode", "size", "stress"]].values.tolist()
    ]
    ledger.extend(
        dict(family="horizon", variant=f"{pool}_{h}")
        for pool in ["expanded", "primary"]
        for h in H
    )
    ledger.extend(
        dict(family="selection", variant=f"{g}_{h}")
        for g in ["all", "top30", "momentum30"]
        for h in [30, 60, 90]
    )
    for i, x in enumerate(ledger):
        x.update(
            id=f"IED1-{i + 1:03}",
            state="DISCOVERY",
            alpha=0,
            endpoint="net_TWD_per_trade" if x["family"] != "selection" else "net_bp",
        )
    save("ledger", ledger)
    primary = t[t.pool == "expanded"]
    checks = []
    for title, g in [
        ("all", primary),
        ("prefix", primary[primary.valid_serial_prefix]),
        ("prefix_offer", primary[primary.valid_serial_prefix & primary.fillable_5s]),
        ("early", primary[primary.ms < 900000]),
        ("late", primary[primary.ms >= 900000]),
    ]:
        checks.append(dict(group=title, **stats(g)))
    save("quality", checks)
    paired = pd.read_csv(OUT / "paired.csv")
    pm = paired[paired.uid.str.contains("_expanded_")]
    compare = []
    for sec, g in pm.groupby("h"):
        lo, hi = boot(g.uid.str[:8], g.mid_diff)
        compare.append(
            dict(
                h=sec,
                n=len(g),
                signal=g.mid_strategy.mean(),
                peer=g.mid_peer.mean(),
                mid_diff=g.mid_diff.mean(),
                lo=lo,
                hi=hi,
            )
        )
    save("midpoint", compare)
    ref = acc[
        (acc.stress == "base") & (acc["mode"] == "fixed") & (acc["size"] == "one")
    ].pivot(index="date", columns="rule", values="net")
    compare = []
    for rule in RULES:
        diff = (ref[rule] - ref["all"]).dropna()
        lo, hi = boot(diff.index, diff)
        compare.append(
            dict(
                rule=rule,
                days=len(diff),
                total=diff.sum(),
                mean_per_day=diff.mean(),
                lo=lo,
                hi=hi,
            )
        )
    save("paired_days", compare)
    meta = {
        "closed_signals": int(primary.net.count()),
        "eligible_signals": len(primary),
        "signal_net": float(primary.net.sum()),
        "days": len(sessions[sessions.used]),
        "expanded_days": len(diag[diag.pool == "expanded"]),
        "account_baseline": arms.query(
            "rule=='all' and mode=='fixed' and size=='one' and stress=='base'"
        )
        .iloc[0]
        .to_dict(),
        "seed": SEED,
        "draws": N,
        "date_cut": "20261229",
        "status": "DISCOVERY_ONLY",
        "OOS": None,
        "floor": 780,
        "registered": len(ledger),
        "P0": "NOT_READY",
        "baseline_commit": "eee23b11dbba2c59621b6bdfefbc2401779b3e8c",
        "cost": read(P / "cost_model_v01/confirmed_v1/profile.json"),
        "files": {
            str(p): sha(p)
            for p in sorted(
                [
                    *OUT.glob("*.csv"),
                    OUT / "prior.tsv",
                    *Path(".").glob("*.py"),
                    Path("decode.cpp"),
                    Path("run.sh"),
                    Path("requirements.txt"),
                    P / "yuanta_live_runtime_v01/strategy.py",
                    P / "cost_model_v01/orders.py",
                    P / "cost_model_v01/model.py",
                    next(
                        (P / "signal_lab/price_first_study").glob(
                            "擴大池同規則一張逐日*"
                        )
                    ),
                ]
            )
        },
    }
    (OUT / "summary.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(len(t), len(arms), len(ledger))


if __name__ == "__main__":
    main()
