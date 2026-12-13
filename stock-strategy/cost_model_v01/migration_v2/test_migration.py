from unittest import TestCase

from cost_model_v01.confirmed_v1.profile import MAIN
from cost_model_v01.migration import inventory
from cost_model_v01.model import STRESS
from cost_model_v01.orders import configured, round_trip
from external_watchlist_decision_v02.backtest import CostModel
from yuanta_live_runtime_v01.strategy import LiveDirectionEngine
from paper_shadow_v01.runner import _projected_net_pnl as paper_net
from .probe import sample


class MigrationTests(TestCase):
    def test_tracked_sources(self):
        self.assertEqual(inventory(), {})

    def test_order_rounding(self):
        for model in (MAIN, STRESS):
            self.assertIs(configured(model.buy_rate, model.minimum, model.sell_tax), model)
            for qty in (1, 1000, 4000):
                for side, entry, exit_price in [('LONG',100,101), ('SHORT',101,100)]:
                    net = round_trip(side, entry, exit_price, qty, model)[3]
                    self.assertEqual(net, model.long_net(100,101,qty))
                    costs = CostModel(float(model.buy_rate), float(model.sell_tax), shares=qty)
                    self.assertAlmostEqual(costs.cost_return(side,entry,exit_price),
                                           (qty-net)/(100*qty))

    def test_formal_paper_preserved(self):
        for entry, exit_price, qty in [(100,101,1000),(46.5,45.75,4000),(10,11,1000)]:
            self.assertEqual(paper_net('LONG', entry, exit_price, qty)[3],
                             LiveDirectionEngine._projected_net('LONG',entry,exit_price,qty))
        self.assertEqual(paper_net('LONG',100,101,1000)[3],675)
        self.assertEqual(sample()['direction_net'],678)
