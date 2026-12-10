"""Module-level evidence when the source reports aggregates or has no verified fills."""
import csv
from pathlib import Path

from cost_model_v01.evidence import ROOT, digest


def supplemental(inputs):
    rows=[]
    def add(module,scope,n,total,dates,basis):
        rows.append(dict(module=module,scope=scope,closed_n=n,net_twd=total,closed_ev_twd=total/n if n and total is not None else None,
                         observed_period=dates,source=basis))
    src='signal_lab/每日30檔_190元上限與固定停利_20261206.md'
    inputs[src]=digest(ROOT/src)
    count=0
    for line in (ROOT/src).read_text().splitlines():
        cells=[c.strip() for c in line.strip('|').split('|')]
        if len(cells)==5 and '／' in cells[1] and cells[1].split('／')[0].isdigit():
            n=int(cells[1].split('／')[1])
            add('signal_lab',cells[0]+'；188訊號含理論空方',n,float(cells[4].replace(',','')),
                '20260924–20261203 / 33 sessions',src)
            count+=1
    if count!=6:
        raise ValueError('signal_lab table changed')
    src='cost_model_v01/confirmed_v1/discovery/trades.csv'
    inputs[src]=digest(ROOT/src)
    with (ROOT/src).open() as stream:
        expanded=[r for r in csv.DictReader(stream) if r['pool']=='expanded_shadow_universe_v01']
    add('expanded_shadow_universe_v01','11月可配對 LONG；收集池 RETAIN-BASELINE，非51訊號母體',len(expanded),
        sum(float(r['main_net']) for r in expanded),' '.join(sorted({r['session'] for r in expanded})),src)
    src='external_watchlist_forward_shadow_v01/replay_runtime/20261123/20261123T164439+0800_a8c0e9b3/model_comparison.csv'
    inputs[src]=digest(ROOT/src)
    with (ROOT/src).open() as stream:
        for r in csv.DictReader(stream):
            n=int(r['valid_trade_count'])
            if n:raise ValueError('replay summary changed')
            add('external_watchlist_forward_shadow_v01',r['model']+' / replay',n,None,'20261123',src)
    add('yuanta_live_runtime_v01','Muse 報告的正式 LONG paper；未獨立匹配交易身分',5,-6204,'6 sessions / 日期 UNKNOWN','USER_SUPPLIED_MUSE_V1')
    add('intraday_orb_v01','分鐘資料不足；未重跑',None,None,'UNKNOWN','USER_SUPPLIED_MUSE_V1')
    return rows
