"""Opt-in macOS transparent compression of disposable analysis caches only."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CACHES = ("intraday_edge_discovery_v1/cache", "intraday_edge_discovery_v2/cache")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def compress(p, log):
    old = p.lstat()
    if (not stat.S_ISREG(old.st_mode) or old.st_nlink != 1 or old.st_flags or
            old.st_size < 65536 or p.resolve() != p):
        return 0
    with tempfile.TemporaryDirectory(dir=p.parent) as tmp:
        copy = Path(tmp)/"compressed"
        subprocess.run(["/usr/bin/ditto","--hfsCompression",p,copy],check=True)
        new = copy.stat()
        saved = (old.st_blocks-new.st_blocks)*512
        if saved <= 0:
            return 0
        expected = digest(p)
        if (digest(copy) != expected or new.st_size != old.st_size or old.st_mode != new.st_mode
                or (old.st_uid, old.st_gid) != (new.st_uid, new.st_gid)):
            raise RuntimeError("copy validation failed")
        log.write(json.dumps(dict(file=str(p.relative_to(ROOT)),sha256=expected,bytes=old.st_size,
                                  saved_bytes=saved))+"\n")
        log.flush()
        os.fsync(log.fileno())
        current = p.lstat()
        if current.st_ino != old.st_ino or current.st_ctime_ns != old.st_ctime_ns:
            raise RuntimeError("cache changed during compression")
        os.replace(copy,p)
        return saved


if __name__ == "__main__":
    os.umask(0o077)
    state = Path.home()/"Library/Application Support/WarrantScope"
    state.mkdir(parents=True, exist_ok=True)
    before = shutil.disk_usage(ROOT).free
    with tempfile.NamedTemporaryFile(mode="w",prefix="cache-sha256-",suffix=".jsonl",
                                     dir=state,delete=False) as log:
        print(log.name,flush=True)
        saved = 0
        for folder in CACHES:
            for path in sorted((ROOT/folder).glob("*/*.bin")):
                saved += compress(path,log)
    records = [json.loads(line) for line in Path(log.name).read_text().splitlines()]
    if any(digest(ROOT/r["file"]) != r["sha256"] for r in records):
        raise RuntimeError("post-compression mismatch")
    print(dict(files=len(records),saved=saved,before=before,after=shutil.disk_usage(ROOT).free))
