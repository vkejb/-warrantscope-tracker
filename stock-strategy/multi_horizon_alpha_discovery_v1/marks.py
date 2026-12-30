import pandas as pd
from analysis import START, idx, stats
from study import D, O, market, outcome, pit, timestamp

from execution_data_audit_v1.local import daily, dates


def main():
    for i in range(START - 1, len(dates)):
        D[i], src = daily(dates[i], True)
        pit[i] = {m: timestamp(ts) for d, m, ts, _ in src}
    e = pd.read_csv(
        O / "events.csv", dtype={"clock": str, "h": str, "peer": str, "code": str}
    )
    out = []
    bench = {}
    for r in e[e.clock == "auction"].itertuples():
        i = idx[r.date]
        h = r.h
        v = outcome(i, r.code, "auction", h, marks=True)
        if (i, h) not in bench:
            bench[i, h] = (market(i, h), outcome(i, "0050", "auction", h, marks=True))
        m, b = bench[i, h]
        if "net" in v:
            if m != None:
                v["vsMarket"] = v["gross"] - m
            if "gross" in b:
                v["vs0050"] = v["gross"] - b["gross"]
            if pd.notna(r.peer):
                peer = outcome(i, r.peer, "auction", h, marks=True)
                if "net" in peer:
                    v["vsPeer"] = v["net"] - peer["net"]
        out.append(
            dict(
                source=r.source,
                date=r.date,
                code=r.code,
                rank=r.rank,
                state=r.state,
                regime=r.regime,
                h=h,
                clock="mark",
                execution=r.status,
                **v,
            )
        )
    p = pd.DataFrame(out)
    for name, data in zip(
        ["marks", "mark_summary", "mark_daily", "mark_ic"], [p, *stats(p)]
    ):
        pd.DataFrame(data).to_csv(O / (name + ".csv"), index=False, float_format="%.6f")


if __name__ == "__main__":
    main()
