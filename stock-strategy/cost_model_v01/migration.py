"""Find rate literals in tracked executable source. Baseline records legacy exceptions explicitly."""
import json
import re
import subprocess
import sys
from pathlib import Path

from .evidence import ROOT

RATE=re.compile(r'(?<![\d.])0?\.(?:001425|000855|0015|003|00285|00321|00535)\b')
CONTEXT=re.compile(r'commission|fee|tax|cost|手續費|證交稅',re.I)


def inventory():
    files=subprocess.check_output(['git','-C',str(ROOT.parent),'ls-files','-z','--','*.py','*.js','*.mjs']).decode().split('\0')
    found={}
    for name in sorted(filter(None,files)):
        if 'cost_model_v01/' in name or any(word in name.lower() for word in ('keychain','credential','password','secret')):
            continue
        path=ROOT.parent/name
        matches=[str(i) for i,line in enumerate(path.read_text().splitlines(),1) if RATE.search(line) and CONTEXT.search(line)]
        if matches:
            found[name]=matches
    return found


if __name__=='__main__':
    current=inventory()
    recorded=json.loads(Path(__file__).with_name('migration_inventory.json').read_text())
    if current!=recorded:
        raise SystemExit('migration inventory drift')
    if '--strict' in sys.argv and current:
        raise SystemExit(f'NOT_READY: {len(current)} files contain legacy rates')
    print(f'{len(current)} legacy source files')
