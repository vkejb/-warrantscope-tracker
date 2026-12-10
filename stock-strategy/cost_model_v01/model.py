"""EXP-103. All amounts TWD. Per-execution aggregate must represent one order."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR


D = Decimal
POSTED = D('0.001425')
DAY_TAX = D('0.0015')
ORDINARY_TAX = D('0.003')


def amount(x):
    n = D(str(x))
    if not n.is_finite() or n < 0:
        raise ValueError('invalid amount')
    return n


def whole(x):
    return x.to_integral_value(rounding=ROUND_FLOOR)


@dataclass(frozen=True)
class CostModel:
    buy_rate: Decimal
    sell_rate: Decimal
    minimum: Decimal
    sell_tax: Decimal
    track: str

    def __post_init__(self):
        if (any(not x.is_finite() or not 0 <= x < 1 for x in (self.buy_rate,self.sell_rate,self.sell_tax))
                or not self.minimum.is_finite() or self.minimum < 0 or self.minimum!=whole(self.minimum)):
            raise ValueError('invalid cost profile')

    def fee(self, side, price, shares):
        if side not in ('BUY', 'SELL') or type(shares) is not int or shares <= 0 or amount(price) <= 0:
            raise ValueError('invalid execution')
        gross = amount(price) * shares
        commission = max(self.minimum, whole(gross * (self.buy_rate if side == 'BUY' else self.sell_rate)))
        tax = whole(gross * self.sell_tax) if side == 'SELL' else D(0)
        return dict(commission=commission, tax=tax, total=commission + tax)

    def long_net(self, entry, exit_price, shares):
        return ((amount(exit_price) - amount(entry)) * shares -
                self.fee('BUY', entry, shares)['total'] - self.fee('SELL', exit_price, shares)['total'])


STRESS = CostModel(POSTED, POSTED, D(20), ORDINARY_TAX, 'STRESS_SCENARIO')


def calibrate(rows):
    """Fit one minimum and side-specific rates to deidentified one-order aggregates."""
    fields = {'side', 'turnover', 'commission', 'tax'}
    if any(set(r) != fields or r['side'] not in ('BUY', 'SELL') for r in rows):
        raise ValueError('only side, turnover, commission and tax accepted')
    if len({amount(r['turnover']) for r in rows}) < 10:
        raise ValueError('MISSING_DATA: ten distinct amounts')
    rates = {}
    minima = set()
    for side in ('BUY', 'SELL'):
        samples = sorted((amount(r['turnover']), amount(r['commission'])) for r in rows if r['side'] == side)
        if not samples or samples[0][0] == 0:
            raise ValueError('missing side or zero turnover')
        minimum = min(f for _, f in samples)
        capped = {v for v, f in samples if f == minimum}
        uncapped = [(v, f) for v, f in samples if f > minimum]
        if len(capped) < 2 or len(set(v for v, _ in uncapped)) < 2:
            raise ValueError('minimum/rate unidentified')
        low = max(f/v for v, f in uncapped)
        high = min((f+1)/v for v, f in uncapped)
        if low >= high:
            raise ValueError('no common rounded rate')
        rates[side] = (low + high) / 2
        if max(capped) * rates[side] >= minimum + 1:
            raise ValueError('minimum inconsistent')
        minima.add(minimum)
    if len(minima) != 1:
        raise ValueError('minimum inconsistent across sides')
    model = CostModel(rates['BUY'], rates['SELL'], minima.pop(), DAY_TAX, 'SETTLEMENT_FIT')
    for r in rows:
        fee = model.fee(r['side'], r['turnover'], 1)
        if fee['commission'] != amount(r['commission']) or fee['tax'] != amount(r['tax']):
            raise ValueError('settlement mismatch')
    return model
