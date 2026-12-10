"""Inventory at a fixed Git revision, plus frozen local-only module names."""
import ast
import hashlib
import csv
import io
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from cost_model_v01.evidence import ROOT, publish

BASE = '027836b16087ada31ae7f1b820a591d358f81875'
HERE = Path(__file__).resolve().parent
FIELDS = {'variant','variant_id','strategy_variant','strategy','model','policy','rule','arm',
          'candidate_id','family','side','threshold','window','holding_days','stop_loss','take_profit',
          'alpha','top_k','fold','period','sample','cohort','universe','evaluation_start','evaluation_end',
          'stop_pct','target_pct','lookback','window_seconds','threshold_bps','risk_reward','confirmation_seconds',
          'config_id','parameter_set','exit_policy','entry_policy','horizon','filter','setup','scenario'}


def git(*args):
    return subprocess.check_output(['git','-C',str(ROOT),*args])


def arms(path, data):
    if path.suffix == '.py':
        tree=ast.parse(data)
        return sorted({str(key.value) for node in ast.walk(tree) if isinstance(node,ast.Assign)
                       and any(isinstance(t,ast.Name) and t.id=='RULES' for t in node.targets)
                       and isinstance(node.value,ast.Dict) for key in node.value.keys if isinstance(key,ast.Constant)})
    if path.suffix=='.jsonl':
        labels=set()
        for line in data.splitlines():
            item=json.loads(line)
            for row in item.get('rows',[]):
                if isinstance(row,dict):
                    labels.add(' / '.join(str(row.get(k,'BASE')) for k in ('mode','side','study')))
            if isinstance(item.get('arms'),dict):
                labels.update(item['arms'])
        return sorted(labels)
    if path.suffix=='.json':
        labels=set()
        def visit(value):
            if isinstance(value,list):
                for r in value:
                    visit(r)
            elif isinstance(value,dict):
                labels.update(str(v) for k,v in value.items() if k in FIELDS and isinstance(v,(str,int,float)))
                for k,v in value.items():
                    if k in ('variants','families','policies','scenarios','models') and isinstance(v,dict):
                        labels.update(v)
                    visit(v)
        visit(json.loads(data))
        return sorted(labels)
    if path.suffix == '.csv':
        reader = csv.DictReader(io.StringIO(data.lstrip('\ufeff')))
        keys = [k for k in reader.fieldnames or [] if k in FIELDS]
        if keys:
            return sorted({', '.join(f'{k}={r[k]}' for k in keys if r.get(k)) for r in reader} - {''})
    if path.suffix == '.md':
        labels = set()
        section = ''
        for line in data.splitlines():
            if line.startswith('#'):
                section = line.strip('# ')
            if line.startswith('|') and re.search(r'\|\s*[-+\d]',line) and not re.match(r'^\|\s*[-:]+\s*\|',line):
                labels.add(section+' / '+line.split('|')[1].strip())
        return sorted(labels)
    return []


def main(out):
    local = HERE/'local_modules.json'
    paths = git('ls-tree','-rz','--name-only',BASE,'--','.').decode().split('\0')
    modules = set(json.loads(local.read_text()))
    trials = []
    metadata = {}
    for raw in sorted(filter(None,paths)):
        p = Path(raw)
        family = p.parts[0] if len(p.parts)>1 else 'root_research'
        modules.add(family)
        if (p.suffix.lower() not in ('.csv','.md','.json') and not (family=='signal_lab' and (p.suffix=='.jsonl' or p.name=='lab.py'))) or any(x in raw.lower() for x in
                ('account','credential','secret','password','keychain','broker_execution','watchlist_input','node_modules')):
            continue
        if p.suffix=='.json' and not re.search('research|manifest|validation|report|summary|backtest|config',p.name,re.I):
            continue
        ref = f'{BASE}:stock-strategy/{raw}'
        data = git('show',ref).decode('utf-8-sig')
        if p.suffix=='.csv':
            reader=csv.DictReader(io.StringIO(data))
            keys=[k for k in ('execution_model','commission_rate_total','sell_tax_rate','cost_model_hash','execution_model_hash') if k in (reader.fieldnames or [])]
            if keys:
                values={k:set() for k in keys}
                for record in reader:
                    for k in keys:
                        if record.get(k):
                            values[k].add(record[k])
                metadata[raw]={k:sorted(v) for k,v in values.items() if v}
        elif p.name.endswith('manifest.json'):
            doc=json.loads(data)
            if isinstance(doc,dict):
                metadata[raw]={k:doc[k] for k in ('session_date','signal_date','stage_a_seal_hash','strategy_spec_hash','spec_hash','manifest_hash','cost_model_hash') if doc.get(k)}
        trials.extend((family, raw, label) for label in (arms(p,data) or ['UNRESOLVED_SCOPE']))
    extra_inputs = []
    for raw in json.loads((HERE/'local_sources.json').read_text()):
        p=ROOT/raw
        extra_inputs.append(p)
        trials.extend((p.relative_to(ROOT).parts[0],raw,label) for label in (arms(p,p.read_text()) or ['UNRESOLVED_SCOPE']))
    sources = {r[0] for r in trials}
    for family in sorted(modules - sources):
        trials.append((family,None,'UNRESOLVED_SCOPE'))
    counts = Counter(r[0] for r in trials)
    n = len(trials)
    def identity(family,source,label):
        meta=metadata.get(source,{})
        proxy=meta.get('execution_model_hash') or meta.get('execution_model') or 'UNKNOWN'
        cost=meta.get('cost_model_hash') or {k:meta[k] for k in ('commission_rate_total','sell_tax_rate') if k in meta} or 'UNKNOWN'
        return dict(trial_id=hashlib.sha256(json.dumps([family,source,label]).encode()).hexdigest(),
                    family=family,source=source,variant=label,period='DISCOVERY',
                    parameters=label if '=' in label else 'SOURCE_DEFINED_OR_UNKNOWN',execution_proxy=proxy,cost_version=cost)
    results = dict(revision=BASE, family_count=len(counts), variant_labels=len({(f,l) for f,_,l in trials}),
                   trial_records=n, family_counts=counts, alpha_global=.05/n, source_metadata={k:v for k,v in metadata.items() if v},
                   historical_best_significance='NOT_READY_INCOMPLETE_TRIAL_IDENTITIES_AND_P_VALUES',
                   rows=[identity(f,p,l) for f,p,l in trials])
    publish(out,'trial_ledger_v01',[local,HERE/'local_sources.json',*extra_inputs],results)


if __name__=='__main__':
    main(sys.argv[1])
