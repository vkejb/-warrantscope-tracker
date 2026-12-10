"""Paired replay of all November formal archived LONG paper fills, both unit hypotheses."""
import json
import sys
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import chain
from statistics import mean
from cost_model_v01.evidence import ROOT, digest, publish
from cost_model_v01.model import STRESS
from cost_model_v01.run import RUNS, TZ, archived, quantiles, records
from yuanta_intraday_shadow_v01.direction_follow_backtest import SPEC, _archived_exchange_time
from yuanta_live_runtime_v01.strategy import LiveDirectionEngine, ManagedPosition
from .simulator import SCENARIOS, Tape, execute, levels, residual_valuation


def timestamp(t):
    return datetime.fromisoformat(t.replace('Z','+00:00')).astimezone(TZ)


def event(engine, symbol, at, q):
    if q['event_type']=='FIVE_LEVEL':
        engine.record_book_combined(symbol,at=at,**{k:q[k] for k in ('buy_prices','buy_volumes','sell_prices','sell_volumes')})
    else:
        engine.record_tick(symbol,at=_archived_exchange_time(q['quote_time'],at),received_at=at,
                           price=q['deal_price'],volume=q['deal_volume'],bid=q['buy_price'],
                           ask=q['sell_price'],flag=q['in_out_flag'],serial=q['serial_no'])


