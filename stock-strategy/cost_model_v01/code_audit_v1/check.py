"""Reject additional hard-coded commission/tax rates in tracked research source since P0 v1."""
import ast
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from cost_model_v01.evidence import ROOT

BASELINE='e6edbe000e411b91b84c8770e1f16e8916b673dc'
CANONICAL='stock-strategy/cost_model_v01/model.py'
FIELD=re.compile(r'commission|fee|tax|手續費|證交稅',re.I)
NUMBER=re.compile(r'(?<![\w.])(?:\d+\.\d+|\.\d+|\d+[eE][-+]?\d+)(?![\w.])')


def literals(source, suffix):
    found=Counter()
    if suffix=='.py':
        for node in ast.walk(ast.parse(source)):
            if isinstance(node,(ast.Assign,ast.AnnAssign,ast.keyword)):
                key=ast.unparse(node.targets[0] if isinstance(node,ast.Assign) else node.target) if not isinstance(node,ast.keyword) else node.arg
                pairs=[(key,node.value)]
            elif isinstance(node,ast.Dict):
                pairs=[(k.value,v) for k,v in zip(node.keys,node.values) if isinstance(k,ast.Constant) and isinstance(k.value,str)]
            else:
                continue
            for key,value in pairs:
                if not value or not key or not FIELD.search(key):
                    continue
                for child in ast.walk(value):
                    if isinstance(child,ast.Constant) and isinstance(child.value,(str,float)):
                        raw=str(child.value)
                        if NUMBER.fullmatch(raw) and 0<float(raw)<.1:
                            found[(key,float(raw))]+=1
    else:
        for line in source.splitlines():
            if FIELD.search(line):
                for raw in NUMBER.findall(line):
                    if 0<float(raw)<.1:
                        found[('rate',float(raw))]+=1
    return found


def main():
    repo=ROOT.parent
    def git(*args):
        return subprocess.check_output(['git','-C',str(repo),*args])
    changed=git('diff','--name-only','-z','--diff-filter=ACMR',BASELINE,'--','*.py','*.js','*.mjs').decode().split('\0')
    old_paths=set(git('ls-tree','-r','--name-only','-z',BASELINE).decode().split('\0'))
    violations=[]
    for name in filter(None,changed):
        if name==CANONICAL or any(x in name.lower() for x in ('keychain','credential','password','secret')):
            continue
        p=repo/name
        old=git('show',BASELINE+':'+name).decode() if name in old_paths else ''
        new=literals(p.read_text(),p.suffix)-literals(old,p.suffix)
        if new:
            violations.append((name,sorted(new)))
    if violations:
        raise SystemExit(str(violations))
    print('No additional tracked research fee/tax literals detected')


if __name__=='__main__':
    main()
