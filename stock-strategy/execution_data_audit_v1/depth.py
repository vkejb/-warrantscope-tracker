import csv
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
from local import S, V, daily, number, read, runs, temp


def compare(d, exe):
    e, s = daily(d, True)
    data = {}
    rows = []
    for _, m, _, h in s:
        p = S / "raw" / f"{m}_eod_{d}"
        if m == "twse":
            for t in read(p / (h + ".json"))["tables"]:
                if "證券代號" in t.get("fields", []):
                    for r in t["data"]:
                        data[r[0]] = list(map(number, r[11:15]))
        else:
            for r in csv.reader(
                (p / (h + ".csv")).read_text("cp950", errors="replace").splitlines()
            ):
                if len(r) > 13:
                    data[r[0].strip()] = list(map(number, r[10:14]))
    last = {}
    packet = np.frombuffer(
        subprocess.check_output(
            [exe, runs[d] / "books.jsonl.gz"], stderr=subprocess.DEVNULL
        ),
        np.int32,
    ).reshape(-1, 8)
    for r in packet:
        last[str(r[0])] = r
    for c, r in last.items():
        if c not in data or c not in e:
            continue
        for i, side in enumerate(("buy", "sell")):
            p, q = data[c][i * 2 : i * 2 + 2]
            a = r[2 + i] / 100
            b = r[6 + i]
            rows.append(
                dict(
                    date=d,
                    code=c,
                    market=e[c].market,
                    side=side,
                    after_close=r[1] >= 16200000,
                    price_ok=a == p and p > 0,
                    positive=min(q, b) > 0,
                    equal=b == q,
                    ratio=b / q if q > 0 else None,
                )
            )
    return rows


if __name__ == "__main__":
    src = Path(temp.name) / "close.cpp"
    src.write_text(
        (V / "raw.cpp")
        .read_text()
        .replace("ms<0||ms>16200000", "ms<15300000||ms>16800000")
    )
    exe = Path(temp.name) / "close"
    subprocess.run(["clang++", "-O3", "-std=c++17", src, "-lz", "-o", exe], check=True)
    pd.DataFrame([row for d in runs for row in compare(d, exe)]).to_csv(
        Path(__file__).parent / "results/depth.csv", index=False
    )
