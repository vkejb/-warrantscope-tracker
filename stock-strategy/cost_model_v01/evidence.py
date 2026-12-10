"""Deterministic immutable research artifacts. Paths are relative to stock-strategy."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(encode(value))
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(name, path)
        finally:
            os.unlink(name)


def publish(directory, module, paths, results):
    module_files={p for p in (ROOT/module).iterdir() if p.is_file() and p.suffix in {'.py','.md','.json'}}
    paths = sorted(set(map(Path, paths)) | module_files |
                   {Path(__file__), ROOT / 'cost_model_v01/model.py'})
    inputs = {str(p.relative_to(ROOT)): digest(p) for p in paths}
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    write(directory / 'results.json', results)
    write(directory / 'run_manifest.json', dict(module=module, inputs=inputs,
          outputs={'results.json': digest(directory / 'results.json')},
          command=f'python3 -m {module}.run NEW_DIRECTORY', evidence='DISCOVERY_ONLY'))
