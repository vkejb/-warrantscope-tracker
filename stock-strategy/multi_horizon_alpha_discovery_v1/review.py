import subprocess

import pandas as pd
from study import O

from execution_data_audit_v1.local import R, read


def inventory():
    ledger = read(R / "trial_ledger_v01/discovery/results.json")["family_counts"]
    prior = pd.read_csv(
        R / "intraday_edge_discovery_v1/results/prior.tsv", sep="\t"
    ).set_index("module")
    files = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", "723f66a", "--", "."], cwd=R, text=True
    ).splitlines()
    mods = {
        p.split("/")[0]
        for p in files
        if "/" in p
        and p.lower().endswith(".md")
        and ("readme" in p.lower() or "report" in p.lower())
    }
    rows = [
        dict(
            module=k,
            ledger=ledger.get(k),
            document=k in mods,
            prior=prior.loc[k, "decision"] if k in prior.index else "",
        )
        for k in sorted(mods | set(ledger) | set(prior.index))
    ]
    pd.DataFrame(rows).to_csv(O / "prior.csv", index=False)
    print(len(rows), sum(ledger.values()), len(ledger))


def paired():
    e = pd.read_csv(O / "events.csv", dtype={"clock": str, "h": str})
    g = e[
        (e.source == "native")
        & (e["rank"] <= 5)
        & (e.status == "OK")
        & (e.clock != "auction")
    ]
    wide = g.pivot(index=["date", "code", "h"], columns="clock", values="net")
    rows = []
    for alt in ["0900", "0915", "0930"]:
        common = wide[["0905", alt]].dropna()
        for h, x in common.groupby(level="h"):
            z = x.groupby(level="date").mean()
            rows.append(
                dict(
                    h=h,
                    compared=alt,
                    n=len(x),
                    days=len(z),
                    base=z["0905"].mean(),
                    other=z[alt].mean(),
                    difference=(z[alt] - z["0905"]).mean(),
                )
            )
    pd.DataFrame(rows).to_csv(O / "paired.csv", index=False, float_format="%.5f")
    ledger = []
    for f in ["mark_summary", "summary", "cash_summary"]:
        for r in pd.read_csv(O / (f + ".csv"), dtype={"clock": str}).to_dict("records"):
            if r.get("source", "native") == "native":
                label = r.get("group", r.get("top"))
                ledger.append(
                    dict(
                        family=f,
                        clock=r["clock"],
                        h=r["h"],
                        cohort=label,
                        primary_peer=f == "mark_summary"
                        and label == "Top5"
                        and r["h"] == "D10",
                        status="DISCOVERY_ONLY",
                    )
                )
    pd.DataFrame(ledger).to_csv(O / "ledger.csv", index=False)


if __name__ == "__main__":
    inventory()
    paired()
