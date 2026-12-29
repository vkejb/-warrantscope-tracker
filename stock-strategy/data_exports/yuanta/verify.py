"""Offline integrity checks. Never contacts the SDK."""
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from .export import ROOT, HEADER, digest


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify(path):
    data = json.loads(path.read_text())
    for task, m in data.items():
        for rel, expected in m['sha256'].items():
            file = ROOT/rel
            require(file.resolve().is_relative_to(ROOT), 'path')
            require(digest(file)==expected, 'digest')
        for file in [path]+[ROOT/r for r in m['sha256']]:
            with file.open() as f:
                require(not any(re.search(r'(?<![a-zA-Z0-9])(?:S[A-Z0-9]{11}|F[A-Z0-9]{17}|[A-Z][12]\d{8})(?![A-Za-z0-9])',line)
                                for line in f),'identifier')
        if task != 'A':
            continue
        for s in m['symbols']:
            rel = f'kline_1m/{s}.csv'
            counts = dict.fromkeys(m['dates'],0)
            last = ''
            if rel in m['sha256']:
                with (ROOT/rel).open() as f:
                    reader = csv.reader(f)
                    require(next(reader)==HEADER,'header')
                    for symbol,d,t,o,h,l,c,v in reader:
                        require(symbol==s and d+t>last,'identity/order')
                        datetime.strptime(d+t,'%Y-%m-%d%H:%M')
                        require(float(l)<=min(float(o),float(c))<=max(float(o),float(c))<=float(h)
                                and int(v)>=0,'ohlcv')
                        counts[d]+=1
                        last=d+t
            require(sum(counts.values())==m['rows'][s],'rows')
            for d,n in counts.items():
                key = s+'/'+d
                require(m['counts'].get(key,0)==n and (key in m['missing'])==(n==0),'missing')
            nonzero = [n for n in counts.values() if n]
            print(s,sum(nonzero),len(nonzero),min(nonzero,default=None),max(nonzero,default=None))
        print('missing',len(m['missing']),'check',m.get('check_4916',{}).get('passed'))


if __name__=='__main__':
    verify(Path(sys.argv[1]))
