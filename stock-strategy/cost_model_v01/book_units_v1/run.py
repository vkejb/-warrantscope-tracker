"""EXP-103 G1. Quarantine-only audit for the frozen Stage A archive schema."""
import csv
import io
import json
import sys
import zipfile
from collections import Counter, defaultdict
from heapq import merge
from pathlib import Path

from ..evidence import ROOT, digest, write
from ..run import RUNS, archived, records, quantiles

HERE = Path(__file__).resolve().parent
DAILY = ROOT / 'shadow_daily_runner/runtime'
PACKAGES = {
    'pre': 'weekly_2026_W48_official_through_20261127_26a1801df9a4_713b58ca8188.zip',
    'post': 'weekly_2026_W50_official_through_20261211_ff0a4fe77632_940a31f6a605.zip',
}
SIDES = ('buy', 'sell')
FIELDS = ['deal_volume'] + [f'{s}_volumes[{i}]' for s in SIDES for i in range(5)]


def official(period, sources):
    package = DAILY / 'clean' / PACKAGES[period]
    meta = package.with_suffix('.zip.metadata.json')
    spec = json.loads(meta.read_text())
    if digest(package) != spec['sha256']:
        raise ValueError('official archive mismatch')
    sources.extend([package, meta])
    data = {}
    with zipfile.ZipFile(package) as z, z.open(spec['member']) as member:
        for row in csv.DictReader(io.TextIOWrapper(member)):
            key = row['date'], row['code']
            if key in data:
                raise ValueError(key)
            data[key] = int(row['volume'])
    return data


def check_prices(book, counts):
    for side in SIDES:
        prices = book[side + '_prices']
        sizes = book[side + '_volumes']
        if len(prices) != 5 or len(sizes) != 5:
            raise ValueError('book shape')
        for i, value in enumerate(prices):
            price = float(value)
            if price == 0:
                continue
            if abs(price) == 99999.9999:
                counts[f'{side}{i}_special'] += 1
                continue
            cents = round(price * 100)
            step = next(step for bound, step in [(10,1),(50,5),(100,10),(500,50),
                                                  (1000,100),(float('inf'),500)] if price < bound)
            counts[f'{side}{i}_n'] += 1
            counts[f'{side}{i}_bad'] += cents % step != 0 or abs(price*100-cents) > 1e-6


def pair(old, book, prints, stats, ratios):
    if not old or len(prints) != 1:
        return
    price, volume = prints[0]
    if volume <= 0 or price <= 0:
        return
    for side in SIDES:
        prices, sizes = side+'_prices', side+'_volumes'
        if float(old[prices][0]) != price or float(book[prices][0]) != price:
            continue
        delta = int(old[sizes][0]) - int(book[sizes][0])
        stats[side+'_price'] += 1
        if delta <= 0:
            continue
        stats[side+'_paired'] += 1
        stats[side+'_equal'] += delta == volume
        stats[side+'_greater'] += delta > volume
        stats[side+'_1000x'] += delta == 1000*volume
        ratios[side].append(delta / volume)


def scan(folder, totals, ratios, prices):
    books = {}
    pending = defaultdict(list)
    seen = set()
    day = folder.name[:8]
    stocks = json.loads((folder/'watchlist.json').read_text())['stocks']
    counts = {(s['market'],s['stock_id']): Counter() for s in stocks}
    if len(counts) != 30:
        raise ValueError('Top30 coverage')
    ticks = records(folder/'ticks.jsonl.gz')
    depth = records(folder/'books.jsonl.gz')
    for event in merge(ticks, depth, key=lambda q:q['received_at']):
        stamp = event['received_at']
        if not stamp.endswith('Z') or stamp[:10].replace('-', '') != day:
            raise ValueError(stamp)
        key = event['market'], event['stock_id']
        stats = counts[key]
        opening = '01:00' <= stamp[11:16] < '01:15'
        if any(k in event for k in ('board','board_type','odd_lot','disposition','total_volume')):
            raise ValueError('schema changed, re-audit field coverage')
        if event['event_type'] == 'STOCK_TICK':
            volume = int(event['deal_volume'])
            serial = key, event['serial_no']
            if ('09:00' <= event['quote_time'] <= '13:30:00.999'
                    and str(event['tick_type']) == '0' and serial not in seen):
                stats['total'] += volume
                seen.add(serial)
            if opening and event['quote_time'] >= '09:00':
                pending[key].append((float(event['deal_price']), volume))
        elif event['event_type'] == 'FIVE_LEVEL':
            stats['books'] += 1
            if opening:
                check_prices(event, prices)
                pair(books.get(key), event, pending.pop(key, []), stats, ratios)
                books[key] = event
        else:
            raise ValueError('unknown callback')
    for (market, code), stats in sorted(counts.items()):
        shares = totals.get((day, code))
        raw = stats['total']
        yield dict(day=day, market=market, code=code, books=stats['books'], raw=raw,
                   shares=shares, ratio=round(shares/raw, 6) if shares and raw else None,
                   **{s+'_'+k:stats[s+'_'+k] for s in SIDES
                      for k in ('price','paired','equal','greater','1000x')})


