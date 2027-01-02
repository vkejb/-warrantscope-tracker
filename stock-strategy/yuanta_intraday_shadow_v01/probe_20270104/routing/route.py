"""Optional observation tap. Only the private consumer calls bound quote methods."""
import csv
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from queue import Full, Queue, Empty
from threading import Event
from types import SimpleNamespace as Record

from ..probe import DAY, FLAGS, Probe, QuoteHost, TZ

SUB = (2, 3523888651, 'SubscribeWatchlist')
SNAP = (1, 500016, 'GetWatchListAll')
SAMPLE = Path(__file__).resolve().parents[1]/'results/trades.csv'
SAMPLE_SHA = 'f9ef9d39734d66c2ad63279c16d30f9917128cdce3582ed04a2625d400c85d11'


def frozen_sample():
    raw = SAMPLE.read_bytes()
    if sha256(raw).hexdigest() != SAMPLE_SHA:
        raise ValueError('frozen sample changed')
    return list(csv.DictReader(raw.decode().splitlines()))


def preflight(now, proof):
    """A missing or late observation never becomes a negative delivery finding."""
    if now.tzinfo is None:
        raise ValueError('timezone required')
    local = now.astimezone(TZ)
    missing = []
    valid_day = local.strftime('%Y%m%d') == DAY and proof.get('day') == DAY
    if not valid_day:
        missing.append('SESSION_DATE')
    for key in ('coexistence', 'isolated', 'exclusive_callbacks', 'rate_reserved',
                'main_healthy', 'sample_covered'):
        if proof.get(key) is not True:
            missing.append(key)
    if proof.get('seal') != '20261231':
        missing.append('seal')
    remaining = {}
    for scope, limit in [('connection',2000), ('account',3000)]:
        used = proof.get(scope+'_used')
        free = limit-used if valid_day and type(used) is int and 0 <= used <= limit else None
        remaining[scope] = free
        if free is None or free < 60:
            missing.append(scope+'_capacity')
    n = proof.get('main_symbols')
    if (type(n) is not int or n < 20 or None in remaining.values()
            or not 3*n <= proof['connection_used'] <= proof['account_used']):
        missing.append('usage_consistency')
    cutoff = local.replace(hour=8, minute=50, second=0, microsecond=0)
    measured = proof.get('measured_at')
    if not (isinstance(measured,datetime) and measured.tzinfo and
            measured.astimezone(TZ).date() == local.date() and measured <= local and measured < cutoff):
        missing.append('timely_measurement')
    status = 'READY' if not missing else ('DEFER_NEXT_SESSION' if local >= cutoff else 'BLOCKED_LIVE')
    return dict(status=status, missing=missing, remaining=remaining)


class Route:
    """One existing connection generation, one exclusive query channel. Never redispatch."""
    def __init__(self, host: QuoteHost, generation, *, clock=lambda: datetime.now(TZ)):
        self.probe = Probe(frozen_sample(), host)
        self.clock = clock
        self.generation = generation
        self.queue = Queue(maxsize=512)
        self.halt = Event()
        self.reason = None
        self.gate = None

    def start(self, proof):
        # Run on the isolated consumer, never on collector dispatch.
        if self.gate is not None:
            raise RuntimeError('single use')
        now = self.clock()
        self.gate = preflight(now, proof)
        if self.gate['status'] != 'READY' or self.halt.is_set():
            return False
        try:
            return self.probe.start(now, proof)
        except Exception:
            self.abort('START_ERROR')
            return False

    def abort(self, reason='HOST_STOP'):
        if not self.halt.is_set():
            self.reason = reason
            self.halt.set()

    def _enqueue(self, method, now, *args):
        try:
            self.queue.put_nowait((method,now,args))
        except Full:
            self.abort('OVERFLOW')

    def pulse(self, generation, *, gap, reconnects, coverage_ok):
        if (generation != self.generation or gap is not False or type(reconnects) is not int
                or reconnects != 0 or coverage_ok is not True):
            self.abort('ABORT_MAIN_HEALTH')
        elif not self.halt.is_set() and self.probe.status == 'ACTIVE':
            self._enqueue('pulse',self.clock())

    def book(self, generation, key, buy, sell):
        if generation == self.generation and self.probe.status == 'ACTIVE' and not self.halt.is_set():
            try:
                if key in self.probe.stats:
                    self._enqueue('book',self.clock(),key,tuple(buy),tuple(sell))
            except Exception:
                self.abort('INVALID_BOOK')

    def on_response(self, generation, mark, index, name, _handle, value):
        """Mirror after normal dispatch. Never retain SDK payloads or consume main events."""
        if generation != self.generation or self.halt.is_set() or self.probe.status != 'ACTIVE':
            return
        try:
            now = self.clock()
            tag = int(mark), int(index), str(name)
            if tag == SUB:
                key = str(value.MarketType), str(value.StkCode)
                if key in self.probe.stats and int(value.IndexFlag) in FLAGS:
                    self._enqueue('receive',now,Record(MarketType=key[0],StkCode=key[1],
                                  IndexFlag=int(value.IndexFlag),Value=value.Value))
            elif tag == SNAP:
                if not self.probe.pending:
                    self.abort('QUERY_COLLISION')
                    return
                rows = []
                seen = set()
                for x in value.QueryWatchList:
                    key = str(x.MarketNo), str(x.StkCode)
                    if key not in self.probe.stats or key in seen:
                        self.abort('QUERY_COLLISION')
                        return
                    seen.add(key)
                    rows.append(Record(MarketNo=key[0],StkCode=key[1],
                                       OrderBuyQty=x.OrderBuyQty,OrderSellQty=x.OrderSellQty))
                if seen != self.probe.stats.keys():
                    self.abort('INCOMPLETE_QUERY')
                    return
                self._enqueue('snapshot',now,Record(QueryWatchList=rows))
            elif (tag[2] in (SUB[2], SNAP[2]) or (tag[0] == 0 and tag[1] in (2,3,5))
                  or (tag[0] in (1,2) and not name) or (tag[0] == 2 and tag[1] == 1)):
                self.abort('SDK_ERROR')
        except Exception:
            self.abort('ROUTING_ERROR')

    def step(self, timeout=0):
        """One consumer only. A lost heartbeat must stop even on an idle feed."""
        p = self.probe
        if p.status != 'ACTIVE':
            return
        try:
            event = None if self.halt.is_set() else self.queue.get(timeout=timeout)
        except Empty:
            event = None
        now = self.clock()
        if self.halt.is_set():
            p.stop(now,self.reason)
        elif p.healthy(now) and event:
            method, stamp, args = event
            if method == 'pulse':
                p.pulse(stamp,gap=False,reconnects=0,coverage_ok=True)
            else:
                getattr(p,method)(stamp,*args)

    def serve(self, proof):
        """Run only in a dedicated worker. Owner supplies the callback and pulse taps."""
        try:
            if self.start(proof):
                while self.probe.status == 'ACTIVE':
                    self.step(0.05)
        finally:
            self.probe.stop(self.clock(),'WORKER_STOP')
            while not self.queue.empty():
                self.queue.get_nowait()
