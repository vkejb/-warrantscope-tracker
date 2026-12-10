"""Immutable offline research bundles. The manifest is the completion marker."""
import csv
import json
import sys
from pathlib import Path

from cost_model_v01.evidence import ROOT, digest, write


def publish(directory, package, sources, rows, summary, report):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    with (directory / 'trades.csv').open('x', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    write(directory / 'summary.json', summary)
    (directory / 'report.md').write_text(report, encoding='utf-8')
    inputs = set(sources) | set((ROOT / package.replace('.', '/')).glob('*.py'))
    inputs.update([Path(__file__), ROOT/'cost_model_v01/evidence.py', ROOT/package.replace('.', '/')/'README.md'])
    write(directory / 'run_manifest.json', {
        'evidence': 'DISCOVERY_ONLY', 'command': f'python3 -m {package}.run NEW_DIRECTORY',
        'inputs': {str(p.relative_to(ROOT)): digest(p) for p in sorted(inputs)},
        'outputs': {n: digest(directory/n) for n in ('trades.csv','summary.json','report.md')},
    })
