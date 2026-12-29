"""Run from stock-strategy with python -B -m data_exports.yuanta.export A|B|C."""
import argparse
import csv
import fcntl
import hashlib
import json
import math
import os
import queue
import re
import signal
import subprocess
import time
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CALENDAR = ROOT.parents[1] / 'shadow_daily_runner/runtime/trading_calendar.csv'
TZ = ZoneInfo('Asia/Taipei')
FIXED = '4916 2645 032137 083154 2330 2317 2454'.split()
BOOK = '032137 083154 4916 2645'.split()
HEADER = 'symbol date time open high low close volume'.split()
LEVELS = [f'{side}{n}_{field}' for side in ('bid','ask') for n in range(1,6)
          for field in ('price','vol')]
METHOD = dict(A='GetKLine', B='SubscribeFiveTickA', C='GetStkTickDetail')


class Stop(Exception):
    pass


class Disconnect(Stop):
    pass


def now():
    return datetime.now(TZ)


def stamp(dt):
    return dt.isoformat(timespec='milliseconds')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def save(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n',
                   encoding='utf8')
    tmp.replace(path)


def output(path, header, rows):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', newline='', encoding='utf8') as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    tmp.replace(path)


def symbols():
    p = ROOT / 'symbol_list.txt'
    extra = p.read_text(encoding='utf-8-sig').split() if p.exists() else []
    if any(not re.fullmatch('[0-9]{4,6}[A-Z]?', s) for s in extra):
        raise Stop('INVALID_SYMBOL')
    return list(dict.fromkeys(FIXED + extra))


def otc_codes(day):
    folder = CALENDAR.parent / ('raw/tpex_eod_'+day.replace('-',''))
    codes = set()
    for path in folder.glob('*.csv'):
        with path.open(encoding='cp950',errors='replace') as f:
            codes.update(row[0].strip().strip('="') for row in csv.reader(f) if row)
    return codes


def dates(dt, task):
    with CALENDAR.open() as f:
        days = [r['date'] for r in csv.DictReader(f)]
    today = dt.date().isoformat()
    if days != sorted(set(days)) or today > days[-1]:
        raise Stop('CALENDAR_INVALID_OR_EXPIRED')
    if task != 'A':
        if today not in days:
            raise Stop('NON_SESSION')
        return [today]
    result = [d for d in days if d < today or (d == today and dt.strftime('%H%M') >= '1335')]
    if len(result) < 20:
        raise Stop('SHORT_CALENDAR')
    return result[-20:]


def book_update(v):
    flag = str(int(v.IndexFlag))
    row = ['']*20
    if 0 <= int(flag) < 20:
        side, field = divmod(int(flag), 10)
        row[side*10 + (field%5)*2 + int(field<5)] = float(v.Value)
    elif flag in ('20','21','50'):
        side = getattr(v, 'IndexFlag_'+flag)
        for offset, prefix in ((0,'Buy'), (10,'Sell')):
            if flag != '50' and offset != (10 if flag == '21' else 0):
                continue
            prefix = prefix if flag == '50' else ''
            row[offset:offset+10] = [float(getattr(side, f'{prefix}{field}{i}'))
                                     for i in range(1,6) for field in ('Price','Vol')]
    return str(v.StkCode).strip(), flag, row


