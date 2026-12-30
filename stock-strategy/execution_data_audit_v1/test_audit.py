import unittest

import numpy as np
import pandas as pd
from audit import O, snapshot
from local import cost, valid


class Audit(unittest.TestCase):
    def test_qty(self):
        b = np.array(
            [
                [1, t, 50, 55, 5, 5, 3, qty]
                for t, qty in [(0, 4), (1, 2), (2, 2), (5001, 4)]
            ]
        )
        self.assertTrue(snapshot(b, 0, 3, 4)["partial_only"])
        self.assertEqual(snapshot(b, 1, 3, 4)["fill"], 5001)
        self.assertIsNone(snapshot(b, 5400000, 2, 1)["fill"])
        b[:, 2] = 0
        self.assertFalse(valid(b).any())

    def test_depth(self):
        g = pd.read_csv(O / "depth.csv")
        v = g[g.after_close & g.price_ok & g.positive]
        self.assertEqual(len(v), 1753)
        self.assertTrue(v.equal.all())
        self.assertEqual(v.date.nunique(), 41)

    def test_cost(self):
        self.assertEqual(cost(100000, 100000), 320)
        self.assertEqual(cost(10000, 10000, False), 70)

    def test_cases(self):
        x = pd.read_csv(O / "cases.csv")
        self.assertEqual(len(x), 9)
        self.assertEqual(x[x.delay == 0].max_qty.tolist(), [0, 0, 2])
        v = pd.read_csv(O / "replay.csv")
        self.assertTrue(v.match.all() and v.fee_ok.all())

    def test_units(self):
        v = pd.read_csv(O / "volume.csv")
        g = v[v.date == 20261230].merge(pd.read_csv(O / "native.csv"), on="code")
        self.assertEqual(len(g), 30)
        self.assertTrue((g.ticks_last == g.exchange_window_qty).all())
        self.assertTrue((g.early_shares == 1000 * g.exchange_window_qty).all())


if __name__ == "__main__":
    unittest.main()
