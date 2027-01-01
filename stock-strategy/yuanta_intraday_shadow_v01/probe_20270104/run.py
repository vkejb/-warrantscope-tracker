"""Prepare the frozen candidate set with no network or login."""
from pathlib import Path
import sys
from cost_model_v01.evidence import ROOT, digest
from cost_model_v01.settlement_pending_v1.artifacts import publish
from expanded_shadow_universe_v01.universe import _official_eod, load_universe, DEFAULT_AUDIT_DIR
from yuanta_intraday_shadow_v01.main import DEFAULT_VENDOR_DIR, _load_api
from .probe import LIMIT, requests


def sample():
    data, evidence = _official_eod('20261231',DEFAULT_AUDIT_DIR)
    _, pool = load_universe('20261230')
    rows = []
    for market,venue in [('TWSE','TWSE'),('TPEX','TWOTC')]:
        names = [x.stock_id for x in pool if x.market == market and x.stock_id in data
                 and data[x.stock_id]['market'] == market and int(data[x.stock_id]['volume']) > 0]
        names.sort(key=lambda k:(int(data[k]['volume']),k))
        if len(set(names)) < 10:
            raise ValueError('insufficient sample')
        for band, codes in [('LOW',names[:5]),('HIGH',names[-5:])]:
            rows.extend(dict(venue=venue,symbol=k,band=band) for k in codes)
    return rows,evidence


def prepare(destination):
    rows, evidence = sample()
    _load_api(DEFAULT_VENDOR_DIR)
    subs, quotes = requests([(r['venue'],r['symbol']) for r in rows])
    if len(subs)!=60 or len(quotes)!=20 or {int(s.IndexFlag) for s in subs}!={17,19,10}:
        raise ValueError('request mismatch')
    docs = ['元大證券API操作說明(跨平台版本).pdf','IO_Doc/FunctionList.xlsx','YuantaSparkAPI.dll']
    docs.extend('IO_Doc/'+n+'_IO_Spec.doc' for n in ('SubscribeWatchlist','SubscribeWatchlistAll','GetWatchListAll'))
    sources = [ROOT/'expanded_shadow_universe_v01/universe.py',
               ROOT/'expanded_shadow_universe_v01/runtime/seals/20261230.json',Path(evidence['audit_path'])]
    sources.extend(Path(x['path']) for x in evidence['sources'].values())
    summary = dict(session='20270104',status='BLOCKED_LIVE',coexistence='UNKNOWN',
                   account_capacity='UNKNOWN', connection_capacity='UNKNOWN', live_values=None,
                   units='UNKNOWN', sdk_sha256={f:digest(DEFAULT_VENDOR_DIR/f) for f in docs},
                   offline_subscriptions=len(subs),offline_quotes=len(quotes),max_summary_bytes=LIMIT)
    publish(destination,__package__,sources,rows,summary,
            '# 2027-01-04 原生量 probe｜離線準備\n\n'
            '上市與上櫃各 10 檔，高低量各半。SDK 已建 60 筆指定欄位及 20 筆查詢物件，送出 0。\n'
            '同帳戶同連線共存、當日用量與隔離介面未證實。BLOCKED_LIVE，17/19 到達與單位 UNKNOWN。\n'
            '主錄製不變。G1 0/5，P0 NOT_READY。\n')


if __name__ == '__main__':
    prepare(sys.argv[1])