class Feed:
    def __init__(self, types):
        self.types = types
        self.api = types['Trader']()
        self.events = queue.Queue()
        self.fatal = None
        self.api.SetLogType(types['LogType'].NONE)
        self.api.OnResponse += self.receive

    def receive(self, mark, idx, name, handle, v):
        received = now()
        try:
            mark, idx, name = int(mark), int(idx), str(name).strip()
            if mark == 0:
                if idx == 1:
                    self.events.put(('connected', None, received))
                    return
                if idx in (2,3):
                    self.events.put(('offline', idx, received))
                    return
                if idx in (0,6) and not re.search('限制|鎖定|停權|頻率|limit|lock', str(v), re.I):
                    return
            elif mark == 1 and idx not in (3,4,5,6,7,9,10,11,12,13,14):
                if idx == 500017 and not name:
                    msg = str(v)
                    if re.search('限制|鎖定|停權|權限|頻率|limit|lock', msg, re.I):
                        self.fatal = 'RESTRICTED_500017'
                    elif re.search('查無|無資料|沒有資料|no data|無此商品', msg, re.I):
                        self.events.put(('GetKLine', None, received))
                    else:
                        self.fatal = 'UNKNOWN_RESPONSE_500017'
                    return
                if name == 'Login':
                    code = str(v.LoginStatus.MsgCode).strip()
                    if code not in ('0001','00001'):
                        self.fatal = 'LOGIN_' + (code if re.fullmatch('[0-9A-Za-z]{1,8}',code) else 'UNKNOWN')
                        return
                if name in ('Login','GetKLine','GetStkTickDetail'):
                    self.events.put((name, None if name == 'Login' else v, received))
                    return
                if name:
                    return
            elif mark == 2 and idx != 1 and name:
                if name == METHOD['B']:
                    self.events.put(('book', book_update(v), received))
                return
            self.fatal = f'SDK_{mark}_{idx}'
        except Exception:
            self.fatal = 'CALLBACK_ERROR'

    def check(self):
        if self.fatal:
            raise Stop(self.fatal)

    def wait(self, event, seconds=30):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            self.check()
            try:
                kind, data, received = self.events.get(timeout=.2)
            except queue.Empty:
                continue
            if kind == 'offline':
                raise Disconnect(f'DISCONNECT_{data}', stamp(received))
            if kind == event:
                return data, received
            if kind != 'connected':
                raise Stop('UNEXPECTED_RESPONSE')
        if event != 'book':
            raise Stop('TIMEOUT_'+event)
        return None, None

    def login(self):
        from yuanta_intraday_shadow_v01.yuanta_keychain import load_credentials
        creds = load_credentials()
        try:
            self.api.Open(self.types['Environment'].PROD)
            self.wait('connected', 20)
            self.account = creds['account']
            if not self.api.Login(creds['pfx'], creds['pfx_password'], self.account,
                                  creds['trading_password']):
                raise Stop('LOGIN_REJECTED')
            self.wait('Login')
        finally:
            creds.clear()

    def query(self, task, symbol, day, period=0):
        from YuantaOneAPI import KLineType, enumStkTickSelectType
        time.sleep(2)
        self.check()
        market = self.types['Market'].TWOTC if symbol in self.otc else self.types['Market'].TWSE
        if task == 'A':
            date = day.replace('-', '/')
            accepted = self.api.GetKLine(self.account, KLineType(period), market, symbol, date, date)
        else:
            accepted = self.api.GetStkTickDetail(self.account, market, symbol,
                                                  enumStkTickSelectType(0), '09:00:00','13:30:00')
        if accepted is False:
            raise Stop('QUERY_REJECTED')
        v, _ = self.wait(METHOD[task], 60)
        if v is None:
            return []
        if str(v.StockCode).strip() != symbol:
            raise Stop('SYMBOL_MISMATCH')
        return v.KLineList if task == 'A' else v.StickDetailList

    def subscribe(self, codes):
        t = self.types
        items = t['List'][t['FiveTickA']]()
        for code in codes:
            item = t['FiveTickA']()
            item.MarketType = t['Market'].TWSE
            item.StockCode = code
            items.Add(item)
        self.check()
        if self.api.SubscribeFiveTickA(self.account, items, t['Language'].UTF8) is False:
            raise Stop('SUBSCRIPTION_REJECTED')

    def close(self):
        self.api.Close()
        self.check()


def bars(values, s, day, daily=False):
    rows = {}
    for v in values:
        if v.TimeStamp.ToString('yyyy-MM-dd') != day:
            raise Stop('DATE_MISMATCH')
        key = v.TimeStamp.ToString('HH:mm')
        prices = [float(getattr(v,k+'Price')) for k in ('Open','High','Low','Close')]
        if not all(math.isfinite(p) for p in prices) or v.DealVol < 0:
            raise Stop('INVALID_BAR')
        row = [s, day, key, *prices, int(v.DealVol)]
        if key in rows and rows[key] != row:
            raise Stop('CONFLICTING_DUPLICATE')
        rows[key] = row
    return [rows[k] for k in sorted(rows)]


def compare(rows, daily):
    if len(daily) != 1:
        raise Stop('DAILY_MISSING')
    actual = [rows[0][3], max(r[4] for r in rows), min(r[5] for r in rows),
              rows[-1][6], sum(r[7] for r in rows)]
    diff = [a-b for a,b in zip(actual,daily[0][3:])]
    return dict(date=rows[0][1], price_tolerance=1e-6, volume_tolerance=0,
                delta_ohlcv=diff, passed=max(map(abs,diff[:4]))<=1e-6 and diff[4]==0)


