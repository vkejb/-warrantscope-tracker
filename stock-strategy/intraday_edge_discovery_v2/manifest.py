from ingest import C, V, O, jobs, digest
from pathlib import Path
import csv, json, sys, gzip


def rows(name):
    with (O / name).open() as f:
        return list(csv.DictReader(f))


def main():
    ref = json.loads((V / "results/summary.json").read_text())
    assert digest(Path("SPEC.md")) == Path("SPEC.sha256").read_text().split()[0]
    assert all(x["ok"] == "True" for x in rows("audit.csv"))
    n = sum(1 for _ in (O / "events.csv").open()) - 1
    with gzip.open(O / "all_marks.csv.gz") as f:
        assert sum(1 for _ in f) == 13 * n + 1
    r = rows("contrasts.csv")
    contrasts = [
        dict(
            id=f"IED2C-{i + 1:04}",
            **{k: x[k] for k in ("pool", "kind", "scope", "h", "delay", "control")},
            state="DISCOVERY",
        )
        for i, x in enumerate(y for y in r if y["metric"] == "net")
    ]
    with (O / "contrast_ledger.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(contrasts[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(contrasts)
    paths = [
        *Path(".").glob("*.py"),
        Path("raw.cpp"),
        Path("requirements.txt"),
        Path("run.sh"),
        Path("HOLDOUT.md"),
        Path("SPEC.md"),
        *O.glob("*.csv"),
        O / "all_marks.csv.gz",
        V / "results/summary.json",
        Path("../regime_labels_v01/discovery/eligibility.csv"),
    ]
    version = dict(
        parent="6c6260bacf984ad05380137bd41d4652dc118474",
        spec=digest(Path("SPEC.md")),
        python=sys.version.split()[0],
        events=n,
        registered=len(rows("ledger.csv")),
        contrasts=len(contrasts),
        status="DISCOVERY_ONLY",
        P0="NOT_READY",
        oos=None,
        depth_unit="UNKNOWN",
        cost=ref["cost"],
        seed=20261230,
        draws=2000,
        main=[
            x
            for x in rows("statistics.csv")
            if x["scope"] == "AM"
            and x["delay"] == "0"
            and x["h"] == "600"
            and x["metric"] == "net"
        ],
        inputs=[dict(date=d, pool=p, run=r, manifest=h) for d, p, r, h in jobs()],
        sha256={str(x): digest(x) for x in sorted(paths)},
    )
    (O / "manifest.json").write_text(json.dumps(version, indent=2) + "\n")


if __name__ == "__main__":
    main()
