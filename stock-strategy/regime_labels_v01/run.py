"""EXP-104 discovery labels. No order permissions are inferred."""
import csv
import io
import json
import sys
import zipfile
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

from cost_model_v01.evidence import ROOT, digest, write
from .acquire import universe

HERE = Path(__file__).resolve().parent
DAILY = ROOT / 'shadow_daily_runner/runtime'
UNKNOWN = 'UNKNOWN'
NOTICES = ('BASE','202611060002','202611190001','202611210001')


def regimes(day):
    date.fromisoformat(day)
    if len(day) != 8:
        raise ValueError(day)
    rid = sum(day >= d for d in ('20261109','20261120','20261123'))
    return dict(regime_id=rid, source_notice=NOTICES[rid],
                borrowed_cap_pct=(30,3,1,1)[rid], margin_ratio_pct=(90,130,130,150)[rid],
                maintenance_pct=120 if day >= '20261124' else 130,
                oddlot_regime='POST' if day >= '20261207' else 'PRE',
                disposition_regime='POST' if day >= '20260810' else 'PRE',
                attention_relaxation=UNKNOWN)


def price_flags(day, prev, prior):
    tags = regimes(day)
    drop = UNKNOWN
    if prev and prior and min(prev, prior) > 0:
        drop = 'YES' if prev*1000 <= prior*965 else 'NO'
    restricted = tags['regime_id']==3 or (tags['regime_id']==2 and drop=='YES')
    allowed = 'NO' if restricted else UNKNOWN
    return dict(**tags, prev_close=prev or UNKNOWN, prev_day_drop_ge_3p5=drop,
                margin_short_below_prev_close_allowed=allowed,
                borrowed_short_below_prev_close_allowed=allowed,
                convert_to_margin_or_borrowed_allowed=allowed,
                daytrade_sell_first_below_prev_close=UNKNOWN)


def stock_flags(day, code, flags, events):
    active = [(notice,start,end) for symbol,notice,start,end in events
              if symbol == code and start <= day <= end]
    if any(notice >= day for notice,_,_ in active):
        raise ValueError('late disposition notice')
    flag = flags[code]
    if flag not in (None,'','Y','＊'):
        raise ValueError(flag)
    return dict(disposition='YES' if active else 'NO',
                disposition_start='|'.join(a[1] for a in active),
                disposition_end='|'.join(a[2] for a in active),
                daytrade_listed='YES' if flag is not None else 'NO',
                sell_first_suspended=UNKNOWN if flag is None else ('YES' if flag else 'NO'),
                short_eligible=UNKNOWN, pit_eligible=UNKNOWN)


def history(paths):
    cal = DAILY/'trading_calendar.csv'
    meta = DAILY/'trading_calendar.metadata.json'
    audit = DAILY/'audit/official_eod_through_20261211.json'
    paths.extend([cal,meta,audit])
    if digest(cal) != json.loads(meta.read_text())['calendar_sha256']:
        raise ValueError('calendar hash')
    dates = [r['date'].replace('-','') for r in csv.DictReader(cal.read_text().splitlines())]
    prices = {}
    for item in json.loads(audit.read_text())['archives']:
        archive = DAILY/'clean'/item['filename']
        if digest(archive) != item['sha256']:
            raise ValueError(archive)
        paths.append(archive)
        with zipfile.ZipFile(archive) as z, z.open(item['member']) as member:
            for r in csv.DictReader(io.TextIOWrapper(member)):
                key = (r['date'],r['code'])
                if key in prices:
                    raise ValueError(key)
                prices[key] = Decimal(r['close'])
    return dates, prices


def route(row, price, kind):
    if kind in ('margin','borrowed') and row['prev_close'] != UNKNOWN:
        if Decimal(str(price)) < row['prev_close'] and row[kind+'_short_below_prev_close_allowed']=='NO':
            return 'INFEASIBLE-PRICE'
    return 'UNKNOWN-VERIFY'


def relabel(index, paths):
    rows = []
    files = sorted((ROOT/'short_side_study_v01').glob('results*/daily_results.json'))
    files += sorted((ROOT/'raw_short_shadow_v01/validation/20261013_final').glob('*/unit_*/trade.json'))
    for file in files:
        paths.append(file)
        data = json.loads(file.read_text())
        for trade in data if isinstance(data,list) else [data]:
            if trade.get('side') != 'SHORT' or trade['status'] != 'SCORED_TRADE':
                continue
            day, code = trade['date'], trade['stock_id']
            label = index[day,code]
            rows.append(dict(source=file.parent.name if isinstance(data,list) else 'raw_final',
                             date=day, symbol=code, variant=trade['variant'], scenario=trade['scenario'],
                             multiplier=trade['volume_multiplier'], entry=trade['entry_price'],
                             original_net=trade['net_pnl'], regime_id=label['regime_id'],
                             **{kind:route(label,trade['entry_price'],kind)
                                for kind in ('margin','borrowed','cash')}))
    return rows


