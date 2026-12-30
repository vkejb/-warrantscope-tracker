import math

import numpy as np
import pandas as pd
from study import D, O, complete

from execution_data_audit_v1.local import daily, dates

START = dates.index("20260917")
idx = {int(d): k for k, d in enumerate(dates)}


def ci(series):
    y = series.dropna()
    if len(y) < 42:
        return (None, None)
    v = np.full(max(idx[d] for d in y.index) - START + 1, np.nan)
    for d, x in y.items():
        v[idx[d] - START] = x
    rng = np.random.default_rng(20261230)
    n = len(v)
    starts = rng.integers(0, n - 20, (2000, math.ceil(n / 21)))
    sel = (starts[:, :, None] + np.arange(21)).reshape(2000, -1)[:, :n]
    return np.nanpercentile(np.nanmean(v[sel], axis=1), [2.5, 97.5])


def group(g):
    yield "All30", g
    for n in [1, 3, 5, 10]:
        yield f"Top{n}", g[g["rank"] <= n]
    for a, b in [(2, 3), (4, 5), (6, 10), (11, 30)]:
        yield f"R{a}-{b}", g[g["rank"].between(a, b)]
    for k in ["READY", "WATCH", "COOLING_BUT_WEAK", "OVERHEATED", "UNKNOWN"]:
        yield k, g[g.state == k]
    for k in ["UP", "DOWN", "UNKNOWN"]:
        yield "env_" + k, g[g.regime == k]


def stats(events):
    rows = []
    dailyrows = []
    ics = []
    for (src, c, h), raw in events.groupby(["source", "clock", "h"]):
        ok = raw[raw.status == "OK"]
        tag = dict(source=src, clock=c, h=h)
        ic = {}
        for d, g in ok.groupby("date"):
            if len(g) >= 5 and g.gross.nunique() > 1:
                ic[d] = -g["rank"].rank().corr(g.gross.rank())
        ics.append(
            dict(
                **tag,
                days=len(ic),
                ic=pd.Series(ic, dtype=float).mean(),
                lo=ci(pd.Series(ic))[0],
                hi=ci(pd.Series(ic))[1],
            )
        )
        bench = ok.groupby("date").net.mean()
        for name, total in group(raw):
            sub = total[total.status == "OK"]
            a = dict(
                **tag,
                group=name,
                possible=len(total),
                n=len(sub),
                days=sub.date.nunique(),
            )
            rows.append(a)
            if not len(sub):
                continue
            z = sub.groupby("date")[
                [
                    "gross",
                    "net",
                    "stress",
                    "mid_bp",
                    "tax30",
                    "vs0050",
                    "vsMarket",
                    "vsPeer",
                    "mfe",
                    "mae",
                    "dd",
                    "gap_bp",
                ]
            ].mean()
            z["vs30"] = z.net - bench
            z["count"] = sub.groupby("date").size()
            z["ic"] = pd.Series(ic, dtype=float)
            if name in ("Top5", "All30"):
                dailyrows.extend(
                    dict(**tag, group=name, date=d, **v)
                    for d, v in z.to_dict("index").items()
                )
            a.update(z.mean().to_dict())
            a["n_peer"] = sub.vsPeer.count()
            a["n_etf"] = sub.vs0050.count()
            for col in ["net", "vsPeer", "vs30", "vs0050", "vsMarket"]:
                a[col + "_days"] = z[col].count()
                a[col + "_lo"], a[col + "_hi"] = ci(z[col])
            s = sub.net
            gain = s[s > 0]
            loss = s[s < 0]
            bystock = sub.groupby("code").net.sum()
            best = bystock.idxmax()
            a.update(
                win=(s > 0).mean(),
                payoff=-gain.mean() / loss.mean(),
                worst_drawdown=sub.dd.min(),
                best_day=z.net.idxmax(),
                best_code=best,
                ex_day=z.net.drop(z.net.idxmax()).mean(),
                ex_stock=sub[sub.code != best].groupby("date").net.mean().mean(),
                day_share=z.net.max() / z.net.clip(lower=0).sum()
                if z.net.max() > 0
                else None,
                stock_share=bystock.max() / bystock.clip(lower=0).sum()
                if bystock.max() > 0
                else None,
            )
            a["embargo_n"] = len(
                z.loc[[d for d in z.index if (idx[d] - START) % 21 == 0]]
            )
            a["embargo_net"] = z.loc[
                [d for d in z.index if (idx[d] - START) % 21 == 0], "net"
            ].mean()
    return rows, dailyrows, ics


