"""Reconcile the Muse inventory and stream historical outcomes; no signal or broker engine."""
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import NormalDist, mean, stdev

from cost_model_v01.confirmed_v1.profile import MAIN
from cost_model_v01.evidence import ROOT, digest, write
from .module_evidence import supplemental

HERE = Path(__file__).resolve().parent
EXPECTED = dict(A=(11,105), B=(13,174), C=(6,249), D=(3,119), E=(12,11), F=(13,97), G=(3,25))


def load_inventory():
    with (HERE/'inventory.tsv').open() as stream:
        rows = list(csv.DictReader(stream, delimiter='\t'))
    if len(set(r['module'] for r in rows)) != len(rows):
        raise ValueError('duplicate module')
    for family, expected in EXPECTED.items():
        members = [r for r in rows if r['family']==family]
        if (len(members),sum(int(r['floor']) for r in members))!=expected:
            raise ValueError(f'family subtotal mismatch: {family}')
    return {r['module']:r for r in rows}


def outcome(row, field):
    status = next((row[k] for k in ('status','trade_status','exit_status','decision','action','included')
                   if row.get(k)), '')
    if status in ('NO_ENTRY','NO_TRADE','SKIP_AS_OVEREXTENDED','SKIPPED_ANTI_CHASE','REJECTED_CONFIRMATION','False') or status.startswith('UNFILLED'):
        return 'NO_FILL',None
    if status not in ('','SCORED','SCORED_TRADE','FILLED','SIMULATED','KEEP','ENTERED','True') or row.get(field) in (None,'','NA'):
        return 'UNSCORABLE',None
    value=float(row[field])
    if not math.isfinite(value):
        raise ValueError('nonfinite archived result')
    return 'SCORED',value


def repriced(row, side):
    entry=row.get('entry_price')
    exit_price=row.get('new_exit_price') or row.get('exit_price') or row.get('fill_price')
    qty=row.get('quantity')
    if side not in ('LONG','SHORT') or not all((entry,exit_price,qty)) or row.get('reentry_taken'):
        return None
    if row.get('remaining_quantity') not in (None,'','0') or row.get('exit_status') not in (None,'','FILLED'):
        return None
    if side=='SHORT':
        entry,exit_price=exit_price,entry
    return float(MAIN.long_net(entry,exit_price,int(qty)))


