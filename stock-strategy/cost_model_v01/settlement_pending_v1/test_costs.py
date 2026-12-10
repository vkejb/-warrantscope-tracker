import unittest
from yuanta_intraday_shadow_v01.direction_follow_backtest import _projected_net_pnl
from cost_model_v01.model import STRESS

class InterimTests(unittest.TestCase):
    def test_formal_minimum_and_rounding(self):
        self.assertEqual(_projected_net_pnl('LONG',100,100,1)[1:],(40,1,-41))
        self.assertEqual(_projected_net_pnl('LONG',100,100,1000)[-1],-322)
        self.assertEqual(STRESS.long_net(100,100,1000),-584)
