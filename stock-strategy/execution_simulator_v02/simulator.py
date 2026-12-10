"""Research fill mechanics on receipt-ordered events; sizes in normalized shares."""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from itertools import product
from math import isfinite

SCENARIOS = tuple(product((0,.5,1),(0,250,1000),(5,15,30)))


@dataclass(frozen=True)
class Fill:
    shares: int
    value: Decimal
    last: object
    status: str

    @property
    def price(self):
        return float(self.value/self.shares) if self.shares else None


class Tape:
    def __init__(self, events):
        self.events = sorted(events,key=lambda e:e[0])
        self.books = [(at,q) for at,q in self.events if q['event_type']=='FIVE_LEVEL']
        self.times = [at for at,_ in self.books]
        self.all_times = [at for at,_ in self.events]

    def book(self, at):
        i = bisect_right(self.times,at)-1
        if i<0 or at-self.times[i]>timedelta(seconds=3):
            return None
        return self.books[i][1]


def levels(q,side,scale):
    prices, sizes = q[side+'_prices'], q[side+'_volumes']
    if len(prices)!=len(sizes) or len(prices)>5 or not prices:
        raise ValueError('incomplete book')
    result = []
    for p,v in zip(map(float,prices),map(float,sizes)):
        if not isfinite(p+v) or min(p,v)<0 or not (v*scale).is_integer():
            raise ValueError('malformed book')
        if 0 < p < 99999 and v:
            result.append((p,int(v*scale)))
    if any((b[0]-a[0])*(1 if side=='sell' else -1)<=0 for a,b in zip(result,result[1:])):
        raise ValueError('unordered levels')
    return result


def execute(tape,side,at,limit,quantity,scenario,scale,*,ioc=False,cancel_at=None):
    fraction,delay,timeout = scenario
    if side not in ('BUY','SELL') or quantity<=0 or scale not in (1,1000):
        raise ValueError('invalid order')
    if quantity%1000:
        return Fill(0,0,at,'ODD_LOT_ROUTE_UNVERIFIED')
    sent = at+timedelta(milliseconds=delay)
    end = sent+timedelta(seconds=timeout)
    if cancel_at is not None:
        end=min(end,cancel_at)
        if sent>=end:
            return Fill(0,0,sent,'CANCELLED_BEFORE_SUBMIT')
    q = tape.book(sent)
    if q is None:
        return Fill(0,0,sent,'MISSING_BOOK')
    buy = side=='BUY'
    contra = levels(q,'sell' if buy else 'buy',scale)
    own = levels(q,'buy' if buy else 'sell',scale)
    if own and contra and (own[0][0]>contra[0][0] if buy else own[0][0]<contra[0][0]):
        return Fill(0,0,sent,'CROSSED_BOOK')
    filled,value,last = 0,Decimal(0),sent
    for price,size in contra:
        if not ioc and (price>limit if buy else price<limit):
            break
        n = min(size//1000*1000,quantity-filled)
        value += n*Decimal(str(price))
        filled += n
        if filled==quantity:
            return Fill(filled,value,last,'FULL')
    if ioc:
        return Fill(filled,value,last,'IOC_RESIDUAL')
    if not tape.all_times or tape.all_times[-1]<end:
        return Fill(filled,value,last,'TRUNCATED_WINDOW')
    seen_serials=set()
    ahead = fraction*dict(own).get(limit,0)
    if len(own)==5 and (limit<own[-1][0] if buy else limit>own[-1][0]):
        return Fill(filled,value,last,'QUEUE_OUTSIDE_DEPTH')
    start = bisect_right(tape.all_times,sent)
    for i in range(start,bisect_right(tape.all_times,end-timedelta(microseconds=1))):
        t,event=tape.events[i]
        if event['event_type']!='STOCK_TICK' or float(event['deal_price'])!=limit:
            continue
        # Repo signed-volume mapping: "1" buyer initiated, "0" seller initiated.
        if str(event['in_out_flag'])!=('0' if buy else '1'):
            continue
        serial=event.get('serial_no')
        if serial is not None and serial in seen_serials:
            continue
        seen_serials.add(serial)
        volume=int(event['deal_volume'])*scale
        if volume<=0:
            continue
        used=min(ahead,volume)
        ahead-=used
        n=min(quantity-filled,int(volume-used)//1000*1000)
        if n>0:
            filled+=n
            value+=n*Decimal(str(limit))
            last=t
        if filled==quantity:
            return Fill(filled,value,last,'FULL')
    return Fill(filled,value,end,'PARTIAL_TIMEOUT' if filled else 'TIMEOUT')


def residual_valuation(entry,quantity,buy_cost,proceeds,sell_cost,residual,lower_limit,model):
    """Conditional liquidation bound at a verified official lower limit; no fill implied."""
    if not residual or lower_limit is None:
        return None
    hypothetical=residual*lower_limit
    return round(proceeds + hypothetical - sell_cost -
                 float(model.fee('SELL',lower_limit,residual)['total']) - entry*quantity - buy_cost,2)
