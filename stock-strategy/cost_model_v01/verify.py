"""Verify a P0 manifest and optionally reproduce its result in a fresh directory."""
import argparse
import importlib
import json
import tempfile
from pathlib import Path

from .evidence import ROOT, digest


def verify(path, replay=False):
    manifest=json.loads(path.read_text())
    for folder,entries in ((ROOT,manifest['inputs']),(path.parent,manifest['outputs'])):
        for relative,expected in entries.items():
            artifact=(folder/relative).resolve()
            if not artifact.is_relative_to(folder.resolve()) or digest(artifact)!=expected:
                raise ValueError(f'hash mismatch: {relative}')
    if replay:
        module=manifest['module']
        if module not in ('trial_ledger_v01','cost_model_v01','execution_simulator_v02'):
            raise ValueError('unknown research module')
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'replay'
            importlib.import_module(module+'.run').main(target)
            if (target/'run_manifest.json').read_bytes()!=path.read_bytes():
                raise ValueError('replay differs')
    print(manifest['module'], 'REPLAY_VERIFIED' if replay else 'HASHES_VERIFIED')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('manifest',type=Path)
    parser.add_argument('--replay',action='store_true')
    args=parser.parse_args()
    verify(args.manifest,args.replay)