def history(feed, m, folder):
    task = m['task']
    for s in m['symbols']:
        rows = []
        if m['rows'].get(s):
            with (folder/(s+'.csv')).open() as f:
                rows = list(csv.reader(f))[1:]
        for day in reversed(m['dates']):
            if day < m.get('query_floor','') or s+'/'+day in m['counts']:
                continue
            values = feed.query(task,s,day)
            if task == 'A':
                chunk = bars(values,s,day)
                header = HEADER
            else:
                header = 'symbol time price volume in_out_flag'.split()
                chunk = []
                for v in values:
                    if v.TimeStamp.ToString('yyyy-MM-dd') != day:
                        raise Stop('TICK_DATE_MISMATCH')
                    chunk.append([s,v.TimeStamp.ToString('HH:mm:ss.fff'),float(v.DealPrice),
                                  int(v.DealVol),int(v.InOutFlag)])
                chunk.sort(key=lambda r:r[1])
            key = s+'/'+day
            m['counts'][key] = len(chunk)
            if chunk:
                rows = chunk + rows
                output(folder/(s+'.csv'), header, rows)
                m['missing'].remove(key)
                m['rows'][s] = len(rows)
            if s == '4916' and day == m['dates'][-1]:
                if not chunk:
                    raise Stop('EMPTY_PILOT')
                if task == 'A':
                    daily = bars(feed.query(task,s,day,11),s,day)
                    m['check_4916'] = compare(chunk,daily)
                    if not m['check_4916']['passed']:
                        raise Stop('DAILY_MISMATCH')


