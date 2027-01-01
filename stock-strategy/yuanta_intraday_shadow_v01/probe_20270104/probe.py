"""Isolated, serialized callbacks. No login, credentials, orders, or collector mutations."""
from collections import Counter
from datetime import timedelta
import json
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Taipei')
FLAGS = (17, 19, 10)
DAY = '20270104'
LIMIT = 65536


def requests(keys):
    from System.Collections.Generic import List
    from YuantaOneAPI import Watchlist, Quote, enumMarketType, enumQuoteIndexType
    from System import Enum
    subs, quotes = List[Watchlist](), List[Quote]()
    for venue, stock in keys:
        q = Quote()
        q.StockCode = stock
        q.MarketType = getattr(enumMarketType, venue)
        quotes.Add(q)
        for flag in FLAGS:
            r = Watchlist()
            r.MarketType, r.StockCode = q.MarketType, stock
            r.IndexFlag = Enum.Parse(enumQuoteIndexType, str(flag))
            subs.Add(r)
    return subs, quotes


def qty(value):
    if type(value) not in (float, int) or not 0 <= value < 2**53 or value != int(value):
        raise ValueError('invalid quantity')
    return int(value)


class QuoteHost:
    """Only pre-bound isolated quote operations. No login or order surface."""
    requests = staticmethod(requests)

    def __init__(self, subscribe_watchlist, unsubscribe_watchlist, get_watchlist_all):
        self.subscribe = subscribe_watchlist
        self.unsubscribe = unsubscribe_watchlist
        self.query = get_watchlist_all


