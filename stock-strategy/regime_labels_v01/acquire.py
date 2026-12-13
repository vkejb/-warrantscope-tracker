"""Public retrospective exchange extracts only. No broker or account inputs."""
import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cash_short_intraday_research_v01.evidence_followup_v01.eligibility_audit import FLAG, interval, roc_day
from cost_model_v01.evidence import ROOT, digest

RUNS = ROOT / 'yuanta_intraday_shadow_v01/runtime/runs'
TW = 'https://www.twse.com.tw'
OTC = 'https://www.tpex.org.tw/www/zh-tw'


def universe():
    days, hashes = {}, {}
    for file in sorted(RUNS.glob('2026*T*/watchlist.json')):
        day = file.parent.name[:8]
        if day == '20261023' or not '20260922' <= day <= '20261211':
            continue
        watch = json.loads(file.read_text())
        stocks = sorted((s['market'], s['stock_id']) for s in watch['stocks'])
        if len(set(stocks)) != 30 or days.setdefault(day, stocks) != stocks:
            raise ValueError(f'conflicting Top30 {day}')
        hashes[str(file.relative_to(ROOT))] = digest(file)
    return days, hashes


def fetch(url):
    raw = subprocess.check_output(['curl','-fsS','--retry','2','--max-time','30',url])
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def trading(item):
    day, stocks = item
    formatted = f'{day[:4]}/{day[4:6]}/{day[6:]}'
    result = {}
    for market, url in [('TWSE', TW+'/exchangeReport/TWTB4U?date='+day+'&response=json'),
                        ('TPEX', OTC+'/intraday/stat?date='+formatted+'&type=Daily&response=json')]:
        data, sha = fetch(url)
        table = data['tables'][1]
        if data['date'] != day or [''.join(field.split()) for field in table['fields'][:3]] != ['證券代號','證券名稱',FLAG] or not table['data']:
            raise ValueError(url)
        flags = {r[0].strip():r[2].strip() for r in table['data']}
        if len(flags) != len(table['data']):
            raise ValueError('duplicate security')
        result[market] = dict(url=url, sha256=sha, flags={
            code:flags.get(code) for m,code in stocks if m == market})
    return day, result


def dispositions(market, symbols):
    if market == 'TWSE':
        url = TW+'/rwd/zh/announcement/punish?response=json&startDate=20260810&endDate=20261211'
    else:
        url = OTC+'/bulletin/disposal?startDate=2026/08/10&endDate=2026/12/11&response=json'
    data, sha = fetch(url)
    table = data if market == 'TWSE' else data['tables'][0]
    title = table.get('title2') or table['title']
    if '115/08/10' not in title or '115/12/11' not in title or not table['data']:
        raise ValueError(url)
    events = []
    for values in table['data']:
        row = dict(zip(table['fields'], values))
        code = row['證券代號'].strip()
        if (market,code) in symbols:
            start,end = interval(row.get('處置起迄時間') or row.get('處置起訖時間'))
            notice = roc_day(row['公布日期'])
            if not notice or not start or not end or start > end:
                raise ValueError((code, start, end))
            events.append([code,notice,start,end])
    return dict(url=url,sha256=sha,events=sorted(events),count=len(table['data']))


if __name__ == '__main__':
    days, files = universe()
    symbols = {s for stocks in days.values() for s in stocks}
    disposal = {m:dispositions(m,symbols) for m in ('TWSE','TPEX')}
    with ThreadPoolExecutor(max_workers=2) as pool:
        daily = dict(pool.map(trading, days.items()))
    with Path(sys.argv[1]).open('x') as out:
        json.dump(dict(disposal=disposal, daily=daily, watches=files),out,sort_keys=True,indent=1)
        out.write('\n')
