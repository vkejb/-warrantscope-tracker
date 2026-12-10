"""Use archived callbacks only. Fixed 23–27 November diagnostic window."""
import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from heapq import merge
from math import comb
from pathlib import Path

from .evidence import ROOT, digest, publish
from .model import STRESS

RUNS = ROOT / 'yuanta_intraday_shadow_v01/runtime/runs'
TZ = timezone(timedelta(hours=8))


def records(path):
    with gzip.open(path, 'rt') as stream:
        for line in stream:
            yield json.loads(line)


def quantiles(values, ps=(.5, .95, .99)):
    if not values:
        return [None] * len(ps)
    values = sorted(values)
    from math import ceil
    return [values[ceil(len(values)*p)-1] for p in ps]


def archived(folder, files, paths):
    mp = folder / 'run_manifest.json'
    m = json.loads(mp.read_text())
    from yuanta_intraday_shadow_v01.collector import canonical_bytes
    import hashlib
    if hashlib.sha256(canonical_bytes({k:v for k,v in m.items() if k!='manifest_hash'})).hexdigest()!=m['manifest_hash']:
        raise ValueError('source manifest mismatch')
    if m['status'] != 'COMPLETE' or any(m[k] != 0 for k in ('actual_orders','actual_fills','broker_order_calls')) or m['event_counts']['callback_errors']:
        raise ValueError(f'incomplete archive {folder.name}')
    for f in files:
        if digest(folder / f) != m['artifacts'][f]:
            raise ValueError(f'archive hash mismatch {f}')
    paths.extend([mp, *(folder / f for f in files)])
    return m


def audit(folder, paths):
    files = ['ticks.jsonl.gz','books.jsonl.gz']
    archived(folder, files, paths)
    # First 15 continuous-trading minutes. Same-side, same-price book intervals
    # containing one print only. Cancellations and replenishment remain confounders.
    books, trades = {}, defaultdict(list)
    count = defaultdict(Counter)
    latency = []
    negative = invalid_clock = 0
    for q in merge(*(records(folder / f) for f in files), key=lambda q:q['received_at']):
        stamp = datetime.fromisoformat(q['received_at'].replace('Z','+00:00')).astimezone(TZ)
        if stamp.hour < 9:
            continue
        if (stamp.hour, stamp.minute) >= (9, 15):
            break
        key = (q['market'],q['stock_id'])
        if q['event_type'] == 'STOCK_TICK':
            t = datetime.fromisoformat(stamp.date().isoformat()+'T'+q['quote_time']).replace(tzinfo=TZ)
            if t.hour < 9:
                invalid_clock += 1
                continue
            ms = round((stamp-t).total_seconds()*1000, 3)
            if ms < 0:
                negative += 1
            else:
                latency.append(ms)
            trades[key].append((float(q['deal_price']),int(q['deal_volume'])))
            continue
        old = books.get(key)
        books[key] = q
        ticks = trades.pop(key, [])
        if old is None or len(ticks) != 1:
            continue
        price, volume = ticks[0]
        for side in ('buy','sell'):
            prices, sizes = side+'_prices', side+'_volumes'
            if not all(x.get(prices) and x.get(sizes) for x in (old,q)):
                continue
            if float(q[prices][0]) != price or float(old[prices][0]) != price:
                continue
            delta = int(old[sizes][0])-int(q[sizes][0])
            if delta <= 0 or volume <= 0:
                continue
            c = count[key]
            c['matched_intervals'] += 1
            c['same_raw_unit'] += delta == volume
            c['depth_1000x_tick'] += delta == volume*1000
            c['tick_1000x_depth'] += delta*1000 == volume
    return dict(run=folder.name, nonnegative_latency_n=len(latency),negative_latency_n=negative, invalid_exchange_clock_n=invalid_clock,
                exchange_to_receive_ms=quantiles(latency), receive_to_decision_ms=None,
                matched={f'{m}/{s}':dict(c) for (m,s),c in count.items()})


def official_unit_crosscheck(reports, paths):
    """Compare regular-session serial-deduplicated volume with independent official day totals."""
    import io
    import zipfile
    package=ROOT/'shadow_daily_runner/runtime/clean/weekly_2026_W48_official_through_20261127_26a1801df9a4_713b58ca8188.zip'
    meta=package.with_suffix('.zip.metadata.json')
    provenance=json.loads(meta.read_text())
    if digest(package)!=provenance['sha256']:
        raise ValueError('official EOD package mismatch')
    paths.extend([package,meta,ROOT/'shadow_daily_runner/normalize.py'])
    with zipfile.ZipFile(package) as z, z.open(provenance['member']) as member:
        volumes={(r['date'],r['code']):int(r['volume']) for r in csv.DictReader(io.TextIOWrapper(member)) if r['volume'].isdigit()}
    output=[]
    for day in reports:
        name=day['run']
        totals=Counter()
        seen=set()
        for row in records(RUNS/name/'ticks.jsonl.gz'):
            if not '09:00'<=(row.get('quote_time') or '')<='13:30:00.999' or str(row.get('tick_type'))!='0':
                continue
            key=(row['market'],row['stock_id'])
            serial=(key,row['serial_no'])
            if serial in seen:
                continue
            seen.add(serial)
            totals[key]+=int(row['deal_volume'])
        for (market,symbol),raw in sorted(totals.items()):
            official=volumes.get((name[:8],symbol))
            if raw>0 and official:
                output.append(dict(day=name[:8],market=market,symbol=symbol,official_shares=official,
                                   raw_tick_total=raw,ratio=round(official/raw,5)))
    return output


