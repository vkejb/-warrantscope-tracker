"""Parallel costing of the same archived fills while settlement evidence is pending."""
import csv
import json
import sys
from pathlib import Path
from collections import defaultdict
from statistics import mean

from cost_model_v01.evidence import ROOT, digest
from cost_model_v01.model import STRESS
from yuanta_intraday_shadow_v01.direction_follow_backtest import _projected_net_pnl
from .artifacts import publish


def archived_rows():
    manifest = ROOT/'cost_model_v01/discovery/run_manifest.json'
    inputs = json.loads(manifest.read_text())['inputs']
    paths = [manifest]
    rows = []
    def verified(path):
        if digest(path) != inputs[str(path.relative_to(ROOT))]:
            raise ValueError(f'archived input mismatch: {path.name}')
        paths.append(path)
        return path

    for name in sorted(inputs):
        if not name.endswith('/paper_trades.jsonl'):
            continue
        for t in map(json.loads, verified(ROOT/name).read_text().splitlines()):
            if t['side']=='LONG' and t['strategy_variant']=='PRODUCTION_ANTI_CHASE':
                rows.append((name.split('/')[0],t['paper_trade_id'],t['session_date'],t['entry_time'],
                             t['entry_price'],t['exit_price'],t['quantity'],t['net_pnl']))
    folder=ROOT/'external_watchlist_wait_for_entry_v01/runtime/replay_20261109_20261118'
    with verified(folder/'signal_results.csv').open() as stream:
        signals={(r['date'],r['stock_id'],r['checkpoint'].split('T')[1][:8]):r for r in csv.DictReader(stream)}
    with verified(folder/'candidate_results.csv').open() as stream:
        for c in csv.DictReader(stream):
            if c['trade_status']!='SIMULATED' or c['chosen_direction']!='LONG':
                continue
            key=c['date'],c['stock_id'],c['chosen_checkpoint']
            r=signals[key]
            entry=float(r['entry_price'])
            rows.append(('external_wait_LONG','/'.join(key),r['date'],r['entry_time'],entry,
                         float(r['exit_price']),1000,float(c['net_return'])*entry*1000))
    return rows, paths


def main(out):
    records, paths=archived_rows()
    paths.extend(ROOT/p for p in ['cost_model_v01/model.py','yuanta_intraday_shadow_v01/direction_follow_backtest.py',
                                  'yuanta_intraday_shadow_v01/exploratory_backtest.py'])
    rows=[]
    groups=defaultdict(list)
    for pool,identity,day,at,entry,exit_price,shares,old in sorted(records):
        _,fee,tax,net=_projected_net_pnl('LONG',entry,exit_price,shares)
        row=dict(pool=pool,signal_id=identity,date=day,entry_time=at,entry=entry,exit=exit_price,
                 shares=shares,legacy_net=old,main_fee=fee,main_tax=tax,main_net=net,
                 stress_net=float(STRESS.long_net(entry,exit_price,shares)))
        rows.append(row)
        groups[pool].append(row)
    from trial_ledger_v01.archived_endpoints_v1.stats import metrics, paired_interval
    paths.append(ROOT/'trial_ledger_v01/archived_endpoints_v1/stats.py')
    results={}
    lines=['# EXP-103 相同成交費率重算','', '單位 NT$/筆。現行主軌使用正式代理的進位規則；壓力軌使用既有凍結版本。','',
           '|樣本|已平倉|原期望值|現行期望值|壓力期望值|','|---|---:|---:|---:|---:|']
    for pool, cohort in groups.items():
        cohort.sort(key=lambda r:(r['entry_time'],r['signal_id']))
        stats={k:metrics([r[k] for r in cohort]) for k in ('legacy_net','main_net','stress_net')}
        results[pool]=dict(tracks=stats,closed_pairs=len(cohort),upstream_signal_count=None,
                           main_minus_legacy_ci=paired_interval([(r['date'],r['main_net']-r['legacy_net']) for r in cohort]),
                           decision='DISCOVERY_ONLY_ACTUAL_FEES_PENDING')
        lines.append('|{}|{}|{:.2f}|{:.2f}|{:.2f}|'.format(pool,len(cohort),*(stats[k]['ev'] for k in stats)))
    lines.extend(['','外部等待進場以一張正規化，兩軌均保留原價內滑價。舊成本輸出保留供稽核，跨成本軌比較須使用同一列的重算值。',
                  '本資料只有歷史可配對成交；原始漏斗分母與真實帳務未知。'])
    publish(out,'cost_model_v01.settlement_pending_v1',paths,rows,results,'\n'.join(lines)+'\n')


if __name__=='__main__':
    main(sys.argv[1])
