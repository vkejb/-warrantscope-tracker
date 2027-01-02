"""Offline SDK type replay. Does not instantiate a trader or connect to a service."""
from datetime import datetime
from pathlib import Path
import sys
from unittest.mock import Mock

from cost_model_v01.evidence import digest
from cost_model_v01.settlement_pending_v1.artifacts import publish
from yuanta_intraday_shadow_v01.main import _load_api, DEFAULT_VENDOR_DIR
from .route import Route, QuoteHost, SUB, SNAP, SAMPLE, TZ, preflight


def check(ok):
    if not ok:
        raise RuntimeError('offline SDK route mismatch')


def run(dest):
    _load_api(DEFAULT_VENDOR_DIR)
    from System.Collections.Generic import List
    from YuantaOneAPI import QueryWatchListResult, QueryWatchList, WatchListResult
    host = QuoteHost(Mock(return_value=None),Mock(return_value=None),Mock(return_value=True))
    now = datetime(2027,1,4,9,5,tzinfo=TZ)
    router = Route(host,1,clock=lambda:now)
    synthetic = dict(day='20270104',seal='20261231',measured_at=now.replace(hour=8,minute=49),
                     rate_reserved=True,isolated=True,exclusive_callbacks=True,main_healthy=True,
                     sample_covered=True,coexistence=True,main_symbols=20,connection_used=60,account_used=60)
    check(router.start(synthetic))
    router.pulse(1,gap=False,reconnects=0,coverage_ok=True)
    router.step()
    subscriptions, = host.subscribe.call_args.args
    quotes, = host.query.call_args.args
    check(len(subscriptions)==60 and len(quotes)==20)
    for s in subscriptions:
        event = WatchListResult()
        event.MarketType,event.StkCode = s.MarketType,s.StockCode
        event.IndexFlag,event.Value = s.IndexFlag,10.0
        router.on_response(1,*SUB,None,event)
    snapshot = QueryWatchListResult()
    snapshot.QueryWatchList = List[QueryWatchList]()
    for q in quotes:
        row = QueryWatchList()
        row.MarketNo,row.StkCode = q.MarketType,q.StockCode
        row.OrderBuyQty = row.OrderSellQty = 10
        snapshot.QueryWatchList.Add(row)
        router.book(1,(str(q.MarketType),q.StockCode),[1]*5,[1]*5)
    router.on_response(1,*SNAP,None,snapshot)
    while not router.queue.empty() and not router.halt.is_set():
        router.step()
    check(router.probe.status=='ACTIVE' and not router.halt.is_set())
    check(router.probe.flags=={'10':20,'17':20,'19':20})
    rows = [dict(venue=v,symbol=k,synthetic_matches=c['17_equal']+c['19_equal'])
            for (v,k),c in router.probe.stats.items()]
    check(all(r['synthetic_matches']==2 for r in rows))
    router.pulse(1,gap=True,reconnects=0,coverage_ok=True)
    router.step()
    check(router.probe.status=='ABORT_MAIN_HEALTH' and host.unsubscribe.call_count==1)
    gate = preflight(now.replace(hour=8,minute=50),{})
    check(gate['status']=='DEFER_NEXT_SESSION')
    summary = dict(mode='OFFLINE_SYNTHETIC',live='BLOCKED_LIVE',sdk_sent=0,synthetic_matches=40,
                   synthetic_flags=router.probe.flags,synthetic_gap=router.probe.status,
                   if_missing_at_cutoff=gate['status'],coexistence='UNKNOWN',account_remaining=None,
                   connection_remaining=None,delivery=None,
                   sha256={f:digest(DEFAULT_VENDOR_DIR/f) for f in
                           ('IO_Doc/OnResponse_IO_Spec.doc','IO_Doc/FunctionList.xlsx','YuantaSparkAPI.dll')})
    publish(dest,__package__,[SAMPLE,SAMPLE.parents[1]/'probe.py',SAMPLE.parents[2]/'main.py'],
            rows,summary,'# 隔離回報路由｜離線通過，BLOCKED_LIVE\n\n'
            'SDK 合成回報 20 檔 × 3 欄，快照配對 40/40。模擬 gap 僅解除 probe。實送 0。\n'
            '共存與當日兩項容量 UNKNOWN。08:50 前未齊則順延下一交易日，主錄製照常。\n')


if __name__ == '__main__':
    run(Path(sys.argv[1]))
