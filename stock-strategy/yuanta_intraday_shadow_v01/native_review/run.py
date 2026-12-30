"""Read-only 12/30 pre-fix attribution."""
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

from cost_model_v01.evidence import ROOT
from cost_model_v01.run import archived
from cost_model_v01.settlement_pending_v1.artifacts import publish
from expanded_shadow_universe_v01.subscriptions import batches


def run(destination):
    folder = ROOT / 'yuanta_intraday_shadow_v01/runtime/runs/20261230T005007.301546Z_81d46186'
    files = ['ticks.jsonl.gz', 'market_context_ticks.jsonl.gz', 'expanded_ticks.jsonl.gz']
    sources = [ROOT/'cost_model_v01/run.py', ROOT/'expanded_shadow_universe_v01/subscriptions.py']
    archived(folder, files+['watchlist.json','g4_recording.json'], sources)
    w = json.loads((folder/'watchlist.json').read_text())
    rec = json.loads((folder/'g4_recording.json').read_text())
    markets = {}
    for item in w['stocks'] + w['market_context'] + w['expanded_shadow_universe']['stocks']:
        markets.setdefault(item['stock_id'], item['market'])
    by_stock = {k:Counter() for k in markets}
    seen = set()
    for file in files:
        with gzip.open(folder/file) as stream:
            for r in map(json.loads, stream):
                if r['callback_seq'] in seen:
                    continue
                seen.add(r['callback_seq'])
                x = by_stock[r['stock_id']]
                if r['cumulative_volume'] is not None:
                    x['present'] += 1
                    x['future'] += int(r['watchlist_asof_ns']['cumulative_volume'] > r['callback_monotonic_ns'])
                else:
                    x['late' if x['present'] else 'initial'] += 1
    rows = []
    for i, group in enumerate(batches(list(markets)),1):
        totals = sum((by_stock[k] for k in group),Counter())
        rows.append(dict(batch=i, **Counter(markets[k] for k in group),
                         stocks=len(group), with_value=sum(bool(by_stock[k]['present']) for k in group),
                         present=totals['present'], before_first=totals['initial'] if totals['present'] else 0,
                         absent_all_day=sum(by_stock[k]['initial'] for k in group if not by_stock[k]['present']),
                         late=totals['late'], future=totals['future']))
    c = rec['counts']
    if len(seen)!=c['cumulative_volume_expected'] or sum(r['present'] for r in rows)!=c['cumulative_volume']:
        raise ValueError('callback reconciliation')
    rates = {k:c.get(k,0)/c[k+'_expected'] for k in ('total_buy_volume','total_sell_volume','cumulative_volume')}
    summary = dict(status='NOT_READY', coverage_by_row=rates, counts=c, batches=rows,
                   index_flag_counts=rec['native'].get('index_flag_counts'), native_counts=rec['native']['counts'])
    a,b = rows
    report = f"""# 2026-12-30 discovery｜Tier 0 未通過，G1 0/5
總買、總賣各 0/{c['total_buy_volume_expected']} 五檔列。累計量 {a['present']}/{len(seen)} 逐筆列（{rates['cumulative_volume']:.3%}），股票日有值 200/308。未來值 0。
第 1 批上市 125、上櫃 75，首值前缺 {a['before_first']} 列。第 2 批上市 63、上櫃 45，全天缺 {b['absent_all_day']} 列。
舊版將 SDK Void 誤判 RuntimeError，記 1 次失敗並中止後續批次。離線重現，非市場拒絕證據。
SDK 離線物件驗證 17 委託買進總口數、19 委託賣出總口數、10 總成交量、29 TotalVol。舊檔無 flag 分布，無法確認實送 17/19 或拆分 10/29。
12/31 待驗三欄各 >99%、完整場、有效 seal、零下單。P0 NOT_READY。
"""
    publish(destination, __package__, sources, rows, summary, report)


if __name__ == '__main__':
    run(sys.argv[1])
