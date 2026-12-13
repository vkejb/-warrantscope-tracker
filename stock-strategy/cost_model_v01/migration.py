"""Find rate literals in tracked executable source. The historical inventory remains frozen for before/after checks."""
import re
import subprocess
import sys

from .evidence import ROOT

RATE=re.compile(r'(?<![\d.])0?\.(?:001425|000855|000399(?:0+5)?|0015|003|00285|00321|00535)\b')
CONTEXT=re.compile(r'commission|fee|tax|cost|手續費|證交稅',re.I)


def inventory():
    files=subprocess.check_output(['git','-C',str(ROOT.parent),'ls-files','-z','--','*.py','*.js','*.mjs']).decode().split('\0')
    found={}
    for name in sorted(filter(None,files)):
        if name == 'stock-strategy/cost_model_v01/model.py':
            continue
        if any(word in name.lower() for word in ('keychain','credential','password','secret')):
            continue
        path=ROOT.parent/name
        matches=[str(i) for i,line in enumerate(path.read_text().splitlines(),1) if RATE.search(line) and CONTEXT.search(line)]
        if matches:
            found[name]=matches
    return found


if __name__=='__main__':
    current=inventory()
    for name, lines in current.items():
        print(f"{name}: {', '.join(lines)}")
    print(f'{len(current)} legacy source files')
    if '--strict' in sys.argv and current:
        raise SystemExit(1)