def signals(index, paths):
    rows = []
    for file in sorted((ROOT/'short_side_study_v01').glob('results*/qualified_signals.json')):
        paths.append(file)
        for signal in json.loads(file.read_text()):
            if signal['side'] != 'SHORT':
                continue
            day, code = signal['date'], signal['stock_id']
            label = index[day,code]
            rows.append(dict(source=file.parent.name, date=day, symbol=code,
                             variant=signal['variant'], decision=signal['decision_time'],
                             entry=signal['entry_price'], regime_id=label['regime_id'],
                             **{k:route(label,signal['entry_price'],k)
                                for k in ('margin','borrowed','cash')}))
    return rows


def seal(source, target):
    # Enrich a new local seal before hashing it. Published receipts stay hash/time only.
    metadata = json.loads(source.read_text())
    day = date.fromisoformat(metadata['day']).strftime('%Y%m%d')
    tags = regimes(day)
    for field in ('regime_id','oddlot_regime','disposition_regime','maintenance_pct'):
        if metadata.setdefault(field,tags[field]) != tags[field]:
            raise ValueError(field)
    write(target,metadata)


def save_csv(file, rows):
    with file.open('x') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main(out):
    if out.exists():
        raise FileExistsError(out)
    snapshot = HERE/'snapshot.json'
    sources = [snapshot,HERE/'run.py',HERE/'acquire.py',HERE/'README.md',
               ROOT/'cost_model_v01/evidence.py',
               ROOT/'cash_short_intraday_research_v01/evidence_followup_v01/eligibility_audit.py']
    data = json.loads(snapshot.read_text())
    calendar, prices = history(sources)
    days, hashes = universe()
    if hashes != data['watches'] or days.keys() != data['daily'].keys() or '20261023' in calendar:
        raise ValueError('archive changed')
    index = {}
    for day, stocks in days.items():
        i = calendar.index(day)
        for market, code in stocks:
            prev, prior = [prices.get((calendar[i-j],code)) for j in (1,2)]
            flags = data['daily'][day][market]['flags']
            index[day,code] = dict(date=day, symbol=code, market=market,
                                   **price_flags(day,prev,prior),
                                   **stock_flags(day,code,flags,data['disposal'][market]['events']))
    trades = relabel(index,sources)
    candidates = signals(index,sources)
    rows = list(index.values())
    g1 = ROOT/'cost_model_v01/book_units_v1/discovery/stock_days.csv'
    sources.append(g1)
    with g1.open() as stream:
        subset = [index[r['day'],r['code']] for r in csv.DictReader(stream)]
    counts = Counter((r['regime_id'],r['oddlot_regime'],r['market']) for r in rows)
    summary = dict(days=len(days), stock_days=len(rows), excluded=['20261023'],
                   strata={'/'.join(map(str,k)):n for k,n in sorted(counts.items())},
                   g1_disposition=Counter(r['disposition'] for r in subset),
                   conditional=Counter(r['prev_day_drop_ge_3p5'] for r in rows if r['regime_id']==2),
                   shorts=len(trades), signals=len(candidates), pit_confirmed=0)
    for field in ('disposition','daytrade_listed','sell_first_suspended','short_eligible'):
        summary[field] = Counter(r[field] for r in rows)
    for kind in ('margin','borrowed','cash'):
        summary[kind] = Counter(t[kind] for t in trades)
    summary['pnl_share_pct'] = {}
    for source in sorted({t['source'] for t in trades}):
        sample = [t for t in trades if t['source']==source]
        total = sum(t['original_net'] for t in sample)
        summary['pnl_share_pct'][source] = {
            kind:100*sum(t['original_net'] for t in sample if t[kind]=='INFEASIBLE-PRICE')/total
            if total else None for kind in ('margin','borrowed','cash')}
    report = [
        '# EXP-104 · DISCOVERY · 制度標籤完成，放空資格 UNKNOWN',
        '',
        f"交易日 {len(days)}，股票日 {len(rows)}，當沖名單 {summary['daytrade_listed']['YES']}，先賣暫停 {summary['sell_first_suspended']['YES']}。",
        f"公告處置 {summary['disposition']['YES']}，G1 命中 {summary['g1_disposition']['YES']}/{len(subset)}。",
        f"11/20 跌幅達門檻 {summary['conditional']['YES']}/30。注意股放寬 UNKNOWN。",
        f"SHORT 入選 {len(candidates)}，已計分情境 {len(trades)}，限空期情境 {sum(t['regime_id']>0 for t in trades)}。",
        '',
        '|路徑|價格不可行|待核|',
        '|---|---:|---:|',
    ]
    for kind in ('margin','borrowed','cash'):
        report.append(f"|{kind}|{summary[kind]['INFEASIBLE-PRICE']}|{summary[kind]['UNKNOWN-VERIFY']}|")
    out.mkdir()
    (out/'report.md').write_text('\n'.join(report)+'\n')
    save_csv(out/'signals.csv',candidates)
    save_csv(out/'eligibility.csv',rows)
    save_csv(out/'short_labels.csv',trades)
    write(out/'summary.json',summary)
    write(out/'run_manifest.json',dict(evidence='RETROSPECTIVE_DISCOVERY',inputs={
        str(p.relative_to(ROOT)):digest(p) for p in sources},
        outputs={p.name:digest(p) for p in sorted(out.iterdir())},
        command='python3.11 -B -m regime_labels_v01.run NEW_DIR'))


if __name__ == '__main__':
    if sys.argv[1] == 'seal':
        seal(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        main(Path(sys.argv[1]))