def historical(paths):
    results = {}
    for mod in ('paper_shadow_v01','expanded_shadow_universe_v01'):
        values = []
        for p in sorted((ROOT/mod).glob('runtime/days/202611*/*/paper_trades.jsonl')):
            mp = p.with_name('manifest.json')
            m = json.loads(mp.read_text())
            if digest(p) != m['artifacts'][p.name]:
                raise ValueError('paper archive mismatch')
            paths.extend([mp,p])
            for line in p.read_text().splitlines():
                r = json.loads(line)
                if r['side']=='LONG' and r['strategy_variant']=='PRODUCTION_ANTI_CHASE':
                    values.append((r['entry_price'],r['exit_price'],r['quantity'],r['net_pnl']))
        results[mod] = reprice(values)
    folder = ROOT/'external_watchlist_decision_v02/runtime/full_80_20261118'
    for name in ('simulated_trades','comparator_trades'):
        p = folder/(name+'.csv')
        paths.append(p)
        rows = list(csv.DictReader(p.open()))
        values = [(float(r['entry_price']),float(r['exit_price']),1000,float(r['entry_price'])*1000*float(r['net_return']))
                  for r in rows if r['side']=='LONG' and r['status']=='SIMULATED']
        results['external_'+name] = reprice(values)
    waiting=ROOT/'external_watchlist_wait_for_entry_v01/runtime/replay_20261109_20261118'
    mp=waiting/'run_manifest.json'
    paths.append(mp)
    meta=json.loads(mp.read_text())
    selected={}
    for name in ('signal_results.csv','candidate_results.csv'):
        path=waiting/name
        if digest(path)!=meta['artifacts'][name]:
            raise ValueError('external source mismatch')
        paths.append(path)
        with path.open() as stream:
            selected[name]=list(csv.DictReader(stream))
    quotes={(r['date'],r['stock_id'],datetime.fromisoformat(r['checkpoint']).strftime('%H:%M:%S')):r for r in selected['signal_results.csv']}
    values=[]
    for candidate in selected['candidate_results.csv']:
        if candidate['trade_status']!='SIMULATED' or candidate['chosen_direction']!='LONG':
            continue
        r=quotes[candidate['date'],candidate['stock_id'],candidate['chosen_checkpoint']]
        if r['net_return']!=candidate['net_return']:
            raise ValueError('external candidate mismatch')
        e,x=float(r['entry_price']),float(r['exit_price'])
        values.append((e,x,1000,e*1000*float(r['net_return'])))
    results['external_wait_selected_LONG_one_lot']=reprice(values)
    return results


def reprice(values):
    old = sum(v[3] for v in values)
    new = sum(float(STRESS.long_net(e,x,q)) for e,x,q,_ in values)
    return dict(n=len(values), old_net=round(old,2) if values else None,
                stress_net=round(new,2) if values else None,
                delta=round(new-old,2) if values else None,actual_net=None)


def main(out):
    paths = []
    reports = [audit(next(RUNS.glob(day+'T*')),paths) for day in
               ('20261123','20261124','20261125','20261126','20261127')]
    eligibility = ROOT/'cash_short_intraday_research_v01/evidence_followup_v01/results_followup_v1/eligibility_candidates.csv'
    paths.append(eligibility)
    coverage = defaultdict(Counter)
    for row in csv.DictReader(eligibility.open(encoding='utf-8-sig')):
        c = coverage[row['market']]
        c['candidate_dates'] += 1
        c['PIT_confirmed'] += row['available_to_original_system_before_entry']=='CONFIRMED'
        c['retrospective_negative'] += row['retrospective_negative_restriction'].lower()=='true'
    winners = 0
    counts = Counter()
    symbols = defaultdict(set)
    for report in reports:
        c = Counter()
        for key, matches in report['matched'].items():
            c.update(matches)
            market,symbol=key.split('/')
            symbols[market].add(symbol)
        winners += c['same_raw_unit']>max(c['depth_1000x_tick'],c['tick_1000x_depth'])
        counts.update(c)
    official_comparison=official_unit_crosscheck(reports,paths)
    n=len(reports)
    unit = dict(counts=counts, symbols={k:len(v) for k,v in symbols.items()}, session_wins=winners,
                one_sided_sign_p=sum(comb(n,k) for k in range(winners,n+1))/2**n)
    from yuanta_live_runtime_v01.strategy import LiveDirectionEngine
    paths.extend([ROOT/'yuanta_live_runtime_v01/strategy.py', ROOT/'yuanta_intraday_shadow_v01/direction_follow_backtest.py'])
    def stop(net):
        low,high=0.01,100.0
        for _ in range(55):
            mid=(low+high)/2
            if net(mid)<=-3500:
                low=mid
            else:
                high=mid
        return round(100-low,6)
    risk=dict(entry=100,shares=1000,formal_price_R=stop(lambda x: LiveDirectionEngine._projected_net('LONG',100,x,1000)),
              stress_price_R=stop(lambda x:STRESS.long_net(100,x,1000)),actual_price_R=None)
    publish(out,'cost_model_v01',paths,dict(sessions=reports, historical=historical(paths),risk=risk,
            eligibility_coverage=coverage,relative_units=unit,official_share_comparison=official_comparison,
            absolute_depth_unit='EMPIRICALLY_SUPPORTS_LOTS_VENDOR_FIELD_UNVERIFIED', sell_first='UNKNOWN', actual_fees='MISSING_DATA',
            model_sha256=digest(ROOT/'cost_model_v01/model.py')))


if __name__=='__main__':
    main(sys.argv[1])
