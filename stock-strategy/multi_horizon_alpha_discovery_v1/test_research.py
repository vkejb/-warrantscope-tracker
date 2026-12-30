from unittest import TestCase
from unittest import main as tests

import numpy as np
import pandas as pd
from analysis import START, ci, idx
from study import O, action, cutoff, grid, limit, measures, quote, timestamp

from execution_data_audit_v1.local import Bar, dates


class Research(TestCase):
    def test_book(self):
        w = np.array([[1, 0, 15, 16, 1, 1, 1, 1], [1, 5000, 18, 19, 2, 2, 2, 1]])
        self.assertEqual(quote(w, 0, 3)[0], 0.19)
        self.assertIsNone(quote(w, 5000, 3))
        self.assertIsNone(quote(w, -6000, 3))

    def test_actions(self):
        b = Bar("20261230", 50, 51, 49, 50, 1000, 50000, "twse", 0, "0", 0, 0)
        self.assertTrue(action(b._replace(flag="除息"), b))
        self.assertFalse(action(b, b))
        self.assertTrue(action(b._replace(close=49), b))
        self.assertEqual(grid(50, -1), 0.05)
        self.assertEqual(grid(50, 1), 0.1)
        self.assertEqual(limit(b, b._replace(close=184.5), -1), 166.5)

    def test_seals(self):
        x = pd.read_csv(O / "inventory.csv")
        self.assertEqual((x.source == "native").sum(), 68)
        self.assertEqual(x[x.source == "recovered"].signal.tolist(), [20261113])
        self.assertEqual(len(set(x.model.dropna())), 1)
        self.assertTrue(
            all(
                timestamp(r.created) < cutoff(str(int(r.entry_day)))
                for r in x.dropna(subset=["entry_day", "created"]).itertuples()
            )
        )

    def test_cost(self):
        self.assertEqual(measures(100, 100, [], True)["pnl"], -320)
        self.assertEqual(measures(100, 100, [], False)["pnl"], -470)

    def test_cash(self):
        x = pd.read_csv(O / "cash_daily.csv")
        t = pd.read_csv(O / "cash_orders.csv")
        self.assertGreaterEqual(x.cash.min(), 0)
        for (c, h, n), g in t.groupby(["clock", "h", "top"]):
            q = x[(x.clock == c) & (x.h == h) & (x.top == n)]
            delta = np.zeros(len(dates) + 25)
            for v in g.itertuples():
                delta[idx[v.date]] -= v.basis
                if v.status == "OK":
                    delta[int(v.end_index) + 2] += v.basis + v.pnl
            np.testing.assert_allclose(
                q.cash, 190000 + delta.cumsum()[START : len(dates)]
            )

    def test_windows(self):
        x = pd.read_csv(O / "events.csv", dtype={"clock": str})
        self.assertFalse(x.duplicated(["date", "code", "clock", "h"]).any())
        self.assertTrue(x[x.status != "OK"].net.isna().all())
        self.assertTrue(
            (
                x[x.h == "D10"].dropna(subset=["entry"]).eval("end_index")
                == x[x.h == "D10"].dropna(subset=["entry"]).date.map(idx) + 9
            ).all()
        )
        self.assertEqual(len(x), 68 * 30 * 55)
        self.assertEqual(ci(pd.Series([1] * 30)), (None, None))
        p = pd.read_csv(O / "marks.csv")
        self.assertTrue(p[p.execution == "LIMIT_SELL"].net.notna().any())


if __name__ == "__main__":
    tests()
