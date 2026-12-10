"""Load the frozen intraday cost profile. All quantities are shares."""
import json
from pathlib import Path

from cost_model_v01.evidence import ROOT, digest
from cost_model_v01.model import CostModel, D

HERE = Path(__file__).resolve().parent


def load():
    receipt = json.loads((HERE / 'freeze.json').read_text())
    for name, expected in receipt['inputs'].items():
        if digest(ROOT / name) != expected:
            raise ValueError(f'frozen cost profile drift: {name}')
    config = json.loads((HERE / 'profile.json').read_text())
    if config['rounding'] != 'FLOOR_PER_ORDER':
        raise ValueError('unsupported rounding')
    return CostModel(D(config['buy_commission']), D(config['sell_commission']),
                     D(config['minimum_commission_twd']), D(config['day_trade_sell_tax']), config['version'])


MAIN = load()
