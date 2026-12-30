"""Seal derived output only. Local event prices and raw depth stay out of Git."""

import csv
import gzip
import hashlib
import io
import json
import sys
from pathlib import Path


def package(root):
    out = root / "results"
    for name in ["events", "marks", "secondary"]:
        p = out / (name + ".csv")
        if not p.exists():
            continue
        with (
            p.open() as f,
            gzip.GzipFile(str(p) + ".gz", "wb", mtime=0) as gz,
            io.TextIOWrapper(gz, encoding="utf8", newline="") as stream,
        ):
            reader = csv.DictReader(f)
            writer = csv.DictWriter(
                stream,
                [
                    k
                    for k in reader.fieldnames
                    if k
                    not in {
                        "qty",
                        "exit_qty",
                        "entry",
                        "exit",
                        "entry_ms",
                        "exit_ms",
                        "ceiling",
                    }
                ],
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(reader)
    files = (
        [
            p
            for p in out.iterdir()
            if p.is_file()
            and p.name != "manifest.json"
            and p.name not in ("events.csv", "marks.csv", "secondary.csv")
        ]
        + list(root.glob("*.py"))
        + list(root.glob("*.md"))
    )
    sha = {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(files)
    }
    data = dict(
        version="V1",
        base="723f66a",
        cutoff="20261230",
        P0="NOT_READY",
        EXP_201_207="FROZEN",
        forward_dates=0,
        sha256=sha,
    )
    (out / "manifest.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    package(Path(sys.argv[1]))
