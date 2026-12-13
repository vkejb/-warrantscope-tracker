"""G1 re-screen of frozen per-stock-day sufficient statistics after EXP-104."""
import csv
import json
import sys
from pathlib import Path

from ..book_units_v1.run import FIELDS, SIDES, fraction
from ..evidence import ROOT, digest, write

HERE = Path(__file__).resolve().parent
G1 = HERE.parent / 'book_units_v1/discovery'
LABELS = ROOT / 'regime_labels_v01/discovery'


def verified(directory, name, sources):
    manifest = directory / 'run_manifest.json'
    file = directory / name
    if digest(file) != json.loads(manifest.read_text())['outputs'][name]:
        raise ValueError(f'input drift: {name}')
    sources.extend([manifest, file])
    with file.open() as stream:
        return list(csv.DictReader(stream))


def screen(rows, labels):
    index = {(r['date'], r['market'], r['symbol']): r for r in labels}
    if len(index) != len(labels):
        raise ValueError('duplicate EXP-104 key')
    seen = set()
    for row in rows:
        key = row['day'], row['market'], row['code']
        if key in seen or key not in index:
            raise ValueError(f'duplicate or missing stock-day: {key}')
        seen.add(key)
        label = index[key]
        period = 'PRE' if row['day'] < '20261207' else 'POST'
        if label['oddlot_regime'] != period or label['disposition'] not in ('YES','NO'):
            raise ValueError(f'unresolved regime: {key}')
        # Neither frozen stream has board identity. A regime date cannot prove it.
        reason = 'DISPOSITION' if label['disposition']=='YES' else 'BOARD_UNKNOWN'
        yield dict(day=key[0], market=key[1], code=key[2], period=period, exclusion=reason)


def diagnose(rows):
    result = {}
    for side in SIDES:
        totals = {k:sum(int(r[side+'_'+k]) for r in rows)
                  for k in ('price','paired','equal','greater','1000x')}
        totals['less'] = totals['paired'] - totals['equal'] - totals['greater']
        result[side] = totals
    return result


def summarize(rows, audit):
    summary = {}
    for period in ('PRE','POST'):
        pairs = [(r,a) for r,a in zip(rows,audit,strict=True) if a['period']==period]
        sample = [r for r,a in pairs if a['exclusion']=='BOARD_UNKNOWN']
        tpex = [r for r in sample if r['market']=='TPEX' and int(r['raw'])>0 and r['shares']]
        summary[period] = dict(
            stock_days=len(pairs), disposition=len(pairs)-len(sample), board_unknown=len(sample),
            eligible=0, missing_sessions=5, missing_symbols={'TWSE':5,'TPEX':5},
            diagnostic=diagnose(sample),
            by_market={m:diagnose([r for r in sample if r['market']==m]) for m in ('TWSE','TPEX')},
            official=dict(TWSE='NOT_APPLICABLE', TPEX_diagnostic=dict(
                comparable=len(tpex), matches=sum(int(r['shares'])==1000*int(r['raw']) for r in tpex))),
            fields={f:dict(unit='UNKNOWN',verdict='UNKNOWN',independent_lines=0,
                           stock_day_consistency=None, mismatches=None) for f in FIELDS})
    return summary


def report(summary):
    lines = ['# G1 · 未通過 · DISCOVERY', '',
             '雙證據與 ≥99% 股票日一致率均無合格分母。11 欄各期 VERIFIED 0/11。',
             '各期尚缺 5 個合格交易日、上市與上櫃各 5 檔。逐筆、五檔均缺板別，二至五檔缺獨立量源。',
             'TWSE 含零股及盤後定價，官方量對照不適用。TPEx 零股口徑未證實。',
             '', '|期間|股票日|處置排除|板別不明|合格|買一等量／減量|賣一等量／減量|',
             '|---|---:|---:|---:|---:|---:|---:|']
    for period, stats in summary.items():
        rates = [fraction(s['equal'],s['paired']) for s in stats['diagnostic'].values()]
        lines.append(f"|{period}|{stats['stock_days']}|{stats['disposition']}|"
                     f"{stats['board_unknown']}|{stats['eligible']}|{'|'.join(rates)}|")
    lines += ['', '等量率僅列處置排除後的隔離事件。合格股票日一致率 NA。']
    return '\n'.join(lines)+'\n'


def main(out):
    if out.exists():
        raise FileExistsError(out)
    sources = [HERE/'run.py', HERE/'README.md', G1.parent/'run.py', HERE.parent/'evidence.py',
               ROOT/'claude_handoff/2026-12-13_exp104_review_next.md']
    rows = verified(G1, 'stock_days.csv', sources)
    labels = verified(LABELS, 'eligibility.csv', sources)
    upstream = json.loads((LABELS/'run_manifest.json').read_text())
    key = str((G1/'stock_days.csv').relative_to(ROOT))
    if digest(G1/'stock_days.csv') != upstream['inputs'][key] or len(rows)!=270:
        raise ValueError('EXP-104 cohort mismatch')
    audit = list(screen(rows,labels))
    summary = summarize(rows,audit)
    out.mkdir()
    with (out/'exclusions.csv').open('x') as stream:
        writer = csv.DictWriter(stream,fieldnames=list(audit[0]),lineterminator='\n')
        writer.writeheader()
        writer.writerows(audit)
    write(out/'summary.json',dict(periods=summary,threshold=.99,required_lines=2,status='NOT_READY'))
    (out/'report.md').write_text(report(summary))
    write(out/'run_manifest.json',dict(evidence='DISCOVERY_ONLY',
          command='python3.11 -B -m cost_model_v01.book_units_v2.run NEW_DIR',
          inputs={str(p.relative_to(ROOT)):digest(p) for p in sources},
          outputs={p.name:digest(p) for p in sorted(out.iterdir())}))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