def audit(period, sources):
    totals = official(period, sources)
    ratios = defaultdict(list)
    prices = Counter()
    rows, excluded = [], []
    days = range(23,28) if period == 'pre' else range(7,12)
    for number in days:
        day = ('202611' if period == 'pre' else '202612') + f'{number:02}'
        folder, = RUNS.glob(day+'T*')
        manifest = folder/'run_manifest.json'
        if json.loads(manifest.read_text())['status'] == 'PARTIAL_SESSION':
            sources.append(manifest)
            excluded.append(day)
            continue
        archived(folder, ['ticks.jsonl.gz','books.jsonl.gz','watchlist.json'], sources)
        rows.extend(scan(folder, totals, ratios, prices))
    result = dict(excluded=excluded, stock_days=len(rows), eligible=0, price_grid=prices)
    for market in ('TWSE','TPEX'):
        sample = [r for r in rows if r['market']==market]
        valid = [r for r in sample if r['ratio'] is not None]
        result[market] = dict(n=len(sample), comparable=len(valid),
                              matches=sum(r['shares']==1000*r['raw'] for r in valid))
    for side in SIDES:
        values = ratios[side]
        result[side] = dict(n=len(values), equal=values.count(1), greater=sum(v>1 for v in values),
                            price=sum(r[side+'_price'] for r in rows),
                            quantiles=quantiles(values,(.05,.5,.95)),
                            excess_quantiles=quantiles([v for v in values if v>1],(.05,.5,.95)))
    return rows, result


def fraction(a, b):
    return f'{a}/{b} ({a/b:.2%})' if b else 'NA'


def render(directory, results, rows, sources):
    lines = ['# EXP-103 G1 · DISCOVERY · UNKNOWN · P0 NOT_READY',
             '', '處置、整零股未能排除，合格股票日 0。99% 門檻與雙證據均未通過。',
             'TWSE 含零股及盤後定價。TPEx 不含定價，零股口徑 UNKNOWN。漲跌停價 NA。',
             '總買量、總賣量、累計量未錄製。EXP-102 排隊量單位 UNKNOWN。',
             '', '## 隔離樣本（不計驗收）', '',
             '|期間|市場|官方股數＝逐筆合計×1000|缺對照或無量|',
             '|---|---|---|---|']
    for period, result in results.items():
        for market in ('TWSE','TPEX'):
            m = result[market]
            rate = fraction(m['matches'], m['comparable'])
            lines.append(f"|{period}|{market}|{rate}|{m['n']-m['comparable']}|")
    lines += ['', '|期間|側|同價中減量|減量＝成交|減量＞成交|倍率 p05/50/95|',
              '|---|---|---|---|---|---|']
    for period, result in results.items():
        for side in SIDES:
            s = result[side]
            rates = [fraction(s['n'],s['price']), fraction(s['equal'],s['n']),
                     fraction(s['greater'],s['n'])]
            lines.append('|'+ '|'.join([period,side,*rates,str(s['quantiles'])])+'|')
        grid = result['price_grid']
        n = sum(v for k,v in grid.items() if k.endswith('_n'))
        bad = sum(v for k,v in grid.items() if k.endswith('_bad'))
        special = sum(v for k,v in grid.items() if k.endswith('_special'))
        result['off_grid'] = f'{bad}/{n}，特殊值 {special}'
    lines += ['', '；'.join(f"{k} 價格跳動單位異常 {v['off_grid']}" for k,v in results.items()),
              '', '## 合格證據', '', '|欄位|單位|官方吻合率|同價減量吻合率|不一致數|pre|post|',
              '|---|---|---|---|---|---|---|']
    lines.extend(f'|{field}|UNKNOWN|NA|NA|NA|UNKNOWN|UNKNOWN|' for field in FIELDS)
    directory.mkdir(exist_ok=False)
    (directory/'report.md').write_text('\n'.join(lines)+'\n')
    with (directory/'stock_days.csv').open('x',newline='') as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    write(directory/'summary.json',dict(periods=results, threshold=.99, evidence='DISCOVERY_ONLY',
          blocks=['BOARD_UNKNOWN','DISPOSITION_UNKNOWN','LIMIT_PRICES_MISSING'],
          fields={p:{f:'UNKNOWN' for f in FIELDS} for p in results}))
    write(directory/'run_manifest.json',dict(
        command='python3.11 -B -m cost_model_v01.book_units_v1.run NEW_DIR',
        inputs={str(p.relative_to(ROOT)):digest(p) for p in sorted(set(sources))},
        outputs={p.name:digest(p) for p in sorted(directory.iterdir())}))


def main(directory):
    if directory.exists():
        raise FileExistsError(directory)
    sources = [HERE/'run.py',HERE/'README.md',HERE.parent/'run.py',HERE.parent/'evidence.py',
               ROOT/'yuanta_intraday_shadow_v01/collector.py',
               ROOT/'yuanta_intraday_shadow_v01/collector_main.py',
               ROOT/'shadow_daily_runner/normalize.py']
    note = DAILY/'raw/twse_eod_20261211/99d8cbc4eeacee712f14220ec2a846974bb47cdb9a2d994bcb4e0202fa83d5e2.json'
    meta = note.with_suffix('.metadata.json')
    sources.append(meta)
    if digest(note) != json.loads(meta.read_text())['sha256'] or '含一般、零股、盤後定價' not in str(json.loads(note.read_text())):
        raise ValueError('TWSE coverage note')
    sources.append(note)
    rows, results = [], {}
    for period in PACKAGES:
        sample, results[period] = audit(period, sources)
        rows.extend(sample)
    render(directory, results, rows, sources)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
