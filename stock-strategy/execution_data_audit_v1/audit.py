import gzip
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np
import orjson
import pandas as pd
from local import V, cost, daily, dates, read, runs, tape, temp, valid

O = Path(__file__).parent / "results"


def snapshot(b, t, side, lots):
    w = b[(b[:, 1] > t) & (b[:, 1] <= t + 5000)]
    g = w[valid(w)]
    ok = g[g[:, side + 4] >= lots]
    return dict(
        updates=len(w),
        zero_bid=sum(w[:, 2] == 0),
        negative_ask=sum(w[:, 3] < 0),
        valid=len(g),
        max_qty=w[:, side + 4].max(initial=0),
        partial_only=len(g) > 0 and not len(ok),
        fill=int(ok[0, 1]) if len(ok) else None,
    )


def main():
    out = []
    cases = []
    checks = []
    native = {}
    d = "20261230"
    for k in ["ticks", "books"]:
        prev = 0
        with gzip.open(runs[d] / (k + ".jsonl.gz")) as f:
            for line in f:
                r = orjson.loads(line)
                c = r["stock_id"]
                n = native.setdefault(c, Counter())
                n[k] += 1
                n["nonregular"] += r["board"] != "REGULAR"
                n["seq_back"] += r["callback_seq"] <= prev
                prev = r["callback_seq"]
                v = r.get("cumulative_volume")
                if v is not None:
                    n[k + "_cum_count"] += 1
                    n[k + "_cum_drop"] += float(v) < n[k + "_last"]
                    n[k + "_last"] = float(v)
                n["both_native"] += all(
                    r.get(x) != None for x in ("total_buy_volume", "total_sell_volume")
                )
    pd.DataFrame.from_dict(native, orient="index").fillna(0).to_csv(
        O / "native.csv", index_label="code"
    )
    dailyv = pd.read_csv(V / "results/daily.csv")
    src = Path(temp.name) / "full.cpp"
    src.write_text(
        (V / "raw.cpp")
        .read_text()
        .replace("ms<0||ms>16200000", "ms < -600000 || ms>16800000")
    )
    exe = Path(temp.name) / "full"
    subprocess.run(["clang++", "-O3", "-std=c++17", src, "-lz", "-o", exe], check=True)
    for d in runs:
        full = np.frombuffer(
            subprocess.check_output(
                [exe, runs[d] / "ticks.jsonl.gz"], stderr=subprocess.DEVNULL
            ),
            np.int32,
        ).reshape(-1, 9)
        full = full[(full[:, 8] >= 0) & (full[:, 8] <= 16200000)]
        e, _ = daily(d)
        a, _ = daily(d, True)
        b = tape(d, "books")
        t = tape(d, "ticks")
        for s in read(runs[d] / "watchlist.json")["stocks"]:
            c = s["stock_id"]
            w = b[b[:, 0] == int(c)]
            u = t[t[:, 0] == int(c)]
            lag = u[:, 1] - u[:, 8]
            vol = u[:, 3].sum()
            out.append(
                dict(
                    date=d,
                    code=c,
                    market=s["market"],
                    ticks=len(u),
                    sum_qty=vol,
                    exchange_window_qty=full[full[:, 0] == int(c), 3].sum(),
                    early_shares=a[c].shares if c in a else None,
                    shares=e[c].shares if c in e else None,
                    serial_jump=sum_np(np.diff(u[:, 7]) != 1),
                    lag_p50=np.median(lag) if len(u) else None,
                    negative=sum_np(lag < 0),
                    late3s=sum_np(lag > 3000),
                    books=len(w),
                    invalid=sum_np(~valid(w)),
                    crossed=sum_np((w[:, 2] > w[:, 3]) & (w[:, 3] > 0)),
                    back=sum_np(np.diff(w[:, 1]) < 0),
                    ties=sum_np(np.diff(w[:, 1]) == 0),
                )
            )
            for r in dailyv[
                (dailyv.date == int(d))
                & (dailyv.stock == int(c))
                & (dailyv.pool == "primary")
                & (dailyv.kind == "V1")
            ].itertuples():
                w[:, 1] = np.maximum.accumulate(w[:, 1])
                en = snapshot(w, r.ms + r.delay, 3, r.lots)
                ex = snapshot(w, r.planned_exit + r.delay, 2, r.lots)
                state = (
                    "NO_ENTRY"
                    if en["fill"] == None
                    else ("EXIT_UNKNOWN" if ex["fill"] == None else "CLOSED")
                )
                checks.append(
                    dict(
                        date=d,
                        code=c,
                        delay=r.delay,
                        state=state,
                        match=state == r.state,
                        fee_ok=state != "CLOSED"
                        or cost(
                            round(r.offer * 1000 * r.lots), round(r.bid * 1000 * r.lots)
                        )
                        == r.fee,
                        force=r.planned_exit == 5400000,
                    )
                )
                if (d, c) in [
                    ("20261120", "6456"),
                    ("20261211", "2464"),
                    ("20261223", "6221"),
                ]:
                    side = 3 if c == "6221" else 2
                    z = (r.ms if side == 3 else r.planned_exit) + r.delay
                    after = w[(w[:, 1] > z) & valid(w) & (w[:, side + 4] >= r.lots)]
                    cases.append(
                        dict(
                            date=d,
                            code=c,
                            delay=r.delay,
                            lots=r.lots,
                            target=z,
                            first_later=after[0, 1] if len(after) else None,
                            low=e[c].low,
                            prev=daily(dates[dates.index(d) - 1])[0][c].close,
                            force_fill=snapshot(w, 5400000 + r.delay, 2, r.lots)[
                                "fill"
                            ],
                            **(en if side == 3 else ex),
                        )
                    )
    for name, rows in [("volume", out), ("cases", cases), ("replay", checks)]:
        pd.DataFrame(rows).to_csv(O / (name + ".csv"), index=False)


sum_np = np.count_nonzero
if __name__ == "__main__":
    main()
