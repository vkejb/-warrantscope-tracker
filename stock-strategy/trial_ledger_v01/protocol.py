"""Append-only prospective registration, progress and terminal decision."""
import argparse
import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import NormalDist
from cost_model_v01.evidence import digest, encode, write

TZ = timezone(timedelta(hours=8))
POWER_N = math.ceil(((NormalDist().inv_cdf(.975)+NormalDist().inv_cdf(.8))/.3)**2)


def now():
    return datetime.now(TZ)


def register(root, spec_path, hypothesis, trial_number):
    spec = json.loads(Path(spec_path).read_text())
    if not re.fullmatch('[a-zA-Z0-9_-]{1,80}',hypothesis) or not isinstance(trial_number,int) or trial_number<1:
        raise ValueError('invalid registration identity')
    for k in ('hypothesis','signal_hash','cost_hash','execution_hash','calendar','primary_endpoint','baseline','risk_definition'):
        if not spec.get(k):
            raise ValueError(k)
    for k in ('signal_hash','cost_hash','execution_hash'):
        if not re.fullmatch('[0-9a-f]{64}',spec[k]):
            raise ValueError(k)
    dates = spec['calendar']
    if dates != sorted(set(dates)) or len(dates)<40 or date.fromisoformat(dates[0])<=now().date():
        raise ValueError('provide ordered future session calendar')
    for day in dates:
        date.fromisoformat(day)
    if spec['primary_endpoint']!='mean_paired_net_R':
        raise ValueError('unsupported primary endpoint')
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    import fcntl
    with (root/'.register.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        previous = [json.loads(p.read_text()) for p in root.glob('*/registration.json')]
        if trial_number != len(previous)+1 or any(r['spec']==spec or
                (r['spec']['hypothesis']==spec['hypothesis'] and all(r['spec'][k]==spec[k]
                 for k in ('signal_hash','cost_hash','execution_hash'))) for r in previous):
            raise ValueError('duplicate hypothesis or invalid trial sequence')
        alpha = .05/(trial_number*(trial_number+1))
        target = max(60,POWER_N,math.ceil(((NormalDist().inv_cdf(1-alpha/2)+NormalDist().inv_cdf(.8))/.3)**2))
        write(root/hypothesis/'registration.json',dict(spec=spec,spec_hash=digest(spec_path),
              trial_number=trial_number,registered_at=now().isoformat(),alpha=alpha,sessions=40,trades=target,interim_looks=0))


def status(folder):
    folder = Path(folder)
    r = json.loads((folder/'registration.json').read_text())
    rows = [json.loads(p.read_text()) for p in sorted(folder.glob('days/*.json'))]
    if [v['day'] for v in rows]!=r['spec']['calendar'][:len(rows)]:
        raise ValueError('calendar gap')
    full = [v for v in rows if v['coverage']=='FULL_SESSION']
    pairs = [x for v in full for x in v['paired_R']]
    result = dict(status='ACCUMULATING',sessions=len(full),trades=len(pairs),
                  completeness=len(full)/len(rows) if rows else None)
    if len(full)>=40 and len(pairs)>=r['trades']:
        # Independent sessions, trades clustered within day. Ratio-of-sums sandwich SE.
        mean = sum(pairs)/len(pairs)
        sums = [sum(v['paired_R'])-mean*len(v['paired_R']) for v in full]
        se = math.sqrt(sum(x*x for x in sums)*len(full)/(len(full)-1))/len(pairs)
        passed = se>0 and mean>NormalDist().inv_cdf(1-r['alpha']/2)*se
        result.update(status='PASS' if passed else 'ELIMINATED',mean_R=mean,session_cluster_se=se)
    elif len(rows)==len(r['spec']['calendar']):
        result['status']='INSUFFICIENT_CLOSED'
    return result


def record(folder, artifact, seal):
    folder = Path(folder)
    reg = json.loads((folder/'registration.json').read_text())
    row = json.loads(Path(artifact).read_text())
    day = date.fromisoformat(row['day'])
    if not datetime.fromisoformat(reg['registered_at']).date()<day<=now().date():
        raise ValueError('outside prospective period')
    n = len(list(folder.glob('days/*.json')))
    if status(folder)['status']!='ACCUMULATING' or reg['spec']['calendar'][n]!=row['day']:
        raise ValueError('terminal or out of sequence')
    if row['spec_hash']!=reg['spec_hash'] or not re.fullmatch('[a-f0-9]{64}',row['seal_hash']) or row['seal_hash']!=digest(seal):
        raise ValueError('spec or seal mismatch')
    metadata=json.loads(Path(seal).read_text())
    if (metadata.get('day')!=row['day'] or metadata.get('coverage')!=row['coverage'] or
            metadata.get('spec_hash')!=row['spec_hash'] or
            metadata.get('outcomes_sha256')!=hashlib.sha256(encode(row['paired_R'])).hexdigest() or
            any(metadata.get(k)!=reg['spec'][k] for k in ('cost_hash','execution_hash','signal_hash')) or
            any(metadata.get(k)!=0 for k in ('actual_orders','actual_fills','broker_order_calls'))):
        raise ValueError('sealed evidence mismatch')
    if row['coverage'] not in ('FULL_SESSION','PARTIAL_SESSION','MISSING_DATA'):
        raise ValueError('invalid coverage')
    if row['coverage']!='FULL_SESSION' and row['paired_R']:
        raise ValueError('partial session pairs')
    if not isinstance(row['paired_R'],list) or not all(type(x) in (float,int) and math.isfinite(x) for x in row['paired_R']):
        raise ValueError('invalid paired values')
    write(folder/'days'/(row['day']+'.json'),{k:row[k] for k in ('day','spec_hash','seal_hash','coverage','paired_R')})
    return status(folder)


if __name__=='__main__':
    import sys
    cmd,*args=sys.argv[1:]
    if cmd=='register':
        register(*args[:-1],int(args[-1]))
    elif cmd=='record':
        print(record(*args))
    elif cmd=='status':
        print(status(*args))
    elif cmd=='seal':
        path,output=args
        write(output,dict(sha256=digest(path),time=now().isoformat()))
    elif cmd=='query':
        ledger,term=args
        r=json.loads(Path(ledger).read_text())
        for row in r['rows']:
            if term.lower() in str(row).lower():
                print(json.dumps(dict(**row,family_trials=r['family_counts'][row['family']],global_alpha=r['alpha_global']),ensure_ascii=False))
    else:
        raise SystemExit('register | record | status | seal | query')
