from match import *


def verify():
    sig = (
        pd.read_csv(V / "results/signals.csv")
        .query("pool=='expanded'")
        .set_index("uid")
    )
    h = pd.read_csv(V / "results/marks.csv").set_index("uid")
    x = sig.join(h[h.h == 600][["mid_bp", "net_bp"]]).join(
        h[h.h == 60].mid_bp.rename("mid60")
    )
    c = (
        pd.read_csv(V / "results/controls.csv")
        .merge(x[["ms", "mid_bp"]], left_on="uid", right_index=True)
        .dropna(subset=["mid600", "mid_bp"])
    )
    z = c.groupby(["uid", c.control_ms < c.ms]).mid600.mean().unstack().dropna()
    sides = z.rsub(x.loc[z.index, "mid_bp"], axis=0)
    pair = c.groupby("uid").mid600.agg(["mean", "size"]).query("size>=2")
    y = x.dropna(subset=["mid_bp"])
    r = y[
        (y.mid > y.breakout_boundary_price)
        & (y.mid * (1 + y.mid60 / 1e4) < y.breakout_boundary_price - 1e-8)
    ]
    d = pd.read_csv(O / "decomposition.csv").set_index("uid").loc[y.index]
    vals = dict(
        signals=len(x),
        marked=len(y),
        mid_bp=y.mid_bp.mean(),
        net_bp=y.net_bp.mean(),
        matched=len(pair),
        paired_bp=(y.loc[pair.index, "mid_bp"] - pair["mean"]).mean(),
        sides=len(sides),
        early=sides[True].mean(),
        late=sides[False].mean(),
        snap=len(r),
        return60_600=((1 + r.mid_bp / 1e4) / (1 + r.mid60 / 1e4) - 1).mean() * 1e4,
        limit_bp=d.limit_bp.mean(),
    )
    expected = [
        169,
        152,
        9.018,
        -62.423,
        146,
        -20.721,
        135,
        -54.969,
        3.820,
        30,
        17.799,
        28.11,
    ]
    rows = [
        dict(
            key=k,
            target=t,
            value=v,
            difference=v - t,
            ok=abs(v - t) < (0.005 if k == "limit_bp" else 0.00051),
        )
        for (k, v), t in zip(vals.items(), expected)
    ]
    save("audit", rows)
    sides.rename(columns={False: "late_diff", True: "early_diff"}).to_csv(
        O / "sides.csv"
    )
    save(
        "components",
        [
            dict(field=k, n=d[k].count(), mean=d[k].mean())
            for k in d
            if k.endswith("_bp") or k.startswith(("offer_bp", "within", "limit_ok"))
        ],
    )
    print(vals)


if __name__ == "__main__":
    verify()
