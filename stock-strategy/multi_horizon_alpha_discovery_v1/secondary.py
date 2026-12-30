from datetime import datetime

import numpy as np
import pandas as pd
from study import CLOCK, D, H, O, cutoff, outcome, seal, timestamp

from execution_data_audit_v1.local import (
    RUN,
    R,
    daily,
    dates,
    read,
    runs,
    sha,
    tape,
    valid,
)


def main():
    sessions = []
    events = []
    for i, d in enumerate(dates):
        if d < "20260917":
            continue
        D[i], _ = daily(d, True)
    D[dates.index("20260916")], _ = daily("20260916", True)
    src = (
        pd.read_csv(R / "intraday_edge_discovery_v1/results/calendar.csv")
        .set_index("date")
        .state.to_dict()
    )
    for p in sorted(RUN.glob("2026*/run_manifest.json")):
        j = read(p)
        s = j.get("started_at")
        if not s:
            continue
        d = (
            datetime.fromtimestamp(
                timestamp(s),
                tz=datetime.fromisoformat("2026-01-01T00:00:00+08:00").tzinfo,
            )
        ).strftime("%Y%m%d")
        if d > "20261230":
            continue
        a = dict(
            date=d,
            run=p.parent.name,
            status=j["status"],
            calendar=src.get(int(d)),
            included=runs.get(d) == p.parent,
            hash=sha(p),
            extra_events=0,
        )
        sessions.append(a)
        if (
            d not in DATES
            or d in runs
            or j["status"] not in ("COMPLETE", "PARTIAL_SESSION")
        ):
            continue
        i = dates.index(d)
        z = seal(dates[i - 1])
        if (
            not z
            or z["seal_hash"] != j.get("stage_a_seal_hash")
            or not (p.parent / "books.jsonl.gz").exists()
        ):
            continue
        if timestamp(z["created_at"]) >= cutoff(d):
            continue
        runs[d] = p.parent
        arr = tape(d, "books")
        arr = arr[valid(arr)]
        for r in z["stocks"]:
            c = r["stock_id"]
            w = arr[arr[:, 0] == int(c)]
            w[:, 1] = np.maximum.accumulate(w[:, 1])
            for clock in list(CLOCK)[1:]:
                for h in H:
                    v = outcome(i, c, clock, h, w)
                    events.append(
                        dict(
                            date=d,
                            run=p.parent.name,
                            calendar=a["calendar"],
                            code=c,
                            rank=r["rank"],
                            clock=clock,
                            h=h,
                            status=v["status"],
                            net=v.get("net"),
                        )
                    )
                    a["extra_events"] += v["status"] == "OK"
        del runs[d]
    pd.DataFrame(sessions).to_csv(O / "sessions.csv", index=False)
    x = pd.DataFrame(events)
    x.to_csv(O / "secondary.csv", index=False, float_format="%.6f")
    x.groupby(["calendar", "clock", "h"], dropna=False).net.agg(
        ["size", "count", "mean"]
    ).to_csv(O / "secondary_summary.csv")


DATES = set(dates[dates.index("20260917") :])
if __name__ == "__main__":
    main()