class Probe:
    """Host supplies only scope-limited quote calls and current main-stream health."""
    def __init__(self, sample, host):
        self.host = host
        self.stats = {(s['venue'], s['symbol']): Counter() for s in sample}
        if len(self.stats) != 20 or Counter(v for v,k in self.stats) != {'TWSE':10,'TWOTC':10}:
            raise ValueError('sample mismatch')
        self.latest, self.depth = {}, {}
        for c in self.stats.values():
            c.update({'invalid':0, '17':0, '19':0, '10':0, 'snapshots':0})
        self.flags = Counter()
        self.status = 'BLOCKED_LIVE'
        self.started = self.ended = self.sent = None
        self.pending = False
        self.subs = None

    def start(self, now, proof):
        if self.started is not None or self.status != 'BLOCKED_LIVE':
            raise ValueError('single use')
        if now.tzinfo is None:
            return False
        now = now.astimezone(TZ)
        if (now.strftime('%Y%m%d') != DAY or not '09:05' <= now.strftime('%H:%M') < '13:15'
                or proof.get('day') != DAY or proof.get('seal') != '20261231'
                or any(proof.get(k) is not True for k in
                       ('coexistence','isolated','main_healthy','sample_covered','rate_reserved'))
                or type(proof.get('main_symbols')) is not int or proof['main_symbols'] < 20
                or type(proof.get('connection_used')) is not int
                or type(proof.get('account_used')) is not int
                or not 3*proof['main_symbols'] <= proof['connection_used'] <= 1940
                or not proof['connection_used'] <= proof['account_used'] <= 2940):
            return False
        self.subs, self.quotes = self.host.requests(list(self.stats))
        self.last_health = self.started = now
        self.status = 'ACTIVE'
        try:
            if self.host.subscribe(self.subs) is False:
                self.stop(now,'REJECTED')
        except Exception:
            self.stop(now,'SUBSCRIPTION_ERROR')
        return self.status == 'ACTIVE'

    def stop(self, now, reason):
        if self.status != 'ACTIVE':
            return
        self.status, self.ended = reason, now
        try:
            if self.host.unsubscribe(self.subs) is False:
                self.status = 'CLEANUP_FAILED'
        except Exception:
            self.status = 'CLEANUP_FAILED'
        self.latest.clear()
        self.depth.clear()

    def pulse(self, now, *, gap, reconnects, coverage_ok):
        if self.status != 'ACTIVE':
            return
        elapsed = (now-self.last_health).total_seconds()
        self.last_health = now
        if gap is not False or reconnects != 0 or coverage_ok is not True or not 0 <= elapsed <= 2:
            self.stop(now, 'ABORT_MAIN_HEALTH')
        elif now >= self.started + timedelta(minutes=5):
            self.stop(now, 'FINISHED')
        elif self.sent is None or now-self.sent >= timedelta(seconds=5):
            if self.pending:
                self.stop(now, 'SNAPSHOT_TIMEOUT')
                return
            self.sent, self.pending = now, True
            try:
                if self.host.query(self.quotes) is not True:
                    self.stop(now, 'QUERY_REJECTED')
            except Exception:
                self.stop(now, 'QUERY_ERROR')

    def healthy(self, now):
        if self.status == 'ACTIVE' and (now-self.last_health).total_seconds() > 2:
            self.stop(now,'ABORT_MAIN_HEALTH')
        return self.status == 'ACTIVE'

    def receive(self, now, obj):
        if not self.healthy(now):
            return
        try:
            key = str(obj.MarketType), str(obj.StkCode)
            if key not in self.stats:
                return
            flag = int(obj.IndexFlag)
            self.flags[str(flag)] += 1
            if flag not in FLAGS:
                return
            try:
                n = qty(obj.Value)
                if now < self.started or ((key,flag) in self.latest and now < self.latest[key,flag][0]):
                    raise ValueError
            except (ValueError, TypeError, AttributeError):
                self.stats[key]['invalid'] += 1
                return
            self.latest[key,flag] = now,n
            self.stats[key][str(flag)] += 1
        except Exception:
            self.stop(now,'CALLBACK_ERROR')

    def book(self, now, key, buy, sell):
        if not self.healthy(now) or key not in self.stats:
            return
        try:
            if len(buy) != 5 or len(sell) != 5:
                raise ValueError
            self.depth[key] = now, sum(map(qty,buy)), sum(map(qty,sell))
        except Exception:
            self.stop(now,'INVALID_BOOK')

    def snapshot(self, now, result):
        if not self.healthy(now):
            return
        if not self.pending or not self.sent <= now <= self.sent+timedelta(seconds=1):
            self.stop(now,'UNPAIRED_QUERY')
            return
        self.pending = False
        seen = set()
        try:
            for item in result.QueryWatchList:
                key = str(item.MarketNo),str(item.StkCode)
                if key not in self.stats or key in seen:
                    raise ValueError
                seen.add(key)
                row = self.stats[key]
                row['snapshots'] += 1
                for i,(flag,value) in enumerate(((17,item.OrderBuyQty),(19,item.OrderSellQty)),1):
                    tag = str(flag)
                    n = qty(value)
                    latest = self.latest.get((key,flag))
                    if not latest or not 0 <= (now-latest[0]).total_seconds() <= 1:
                        continue
                    row[tag+'_paired'] += 1
                    if n != latest[1]:
                        continue
                    row[tag+'_equal'] += 1
                    book = self.depth.get(key)
                    if not book or not 0 <= (now-book[0]).total_seconds() <= 1:
                        continue
                    row[tag+'_depth_pairs'] += 1
                    for scale in (1,1000):
                        row[f'{tag}_ge_depth_x{scale}'] += int(n >= book[i]*scale)
                    row[tag+'_x1000_ge_depth'] += int(n*1000 >= book[i])
        except Exception:
            self.stop(now,'INVALID_SNAPSHOT')

    def save(self, path):
        if self.status == 'ACTIVE':
            raise ValueError('still collecting')
        seconds = max(0,(self.ended-self.started).total_seconds()) if self.ended else 0
        rows = [dict(venue=v, symbol=k, counts=dict(c),
                     hz={str(f):c[str(f)]/seconds if seconds else None for f in FLAGS})
                for (v,k),c in self.stats.items()]
        complete = self.status == 'FINISHED'
        arrival = {str(f):sum(c[str(f)]>0 for c in self.stats.values()) if complete else None
                   for f in FLAGS}
        payload = json.dumps(dict(status=self.status, seconds=seconds, flags=dict(self.flags),
                                  symbols_with_valid_values=arrival,
                                  symbols=rows, absolute_units='UNKNOWN', tier0='NOT_READY'),
                             allow_nan=False,sort_keys=True).encode()
        if len(payload)>LIMIT:
            raise ValueError('summary limit')
        with path.open('xb') as f:
            f.write(payload)
