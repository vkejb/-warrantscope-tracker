"""Recover the archived 74-arm panel without executing any strategy or changing thresholds."""
import csv
import itertools
import json
import math
import sys
from collections import defaultdict
from statistics import NormalDist, mean, stdev, variance

from cost_model_v01.evidence import ROOT, digest
from cost_model_v01.settlement_pending_v1.artifacts import publish
from yuanta_intraday_shadow_v01.direction_follow_backtest import _projected_net_pnl
from .stats import adjusted, metrics, paired_interval

FOLDER=ROOT/'stitched_session_backtest_v01/results'
SOURCE=FOLDER/'path_failure_stop_validation_per_trade.csv'
BASE='CURRENT_BASELINE'


def sharpe(values):
    sd=stdev(values) if len(values)>1 else 0
    return mean(values)/sd if sd else None


def selection(panel,dates):
    # Diagnostic CSCV: four chronological blocks; whole sessions stay intact.
    blocks=[dates[i*len(dates)//4:(i+1)*len(dates)//4] for i in range(4)]
    scores={name:sharpe([v for _,v in values]) for name,values in panel.items()}
    if any(x is None for x in scores.values()):
        return dict(dsr=None,pbo=None,reason='UNDEFINED_SHARPE')
    normal=NormalDist()
    m=len(panel)
    gamma=.5772156649015329
    hurdle=math.sqrt(variance(scores.values()))*((1-gamma)*normal.inv_cdf(1-1/m)+gamma*normal.inv_cdf(1-1/(m*math.e)))
    dsr={}
    for name,values in panel.items():
        x=[r for _,r in values]
        mu=mean(x)
        sd=math.sqrt(mean((r-mu)**2 for r in x))
        skew=mean(((r-mu)/sd)**3 for r in x)
        kurt=mean(((r-mu)/sd)**4 for r in x)
        sr=scores[name]
        var=1-skew*sr+(kurt-1)*sr*sr/4
        dsr[name]=normal.cdf((sr-hurdle)*math.sqrt(len(x)-1)/math.sqrt(var)) if var>0 else None
    ranks=[]
    for half in itertools.combinations(range(4),2):
        train={day for i in half for day in blocks[i]}
        ins={k:sharpe([r for day,r in rows if day in train]) for k,rows in panel.items()}
        outs={k:sharpe([r for day,r in rows if day not in train]) for k,rows in panel.items()}
        if None in ins.values() or None in outs.values():
            return dict(dsr=dsr,pbo=None,reason='UNDEFINED_SPLIT_SHARPE')
        winners=[k for k,v in ins.items() if v==max(ins.values())]
        def percentile(k):
            return (sum(v<outs[k] for v in outs.values())+(1+sum(v==outs[k] for v in outs.values()))/2)/(m+1)
        ranks.append(mean(float(percentile(k)<=.5) for k in winners))
    return dict(dsr=dsr,pbo=mean(ranks),pbo_splits=len(ranks),blocks=blocks,
                independent_trials_assumption=m,evidence='DESCRIPTIVE_DEPENDENT_TRADES_FIVE_DATES')


def main(out):
    paths=[SOURCE,FOLDER/'report_path_failure_stop_validation.md',
           ROOT/'stitched_session_backtest_v01/path_failure_stop_validation.py',
           ROOT/'yuanta_intraday_shadow_v01/direction_follow_backtest.py',
           ROOT/'yuanta_intraday_shadow_v01/exploratory_backtest.py']
    panels=defaultdict(dict)
    with SOURCE.open() as stream:
        for r in csv.DictReader(stream):
            k=r['variant']
            signal=r['validation_trade_id']
            if signal in panels[k]:
                raise ValueError('duplicate variant/signal pair')
            entry,shares=float(r['entry_price']),int(r['quantity'])
            pnl=float(r['net_pnl_twd'])
            if _projected_net_pnl('LONG',entry,float(r['exit_price']),shares)[-1]!=pnl:
                raise ValueError('archive and interim cost model disagree')
            panels[k][signal]=dict(variant=k,signal_id=signal,session=r['session_date'],
                source_type=r['source_signal_type'],entry_time=r['entry_time'],exit_time=r['exit_time'],
                entry_price=entry,exit_price=r['exit_price'],shares=shares,net_twd=pnl,
                net_return=pnl/(entry*shares),loss_threshold_r=r['loss_threshold_r'],
                maximum_mfe_r=r['maximum_mfe_r'],confirmation_mode=r['confirmation_mode'])
    base=panels[BASE]
    if len(panels)!=74 or len(base)!=28 or any(set(v)!=set(base) for v in panels.values()):
        raise ValueError('unmatched frozen panel')
    days=sorted({r['session'] for r in base.values()})
    if len(days)!=5:
        raise ValueError('unexpected archive dates')
    summaries={}
    sums={}
    returns={}
    rows=[]
    for k,panel in sorted(panels.items()):
        ordered=sorted(panel.values(),key=lambda r:(r['exit_time'],r['signal_id']))
        returns[k]=[(r['session'],r['net_return']) for r in ordered]
        paired=[]
        for r in ordered:
            benchmark=base[r['signal_id']]
            if any(r[f]!=benchmark[f] for f in ('session','entry_time','entry_price','shares')):
                raise ValueError('pair entry identity drift')
            r['delta_vs_base']=r['net_twd']-benchmark['net_twd']
            paired.append((r['session'],r['delta_vs_base']))
        rows.extend(ordered)
        if k!=BASE:
            sums[k]=[sum(v for day,v in paired if day==d) for d in days]
        summaries[k]=dict(**metrics([r['net_twd'] for r in ordered]),seen_dates=days,
                          unannualized_trade_sharpe=sharpe([v for _,v in returns[k]]),
                          delta_ci95=paired_interval(paired),delta_mean=mean(v for _,v in paired),
                          decision='ARCHIVED_REJECTED_DO_NOT_RETEST',muse_family=None)
    corrections=adjusted(sums)
    for k,v in corrections.items():
        summaries[k].update(v)
    selection_risk=selection(returns,days)
    results=dict(variants=summaries,selection=selection_risk,seen_dates=days,
                 cost='FORMAL_INTERIM_CEIL',execution_proxy='ARCHIVED_PATH_FAILURE_REPLAY',
                 source_sha256=digest(SOURCE),reported_muse_floor=780,muse_rows_verified=False,
                 upstream_signal_count=None,paired_signals=len(base),global_adjusted_p=None)
    lines=['# EXP-101 歷史淘汰試驗回填','',
           f'74 個版本 × 28 筆既有訊號，涵蓋 {len(days)} 日。10 筆基準訊號、18 筆 near-miss。原始訊號總分母未知。',
           f'淨期望值為負的版本共 {sum(v["ev"]<0 for v in summaries.values())} 個。所有版本維持既有淘汰決定。五日精確符號翻轉僅有 32 種排列。',
           '完整交易級報酬在 trades.csv；統計量、校正與 DSR/PBO 診斷在 summary.json。',
           '', '|變體|筆數|淨期望值 TWD/筆|相對基準差|RW p|BH q|','|---|---:|---:|---:|---:|---:|']
    for k,v in summaries.items():
        lines.append(f'|{k}|{v["n"]}|{v["ev"]:.2f}|{v["delta_mean"]:.2f}|{v.get("romano_wolf_panel_p","NA")}|{v.get("bh_panel_q","NA")}|')
    publish(out,'trial_ledger_v01.archived_endpoints_v1',paths,rows,results,'\n'.join(lines)+'\n')


if __name__=='__main__':
    main(sys.argv[1])