def reserve(cap):
    a = round(cap * 1000)
    return a + max(20, a * 855 // 1000000)


def account(g, c, h, n):
    cash = 190000
    pending = []
    positions = []
    high = 190000
    maxdd = 0
    days = []
    trades = []
    realized = 0
    unknown = 0
    equity = peak = 190000
    dd = 0
    for i in range(START, len(dates)):
        d = int(dates[i])
        sel = g.get(d, [])
        entered = 0
        uncertain = 0
        for k, z, a, p in pending:
            if i == k:
                cash += z
            if i == k - 2:
                realized += p
                equity += p
        peak = max(peak, equity)
        dd = min(dd, equity / peak - 1)
        budget = cash
        for r in sel:
            if r.rank > n:
                break
            if pd.isna(r.ceiling):
                uncertain += 1
                continue
            bound = reserve(r.ceiling)
            if bound > budget:
                continue
            budget -= bound
            if pd.isna(r.entry):
                uncertain += int(r.status != "LIMIT_BUY")
                continue
            a = reserve(r.entry)
            if a > bound:
                uncertain += 1
                continue
            cash -= a
            entered += 1
            if r.status == "OK":
                k = int(r.end_index)
                if k == i:
                    realized += r.pnl
                    equity += r.pnl
                pending.append((k + 2, a + r.pnl, a, r.pnl))
            positions.append((int(r.end_index), str(r.code), a, r.status))
            trades.append(
                dict(
                    date=d,
                    clock=c,
                    h=h,
                    top=n,
                    code=r.code,
                    rank=r.rank,
                    basis=a,
                    status=r.status,
                    end_index=r.end_index,
                    pnl=r.pnl,
                )
            )
        assert cash >= 0
        unknown = sum(a for j, code, a, st in positions if j <= i and st != "OK")
        held = sum(a for j, code, a, st in positions if j > i)
        value = equity if not days or np.isfinite(days[-1]["mtm"]) else np.nan
        for j, code, a, st in positions:
            if j > i:
                bar = D[i].get(code)
                if not complete(bar) or (bar and ("除" in bar.flag or "X" in bar.flag)):
                    value = np.nan
                else:
                    value += bar.close * 1000 - a
        if unknown:
            value = np.nan
        if np.isfinite(value):
            high = max(high, value)
            maxdd = min(maxdd, value / high - 1)
        peak = max(peak, equity)
        dd = min(dd, equity / peak - 1)
        days.append(
            dict(
                date=d,
                clock=c,
                h=h,
                top=n,
                entries=entered,
                unknown_orders=uncertain,
                no_list=not sel,
                cash=cash,
                locked=unknown,
                mtm=value,
                mtm_dd_to_gap=maxdd,
                occupied=unknown
                + held
                + sum(a for k, z, a, p in pending if i < k <= i + 2),
                known_realized=realized,
                known_dd=dd,
            )
        )
    t = sum(x["occupied"] for x in days)
    summary = dict(
        clock=c,
        h=h,
        top=n,
        trades=len(trades),
        closed=sum(r["status"] == "OK" for r in trades),
        unknown_orders=sum(x["unknown_orders"] for x in days),
        locked=unknown,
        known_pnl=realized,
        mtm_dd_to_gap=maxdd,
        known_dd=dd,
        utilization=t / (190000 * len(days)),
        turnover=sum(x["basis"] for x in trades) / 190000,
        bp_per_capital_day=realized * 10000 / t if t else None,
    )
    return days, trades, summary


def main():
    e = pd.read_csv(O / "events.csv", dtype={"clock": str, "h": str})
    e.groupby(["source", "clock", "h", "status"]).size().rename("n").to_csv(
        O / "coverage.csv"
    )
    rows, days, ics = stats(e)
    for i in range(START, len(dates)):
        D[i] = daily(dates[i], True)[0]
    a = []
    b = []
    s = []
    for (c, h), g in e[e.source == "native"].groupby(["clock", "h"]):
        lookup = {
            d: list(x.sort_values("rank").itertuples()) for d, x in g.groupby("date")
        }
        for n in (5, 30):
            da, tr, z = account(lookup, c, h, n)
            a.extend(da)
            b.extend(tr)
            s.append(z)
    for name, v in zip(
        ["summary", "daily", "ic", "cash_daily", "cash_orders", "cash_summary"],
        [rows, days, ics, a, b, s],
    ):
        pd.DataFrame(v).to_csv(O / (name + ".csv"), index=False, float_format="%.6f")


if __name__ == "__main__":
    main()
