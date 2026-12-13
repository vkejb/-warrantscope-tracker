"""Reprice identical fills without selecting signals or changing historical seals."""
import json
import sys
from collections import defaultdict
from math import isclose
from pathlib import Path
from statistics import mean

from cost_model_v01.confirmed_v1.profile import MAIN
from cost_model_v01.evidence import ROOT
from cost_model_v01.model import STRESS
from cost_model_v01.settlement_pending_v1.artifacts import publish
from cost_model_v01.settlement_pending_v1.run import archived_rows
from external_watchlist_decision_v02.backtest import CostModel
from external_watchlist_wait_for_entry_v01.analysis import _net
from yuanta_intraday_shadow_v01.direction_follow_backtest import _projected_net_pnl
from yuanta_live_runtime_v01.strategy import LiveDirectionEngine
from .probe import sample

HERE = Path(__file__).resolve().parent


def main(out):
    records, paths = archived_rows()
    before = HERE/'before.json'
    inventory = HERE.parent/'migration_inventory.json'
    paths.extend([before, inventory])
    paths.extend(ROOT.parent/name for name in json.loads(inventory.read_text()))
    paths.extend(ROOT/name for name in (
        'cost_model_v01/confirmed_v1/profile.json', 'cost_model_v01/confirmed_v1/freeze.json',
        'cost_model_v01/confirmed_v1/profile.py', 'cost_model_v01/model.py', 'cost_model_v01/orders.py',
        'cost_model_v01/settlement_pending_v1/run.py', 'claude_handoff/2026-12-11_status.md',
        'external_watchlist_wait_for_entry_v01/analysis.py', 'dynamic_market_scanner_shadow_v01/scanner.py',
        'v21/backtest.py', 'yuanta_live_runtime_v01/strategy.py'))
    rows = []
    pools = defaultdict(list)
    for pool, key, day, at, entry, exit_price, qty, old in records:
        if pool == 'external_wait_LONG':
            costs = CostModel(slippage_bps_each_side=0, shares=qty)
            net = _net('LONG',entry,exit_price,exit_price,costs)[0] * entry * qty
        else:
            net = _projected_net_pnl('LONG',entry,exit_price,qty)[3]
        if not isclose(net,float(MAIN.long_net(entry,exit_price,qty)),abs_tol=1e-6):
            raise ValueError(f'cost mismatch: {key}')
        row = dict(pool=pool,signal=key,day=day,entry_time=at,entry=entry,exit=exit_price,shares=qty,
                   archived=old,main=round(net,6),stress=float(STRESS.long_net(entry,exit_price,qty)))
        rows.append(row)
        pools[pool].append(row)
    baseline = json.loads(before.read_text())
    current = sample()
    lines = ['# 成本遷移 · DISCOVERY · 同成交每筆 NT$', '',
             '|組別|筆數|舊|主軌|差額|壓力|','|---|---:|---:|---:|---:|---:|']
    results = {}
    for name, group in pools.items():
        old, new, stress = [mean(r[k] for r in group) for k in ('archived','main','stress')]
        results[name] = dict(n=len(group),old=old,main=new,delta=new-old,stress=stress)
        lines.append(f'|{name}|{len(group)}|{old:.2f}|{new:.2f}|{new-old:+.2f}|{stress:.2f}|')
    lines.extend(['','## 固定測試案例（bps 或 NT$）','','|案例|舊|新|','|---|---:|---:|'])
    for key, value in current.items():
        lines.append(f'|{key}|{baseline[key]}|{value}|')
    formal = LiveDirectionEngine._projected_net('LONG',100,101,1000)
    if formal != baseline['direction_net']:
        raise ValueError('formal paper regression')
    lines += ['',f'正式 LONG 固定案例 {baseline["direction_net"]} → {formal}。最低費 20 元假設。']
    publish(out,'cost_model_v01.migration_v2',paths,rows,
            dict(pools=results,fixture_before=baseline,fixture_after=current),'\n'.join(lines)+'\n')


if __name__ == '__main__':
    main(sys.argv[1])
