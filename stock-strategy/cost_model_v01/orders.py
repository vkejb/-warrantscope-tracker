"""Adapters for research inputs. Monetary rounding lives in CostModel.fee."""
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from .confirmed_v1.profile import MAIN
from .model import CostModel, STRESS


@lru_cache(maxsize=32)
def configured(rate, minimum, tax):
    try:
        rate, minimum, tax = (Decimal(str(x)) for x in (rate, minimum, tax))
    except InvalidOperation as exc:
        raise ValueError('invalid cost parameters') from exc
    if not all(x.is_finite() for x in (rate, minimum, tax)):
        raise ValueError('non-finite cost parameters')
    for model in (MAIN, STRESS):
        if (rate, minimum, tax) == (model.buy_rate, model.minimum, model.sell_tax):
            return model
    return CostModel(rate, rate, minimum, tax, 'RESEARCH_SCENARIO')


def cash_model(config):
    return configured(config.get('commission_rate', MAIN.buy_rate),
                      config.get('minimum_commission', MAIN.minimum),
                      config.get('sell_tax_rate', MAIN.sell_tax))


def order_fee(model, side, notional):
    # A VWAP reconstructed from floats can leave sub-micro-TWD noise.
    value = Decimal(str(notional)).quantize(Decimal('0.000001'))
    if value == 0:
        return dict(commission=0, tax=0, total=0)
    return model.fee(side, value, 1)


def round_trip(side, entry, exit_price, shares, model=MAIN):
    if type(shares) is not int or shares <= 0:
        raise ValueError('positive whole shares required')
    if side not in ('LONG', 'SHORT'):
        raise ValueError(side)
    buy, sell = (entry, exit_price) if side == 'LONG' else (exit_price, entry)
    buy_value = Decimal(str(buy)) * shares
    sell_value = Decimal(str(sell)) * shares
    buy_cost = order_fee(model, 'BUY', buy_value)
    sell_cost = order_fee(model, 'SELL', sell_value)
    commission = int(buy_cost['commission'] + sell_cost['commission'])
    tax = int(sell_cost['tax'])
    gross = round(float(sell_value - buy_value), 2)
    return gross, commission, tax, round(gross - commission - tax, 2)