def session(trade, folder, paths, limit_record=None):
    symbol=trade['stock_id']
    files=['ticks.jsonl.gz','books.jsonl.gz','market_context_ticks.jsonl.gz','market_context_books.jsonl.gz','watchlist.json']
    m=archived(folder,files,paths)
    if symbol not in {r['stock_id'] for r in json.loads((folder/'watchlist.json').read_text())['stocks']}:
        raise ValueError('not in sealed Top30')
    lower_limit=None
    if limit_record is not None:
        if (limit_record['symbol']!=symbol or limit_record['date']!=trade['session_date'] or
                timestamp(limit_record['available_at'])>timestamp(trade['signal_time'])):
            raise ValueError('daily limit not available at decision')
        lower_limit=float(limit_record['lower_limit'])
        if not 0<lower_limit<=trade['entry_price']:
            raise ValueError('invalid daily lower limit')
    all_events=sorted(((timestamp(q['received_at']),q) for f in files[:-1] for q in records(folder/f)
                      if q['stock_id'] in (symbol,'0050')),key=lambda e:e[0])
    tape=Tape([item for item in all_events if item[1]['stock_id']==symbol])
    at=timestamp(trade['signal_time'])
    quantity=trade['quantity']
    if timestamp(m['started_at'])>at or timestamp(m['ended_at'])<at.replace(hour=13,minute=23):
        raise ValueError('insufficient session coverage')
    cutoff=at.replace(hour=13,minute=23,second=0,microsecond=0)
    interval=timedelta(seconds=SPEC['decision_interval_seconds'])
    checkpoints=[]
    clock=at+interval
    while clock<cutoff:
        checkpoints.append((clock,None))
        clock+=interval
    timeline=sorted(chain(all_events,checkpoints),key=lambda e:e[0])
    @lru_cache(None)
    def trigger(fill_at,price,shares):
        engine=LiveDirectionEngine({symbol:symbol,'0050':'0050'},candidate_symbols={symbol},benchmark_symbol='0050')
        pos=ManagedPosition(symbol,symbol,'LONG',shares,price,'RESEARCH',fill_at)
        for t,q in timeline:
            if t>=cutoff:
                break
            if q:
                event(engine,q['stock_id'],t,q)
            if t<fill_at:
                continue
            reversal=q is None and engine.opposite_signal(pos,t)
            decision=engine.evaluate_exit(pos,t,reversal=reversal)
            if decision:
                return t,decision.price,decision.reason
        return cutoff,None,'FORCED_IOC'

    _, old_exit, _ = trigger(at,trade['entry_price'],quantity)
    baseline=float(STRESS.long_net(trade['entry_price'],old_exit,quantity)) if old_exit else None
    decision_book=tape.book(at)
    mid=None
    if decision_book:
        bids,asks=(levels(decision_book,k,1) for k in ('buy','sell'))
        if bids and asks and bids[0][0]<=asks[0][0]:
            mid=(bids[0][0]+asks[0][0])/2
    result=[]
    for scenario in SCENARIOS:
        for scale in (1,1000):
            fill=execute(tape,'BUY',at,trade['entry_price'],quantity,scenario,scale)
            row=dict(signal=trade['paper_trade_id'],session=trade['session_date'],scenario=scenario,
                     hypothetical_shares_per_unit=scale,entry_status=fill.status,requested=quantity,
                     filled=fill.shares,entry_vwap=fill.price,old_proxy_net=baseline,archived_old_net=trade['net_pnl'],
                     counterfactual_return=baseline/(quantity*trade['entry_price']) if baseline is not None else None,cash=0,
                     slippage_bps=(fill.price/mid-1)*10000 if fill.shares and mid else None,
                     net=None,exit_status=None,exit_reason=None,net_lower_bound=None,
                     residual_entry_shares=quantity-fill.shares, decision_mid=mid,
                     price_slippage_twd=(float(fill.value)-mid*fill.shares) if mid is not None else None)
            if fill.status=='TIMEOUT':
                row['net']=0
            if fill.status in ('FULL','PARTIAL_TIMEOUT') and fill.shares and fill.shares%1000==0:
                t,limit,reason=trigger(fill.last,fill.price,fill.shares)
                sold=0
                proceeds=0
                sell_cost=0
                if t<cutoff:
                    exit_fill=execute(tape,'SELL',t,limit,fill.shares,scenario,scale,cancel_at=cutoff)
                    sold=exit_fill.shares
                    proceeds=exit_fill.value
                    if sold:
                        sell_cost=float(STRESS.fee('SELL',exit_fill.value,1)['total'])
                residual=fill.shares-sold
                if residual and residual%1000==0:
                    ioc=execute(tape,'SELL',cutoff,None,residual,scenario,scale,ioc=True)
                    if ioc.shares==0 and tape.book(cutoff) and not levels(tape.book(cutoff),'buy',scale):
                        row['liquidity']='NO_EXECUTABLE_BID'
                    if ioc.shares:
                        sell_cost+=float(STRESS.fee('SELL',ioc.value,1)['total'])
                    sold+=ioc.shares
                    proceeds+=ioc.value
                row['remaining_exit_shares']=fill.shares-sold
                row['net_lower_bound']=residual_valuation(fill.price,fill.shares,float(STRESS.fee('BUY',fill.value,1)['total']),
                          float(proceeds),sell_cost,fill.shares-sold,lower_limit,STRESS)
                row.update(exit_reason=reason,exited=sold,exit_status='FLAT' if sold==fill.shares else 'RESIDUAL_UNCONFIRMED')
                if sold==fill.shares:
                    row['net']=round(float(proceeds-fill.value)-sell_cost-float(STRESS.fee('BUY',fill.value,1)['total']),2)
            elif fill.shares:
                row['exit_status']='ODD_LOT_OR_UNCONFIRMED'
            result.append(row)
    return result


def adverse(rows):
    # One formal candidate per day. Permute day labels and resample whole days.
    import random
    from itertools import combinations
    from math import comb
    groups = {}
    for row in rows:
        if row['entry_status'] not in ('TIMEOUT','FULL','PARTIAL_TIMEOUT') or row['counterfactual_return'] is None:
            continue
        day=row['session']
        if day in groups:
            raise ValueError('multiple signals/day require clustered design')
        groups[day]=(bool(row['filled']),row['counterfactual_return'])
    misses=[v for hit,v in groups.values() if not hit]
    hits=[v for hit,v in groups.values() if hit]
    result=dict(unfilled_n=len(misses),filled_n=len(hits),mean_difference=None,p=None,ci95=None)
    if min(len(misses),len(hits))<2:
        return result
    observed=mean(misses)-mean(hits)
    vals=misses+hits
    total=sum(vals)
    extreme=0
    n=comb(len(vals),len(misses))
    rng=random.Random(102)
    draws=(combinations(vals,len(misses)) if n<=20000 else
           (rng.sample(vals,len(misses)) for _ in range(20000)))
    for draw in draws:
        x=sum(draw)
        extreme+=abs(x/len(misses)-(total-x)/len(hits))>=abs(observed)-1e-12
    boot=[mean(rng.choices(misses,k=len(misses)))-mean(rng.choices(hits,k=len(hits))) for _ in range(5000)]
    result.update(mean_difference=observed,p=extreme/n if n<=20000 else (extreme+1)/20001,
                  ci95=quantiles(boot,(.025,.975)))
    return result