def csv_out(path, rows):
    with path.open('x',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def main(out):
    inventory=load_inventory()
    out=Path(out)
    out.mkdir(parents=True,exist_ok=False)
    plan=json.loads((HERE/'sources.json').read_text())
    inputs={p:digest(ROOT/p) for p in ('trial_ledger_v01/muse_v1/inventory.tsv','trial_ledger_v01/muse_v1/sources.json','trial_ledger_v01/muse_v1/module_evidence.py',
           'trial_ledger_v01/muse_v1/run.py','trial_ledger_v01/muse_v1/README.md','cost_model_v01/confirmed_v1/freeze.json',
           'trial_ledger_v01/archived_endpoints_v1/ledger_supplement.json','trial_ledger_v01/archived_endpoints_v1/discovery/run_manifest.json')}
    old=json.loads((ROOT/'trial_ledger_v01/archived_endpoints_v1/ledger_supplement.json').read_text())
    ids={r['variant']:r['trial_id'] for r in old['rows']}
    summaries=[]
    paths_by_module=Counter()
    with (out/'trades.csv').open('x',newline='') as stream:
        writer=csv.writer(stream,lineterminator='\n')
        writer.writerow(['source','row','variant','side','date','state','archived_value','unit','main_net_twd','net_return','evidence'])
        for item in plan:
            path=item['path']
            mod=path.split('/')[0]
            if digest(ROOT/path)!=item['sha256']:
                raise ValueError(f'frozen source drift: {path}')
            inputs[path]=item['sha256']
            groups=defaultdict(list)
            with (ROOT/path).open(encoding='utf-8-sig') as source:
                for i,row in enumerate(csv.DictReader(source),2):
                    key=' / '.join(f'{k}={row[k]}' for k in item['keys'])
                    side=row.get('side') or row.get('chosen_direction') or item.get('side','UNKNOWN')
                    day=row.get('session_date') or row.get('date') or (row.get('entry_time') or '')[:10].replace('-','')
                    state,value=outcome(row,item['value'])
                    main=repriced(row,side) if state=='SCORED' and item['unit']=='TWD' and item.get('allow_reprice') else None
                    basis=(float(row['entry_price'])*int(row['quantity'])) if row.get('entry_price') and row.get('quantity') else None
                    ret=(value if item['unit']=='RETURN' else value/basis if basis else None) if value is not None else None
                    evidence='THEORETICAL' if side=='SHORT' else 'DISCOVERY'
                    writer.writerow([path,i,key,side,day,state,value,item['unit'],main,ret,evidence])
                    groups[key,side].append((day,state,value,main,ret))
            for (key,side),cohort in sorted(groups.items()):
                states=Counter(r[1] for r in cohort)
                values=[r[2] for r in cohort if r[2] is not None]
                mains=[r[3] for r in cohort if r[3] is not None]
                returns=[r[4] for r in cohort if r[4] is not None]
                complete=bool(values) and not states['UNSCORABLE']
                policy=inventory[mod]['decision']
                if mod=='stitched_session_backtest_v01' and not path.endswith('/path_failure_stop_validation_per_trade.csv'):
                    policy='UNDECIDED-DISCOVERY'
                vname=key.removeprefix('variant=')
                linked=ids.get(vname) if path.endswith('/path_failure_stop_validation_per_trade.csv') else None
                if linked is None and path.endswith('/path_failure_stop_validation_per_trade.csv'):
                    raise ValueError('unlinked frozen trial')
                sd=stdev(returns) if len(returns)>1 else 0
                moments_ok=complete and len(returns)==len(values) and sd>0
                scale=sd*math.sqrt((len(returns)-1)/len(returns)) if moments_ok else None
                standardized=[(v-mean(returns))/scale for v in returns] if moments_ok else []
                summaries.append(dict(module=mod,family=inventory[mod]['family'],source=path,variant=key,side=side,
                    existing_trial_id=linked,decision=policy,evidence='THEORETICAL' if side=='SHORT' else 'DISCOVERY',
                    source_rows=len(cohort),scored=len(values),no_fill=states['NO_FILL'],unscorable=states['UNSCORABLE'],
                    observed_dates=' '.join(sorted({r[0] for r in cohort if r[0]})),
                    archived_unit=item['unit'],archived_closed_ev=mean(values) if values else None,
                    main_scored=len(mains),main_ev_twd=mean(mains) if complete and len(mains)==len(values) else None,
                    return_n=len(returns),archived_trade_sharpe=mean(returns)/stdev(returns) if complete and
                    len(returns)==len(values) and len(returns)>1 and stdev(returns)>0 else None,
                    archived_return_skew=mean(v**3 for v in standardized) if standardized else None,
                    archived_return_kurtosis=mean(v**4 for v in standardized) if standardized else None,
                    original_result_version=item['version'],
                    original_cost_version='FORMAL_INTERIM_CEIL' if linked else 'UNKNOWN',
                    original_fill_version='ARCHIVED_PATH_FAILURE_REPLAY' if linked else 'UNKNOWN'))
                paths_by_module[mod]+=1
    csv_out(out/'endpoints.csv',summaries)
    missing=[r['module'] for r in inventory.values() if r['family'] in 'BC' and not paths_by_module[r['module']]]
    csv_out(out/'module_evidence.csv',supplemental(inputs))
    alpha=.05/780
    summary=dict(modules=len(inventory),family_subtotals=EXPECTED,reported_floor=780,bonferroni_alpha=alpha,
                 two_sided_normal_z=NormalDist().inv_cdf(1-alpha/2),endpoint_groups=len(summaries),
                 linked_74=len({r['existing_trial_id'] for r in summaries if r['existing_trial_id']}),
                 bc_modules_with_rows=len(paths_by_module),bc_modules_without_rows=missing,
                 all_family_dsr=None,all_family_pbo=None,all_family_rw=None,all_family_bh=None,
                 P0='NOT_READY')
    write(out/'summary.json',summary)
    report=f"""# EXP-101 Muse 盤點核對與 B/C 回填

逐列加總 61 模組、7 家族、780 個變體代理下限。以此分母計算，雙尾常態參考 z 為 {summary['two_sided_normal_z']:.4f}；有限樣本 t 臨界值依自由度而異。
B/C 共 19 個模組，{len(paths_by_module)} 個有本輪可辨識逐列來源，{len(summaries)} 個來源／變體／方向分組。分組不可加回 780。74 個既有出口 ID 對應 C 家族及 ELIMINATE。
上述來源以外的模組另見 module_evidence.csv（來源報表、Muse 摘要或缺資料）：{', '.join(missing)}。已看日期只列本次來源實際出現的日期；尚未核實的完整研究期間維持 UNKNOWN。
跨 780 試驗的 DSR/PBO、RW/BH 仍為 NA。已看日期不構成 confirmation。
"""
    (out/'report.md').write_text(report)
    write(out/'run_manifest.json',dict(inputs=inputs,outputs={f:digest(out/f) for f in ('endpoints.csv','trades.csv','module_evidence.csv','summary.json','report.md')},
          command='python3 -m trial_ledger_v01.muse_v1.run NEW_DIRECTORY',evidence='DISCOVERY_ONLY'))


if __name__=='__main__':
    main(sys.argv[1])
