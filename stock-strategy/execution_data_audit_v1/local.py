import csv
import hashlib
import subprocess
import tempfile
from collections import namedtuple
from pathlib import Path

import numpy as np
import orjson

R = Path(__file__).resolve().parents[1]
V = R / "intraday_edge_discovery_v2"
S = R / "shadow_daily_runner/runtime"
RUN = R / "yuanta_intraday_shadow_v01/runtime/runs"
dates = [
    r["date"].replace("-", "")
    for r in csv.DictReader(open(S / "trading_calendar.csv"))
    if r["date"] <= "2026-12-30"
]


def read(p):
    return orjson.loads(p.read_bytes())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


runs = {
    i["date"]: RUN / i["run"]
    for i in read(V / "results/manifest.json")["inputs"]
    if i["pool"] == "primary"
}
(runs["20261230"],) = RUN.glob("20261230*")
temp = tempfile.TemporaryDirectory()


def tape(d, k):
    p = V / "cache" / (d + "primary") / (k + ".bin")
    n = 8 if "books" in k else 9
    if p.exists():
        return np.memmap(p, dtype="i", mode="r").reshape(-1, n)
    f = runs[d] / (k + ".jsonl.gz")
    if not f.exists():
        return np.empty((0, n), "i")
    exe = Path(temp.name) / "raw"
    if not exe.exists():
        subprocess.run(
            ["clang++", "-O3", "-std=c++17", V / "raw.cpp", "-lz", "-o", exe],
            check=True,
        )
    return np.frombuffer(
        subprocess.check_output([exe, f], stderr=subprocess.DEVNULL), np.int32
    ).reshape(-1, n)


def valid(b):
    return (
        (b[:, 2] > 0)
        & (b[:, 3] >= b[:, 2])
        & (b[:, 3] < 9999900)
        & (b[:, 6] > 0)
        & (b[:, 7] > 0)
    )


def number(x):
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return 0.0


Bar = namedtuple(
    "Bar", "date open high low close shares amount market outstanding flag upper lower"
)


def daily(d, early=False):
    out = {}
    sources = []
    for m in ("twse", "tpex"):
        folder = S / "raw" / f"{m}_eod_{d}"
        ms = sorted(
            [read(f) for f in folder.glob("*.metadata.json")],
            key=lambda r: r["retrieved_at_utc"],
        )
        ms = [
            v
            for v in ms
            if (folder / (v["sha256"] + (".json" if m == "twse" else ".csv"))).exists()
        ]
        if m == "twse":
            ms = [
                v
                for v in ms
                if b"tables" in (folder / (v["sha256"] + ".json")).read_bytes()
            ]
        if not ms:
            continue
        meta = ms[0 if early else -1]
        p = folder / (meta["sha256"] + (".json" if m == "twse" else ".csv"))
        assert sha(p) == meta["sha256"]
        sources.append((d, m, meta["retrieved_at_utc"], meta["sha256"]))
        if m == "twse":
            rows = [
                r
                for t in read(p)["tables"]
                if "證券代號" in t.get("fields", [])
                for r in t["data"]
            ]
        else:
            rows = csv.reader(p.read_text("cp950", errors="replace").splitlines())
        for r in rows:
            if not r:
                continue
            c = r[0].strip()
            if len(c) != 4 or not c.isdigit() or (c.startswith("0") and c != "0050"):
                continue
            if m == "twse":
                o, h, l, z = map(number, r[5:9])
                v, a = map(number, [r[2], r[4]])
                delta = r[9] + r[10]
                sh = u = b = 0
            else:
                o, h, l, z, v, a = map(number, [*r[4:7], r[2], *r[7:9]])
                delta = r[3]
                sh, u, b = map(number, r[14:17])
            out[c] = Bar(d, o, h, l, z, v, a, m, sh, delta, u, b)
    return out, sources


def cost(a, z, day=True):
    return (
        max(20, a * 855 // 1000000)
        + max(20, z * 855 // 1000000)
        + z * (15 if day else 30) // 10000
    )