def record(types, m, folder, start, end):
    header = ['symbol','recv_ts','exch_ts','flag','bid_ts','ask_ts',*LEVELS]
    gaps = m['gaps'] = []
    log = folder/'gaps.json'
    if log.exists():
        gaps.extend(json.loads(log.read_text()))
    m['window'] = [stamp(start), stamp(end)]
    m['coverage'] = 'PARTIAL'
    with ExitStack() as stack:
        handles, writers = {}, {}
        for s in BOOK:
            path = folder/(s+'.csv')
            if path.exists():
                with path.open(newline='') as f:
                    reader = csv.reader(f)
                    if next(reader) != header:
                        raise Stop('HEADER_CHANGED')
                    m['rows'][s] = sum(1 for _ in reader)
            f = handles[s] = stack.enter_context(path.open('a',newline='',encoding='utf8'))
            writers[s] = csv.writer(f)
            if f.tell() == 0:
                writers[s].writerow(header)
        flush = time.monotonic()+60
        retries = 0
        while now() < end:
            states = {}
            with closing(Feed(types)) as feed:
                feed.login()
                try:
                    feed.subscribe(BOOK)
                    ready = now()
                    m.setdefault('subscribed',stamp(ready))
                    if gaps and gaps[-1]['end'] is None:
                        gaps[-1]['end'] = stamp(ready)
                        save(log,gaps)
                    while now() < end or not feed.events.empty():
                        data, ts = feed.wait('book', .5)
                        if data and ts >= end:
                            break
                        if data and ts >= start:
                            s, flag, update = data
                            if s not in writers:
                                raise Stop('UNKNOWN_BOOK')
                            state = states.setdefault(s,['']*22)
                            for i, value in enumerate(update):
                                if value != '':
                                    state[i//10] = stamp(ts)
                                    state[2+i] = value
                            writers[s].writerow([s,stamp(ts),'',flag,*state])
                            m['rows'][s] += 1
                        if time.monotonic() >= flush:
                            for f in handles.values():
                                f.flush()
                            flush = time.monotonic()+60
                    break
                except Disconnect as exc:
                    gaps.append(dict(start=exc.args[1],end=None,code=exc.args[0]))
                    save(log,gaps)
                    retries += 1
                    if retries > 3:
                        raise
            time.sleep(min(10*retries,max(0,(end-now()).total_seconds())))
        if not gaps and m.get('subscribed','Z') <= stamp(start) and all(m['rows'].values()):
            m['coverage'] = 'WINDOW_OBSERVED_UNVERIFIED'


def run(task):
    dt = now()
    tag = dt.strftime('%Y%m%d')
    days = dates(dt,task)
    start = dt.replace(hour=8,minute=55,second=0,microsecond=0)
    end = start.replace(hour=13,minute=35)
    if task == 'B' and dt >= end:
        raise Stop('SESSION_CLOSED')
    codes = BOOK if task=='B' else symbols()
    folder = ROOT / dict(A='kline_1m',B='fivetick/'+tag,C='tick_detail/'+tag)[task]
    folder.mkdir(parents=True,exist_ok=True)
    path = ROOT/f'manifest_{tag}.json'
    manifest = json.loads(path.read_text()) if path.exists() else {}
    m = dict(task=task, started=stamp(dt), timezone='Asia/Taipei', symbols=codes,
             dates=days, method=METHOD[task], rows=dict.fromkeys(codes,0),counts={},
             missing=[s+'/'+d for s in codes for d in days], sha256={},
             volume_unit='張' if task=='C' else 'SDK native (unit unverified)',
             git_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
             source_sha256=digest(Path(__file__)),status='RUNNING')
    if task=='A':
        m['query_floor'] = (dt.date()-timedelta(days=19)).isoformat()
        m['excluded_dates'] = [d for d in days if d < m['query_floor']]
        m['volume_unit'] = '張 (inferred for equities from TWSE scale, warrants unverified)'
    previous = manifest.get(task,{})
    if task!='B':
        for s in codes:
            file = folder/(s+'.csv')
            if not file.exists():
                continue
            rel = str(file.relative_to(ROOT))
            if (task!='A' or previous.get('dates')!=days or
                    previous.get('sha256',{}).get(rel)!=digest(file) or
                    not previous.get('check_4916',{}).get('passed')):
                raise Stop('ARCHIVE_PREVIOUS_EXPORT_FIRST')
            m['rows'][s] = previous['rows'][s]
            m['check_4916'] = previous['check_4916']
            for k,n in previous['counts'].items():
                if k.startswith(s+'/'):
                    m['counts'][k] = n
                    if n:
                        m['missing'].remove(k)
        if previous:
            m['prior_runs'] = previous.get('prior_runs',[]) + [
                {key:previous.get(key) for key in ('started','exported','git_commit','status','sha256')}]
            save(ROOT/('manifest_'+tag+'_'+task+'_'+dt.strftime('%H%M%S')+'.json'),previous)
    manifest[task] = m
    save(path,manifest)
    try:
        from yuanta_intraday_shadow_v01.main import _load_api, DEFAULT_VENDOR_DIR
        types = _load_api(DEFAULT_VENDOR_DIR)
        if task=='B':
            while (start-now()).total_seconds()>30:
                time.sleep(1)
            record(types,m,folder,start,end)
        else:
            with closing(Feed(types)) as feed:
                feed.login()
                feed.otc = otc_codes(days[-1])
                m['TWOTC'] = sorted(feed.otc.intersection(codes))
                history(feed,m,folder)
        m['status'] = 'FINISHED'
    except (Exception, KeyboardInterrupt) as exc:
        m['status'] = exc.args[0] if isinstance(exc,Stop) else type(exc).__name__
    finally:
        if task=='A':
            m['abnormal_counts'] = {k:v for k,v in m['counts'].items() if v!=270}
            m['count_note'] = 'Expected ~270. Nonstandard counts require review. No padding.'
        if task=='B':
            m['missing'] = [s+'/'+days[0] for s,n in m['rows'].items() if not n]
            m['counts'] = {s+'/'+days[0]:n for s,n in m['rows'].items()}
            m.setdefault('coverage','PARTIAL')
        for file in [folder/(s+'.csv') for s in codes]+[folder/'gaps.json']:
            if file.exists():
                m['sha256'][str(file.relative_to(ROOT))] = digest(file)
        m['exported'] = stamp(now())
        save(path,manifest)
        print(m['status'],m['rows'],len(m['missing']))
    return int(m['status']!='FINISHED' or bool(m['missing']))


def interrupt(*args):
    raise KeyboardInterrupt


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('task', choices=METHOD)
    os.umask(0o077)
    signal.signal(signal.SIGTERM,interrupt)
    with (ROOT/'.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            raise SystemExit(run(parser.parse_args().task))
        except Exception as exc:
            print(exc.args[0] if isinstance(exc,Stop) else type(exc).__name__)
            raise SystemExit(1)
