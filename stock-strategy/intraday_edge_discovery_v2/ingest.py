from pathlib import Path
import hashlib, subprocess, json, csv, concurrent.futures as futures

V = Path("../intraday_edge_discovery_v1")
R = Path("../yuanta_intraday_shadow_v01/runtime/runs")
C = Path("cache")
O = Path("results")


def digest(f):
    h = hashlib.sha256()
    with f.open("rb") as fp:
        for b in iter(lambda: fp.read(1048576), b""):
            h.update(b)
    return h.hexdigest()


def jobs():
    for d in csv.DictReader((V / "results/sessions.csv").open()):
        if d["used"] == "True":
            for pool in ["primary", "expanded"]:
                if pool == "primary" or d["expanded_ticks"] not in ("NA", "0"):
                    yield d["date"], pool, d["run"], d["manifest"]


def extract(job):
    day, pool, r, h = job
    p = R / r
    m = json.loads((p / "run_manifest.json").read_text())
    assert (
        m["manifest_hash"] == h
        and digest(p / "watchlist.json") == m["artifacts"]["watchlist.json"]
    )
    sub = C / (day + pool)
    sub.mkdir(exist_ok=True)
    w = json.loads((p / "watchlist.json").read_text())
    assert str(w["signal_date"]).replace("-", "") < day
    if pool == "expanded":
        w = w["expanded_shadow_universe"]
        assert (
            w["seal_hash"] == m["expanded_universe_seal_hash"]
            and str(w["signal_date"]).replace("-", "") < day
        )
    for key in ("ticks", "books"):
        name = ("expanded_" if pool == "expanded" else "") + key
        src = p / (name + ".jsonl.gz")
        assert digest(src) == m["artifacts"][src.name]
        with (sub / (key + ".bin")).open("wb") as f:
            count = int(
                subprocess.run(
                    ["cache/raw", str(src)],
                    check=True,
                    stdout=f,
                    stderr=subprocess.PIPE,
                ).stderr
            )
        assert count == m["event_counts"][name]
    (sub / "sealed.json").write_text(
        json.dumps(sorted(x["stock_id"] for x in w["stocks"]))
    )
    print(day, pool, flush=True)


if __name__ == "__main__":
    C.mkdir(exist_ok=True)
    O.mkdir(exist_ok=True)
    assert digest(Path("SPEC.md")) == Path("SPEC.sha256").read_text().split()[0]
    for f, h in json.loads((V / "results/summary.json").read_text())["files"].items():
        assert digest(V / f) == h, f
    subprocess.run(
        ["clang++", "-std=c++17", "-O3", "raw.cpp", "-lz", "-o", "cache/raw"],
        check=True,
    )
    with futures.ProcessPoolExecutor(3) as ex:
        list(ex.map(extract, jobs()))