def summary(rows):
    known=[r for r in rows if r['entry_status'] in ('TIMEOUT','FULL','PARTIAL_TIMEOUT')]
    filled=[r for r in known if r['filled']]
    full=sum(r['filled']==r['requested'] for r in filled)
    def ev(group):
        return mean(r['net'] for r in group) if group and all(r['net'] is not None for r in group) else None
    return dict(signals=len(rows),sent=len(rows),known=len(known),filled=len(filled),full=full,
                fill_rate=len(filled)/len(known) if known else None,
                partial_rate=(len(filled)-full)/len(known) if known else None,
                slippage_bps_p50_p95=quantiles([r['slippage_bps'] for r in filled if r['slippage_bps'] is not None],(.5,.95)),
                conditional_ev=ev(filled),unconditional_ev=ev(rows),
                paired_net_delta=sum(r['net']-r['old_proxy_net'] for r in rows) if ev(rows) is not None and all(r['old_proxy_net'] is not None for r in rows) else None,
                adverse_selection=adverse(rows))


def main(out):
    paths=[ROOT/'execution_simulator_v02/cohort.json',ROOT/'cost_model_v01/freeze.json',ROOT/'cost_model_v01/run.py',
           ROOT/'yuanta_live_runtime_v01/strategy.py',ROOT/'yuanta_intraday_shadow_v01/direction_follow_backtest.py']
    freeze=json.loads(paths[1].read_text())
    if freeze['sha256']!=digest(ROOT/'cost_model_v01/model.py'):
        raise ValueError('cost model drift')
    limit_index=ROOT/'execution_simulator_v02/daily_limit_sources.json'
    paths.append(limit_index)
    limits={}
    for key,ref in json.loads(limit_index.read_text()).items():
        source=ROOT/ref['path']
        if digest(source)!=ref['sha256']:
            raise ValueError('daily limit source hash mismatch')
        paths.append(source)
        limits[key]=json.loads(source.read_text())
    rows=[]
    for p in [ROOT / key for key in json.loads((ROOT/'execution_simulator_v02/cohort.json').read_text())]:
        mp=p.with_name('manifest.json')
        m=json.loads(mp.read_text())
        if digest(p)!=m['artifacts'][p.name]:
            raise ValueError('paper hash mismatch')
        paths.extend([p,mp])
        for t in map(json.loads,p.open()):
            if t['strategy_variant']=='PRODUCTION_ANTI_CHASE' and t['side']=='LONG':
                folder=RUNS/m['source_run_id']
                if json.loads((folder/'run_manifest.json').read_text())['manifest_hash']!=m['source_manifest_hash']:
                    raise ValueError('paper source mismatch')
                rows.extend(session(t,folder,paths,limits.get(t['session_date']+'-'+t['stock_id'])))
    scenarios=[dict(queue=q,delay_ms=d,timeout_s=s,tracks={str(scale):summary([r for r in rows
               if r['scenario']==(q,d,s) and r['hypothetical_shares_per_unit']==scale]) for scale in (1,1000)})
               for q,d,s in SCENARIOS]
    publish(out,'execution_simulator_v02',paths,dict(rows=rows,scenarios=scenarios,prospective_sessions=0,
            executable_expectancy=None,calibration='NOT_READY',sample='Frozen available production LONG paper-trade records through 2026-12-10'))


if __name__=='__main__':
    main(sys.argv[1])
