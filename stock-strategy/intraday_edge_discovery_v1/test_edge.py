import unittest
from analyse import *


class TestEdge(unittest.TestCase):
    def test_fee(self):
        self.assertEqual(money(132, 128.5), (-3500, 221, 192, -3913))
        self.assertEqual(money(10, 10), (0, 40, 15, -55))

    def test_boot(self):
        self.assertEqual(tuple(boot([1, 1, 2], [0, 10, 5])), (5, 5))
        self.assertTrue(np.isnan(boot([1, 1], [1, 2])[0]))

    def test_causal(self):
        p = next(C.glob("20261008T005*"))
        s = universe(p, "expanded_")["6182"]
        d = 720000
        cut = Stock(s.t[s.t[:, 1] <= d], s.b[s.b[:, 1] <= d])
        self.assertEqual(features(s, d), features(cut, d))
        self.assertEqual(s.possible(np.array([d])), [d])
        for st in [s, cut]:
            e = LiveDirectionEngine({"6182": "6182"})
            st.snap("20261008", d, e._states["6182"])
            sig = e._signal_for("6182", clock("20261008", d))
            self.assertEqual(sig["entry_price"], 132)

    def test_no_padding(self):
        b = np.array(
            [[1, 1, 900, 1000, 5, 5, 1, 1], [1, 35000, 1000, 1100, 5, 5, 1, 1]]
        )
        st = Stock(np.empty((0, 9), dtype=int), b)
        self.assertIsNone(bid(st, 30000))
        self.assertNotIn(30, horizons(st, 0, 10))
        self.assertEqual(after(st, 1000), (None, None))

    def test_historical(self):
        a = pd.read_csv(OUT / "audit_1210.csv")
        self.assertEqual(len(a), 30)
        self.assertTrue(a.match.all())
        z = a.dropna(subset=["entry"])
        self.assertEqual(len(z), 24)
        self.assertEqual(z.old_net.sum(), -11789)
        self.assertEqual(z[z.entry < "09:15:00"].old_net.sum(), -18079)
        self.assertEqual(z[z.reason == "STOP_LOSS"].entry.max(), "09:12:00")

    def test_account(self):
        a = pd.read_csv(OUT / "daily.csv")
        self.assertFalse(a.duplicated(["date", "rule", "mode", "size", "stress"]).any())
        self.assertTrue(
            (
                a[a.status == "CLOSED"].entry * a[a.status == "CLOSED"].lots
                <= 190.000001
            ).all()
        )
        self.assertTrue(a[a.status == "UNRESOLVED"].net.isna().all())
        self.assertTrue((a[a.rule == "0915"].ms.dropna() >= 900000).all())
        self.assertTrue((a[a.rule == "flat1030"].ms.dropna() < CUT).all())
        z = pd.read_csv(OUT / "reselection_1210.csv").set_index("rule")
        self.assertGreater(z.loc["0915", "new"], 0)
        self.assertNotEqual(z.loc["0915", "net"], 6290)

    def test_controls(self):
        s = pd.read_csv(OUT / "signals.csv").set_index("uid")
        c = pd.read_csv(OUT / "controls.csv")
        delta = (c.control_ms - c.uid.map(s.ms)).abs()
        self.assertTrue(((delta > 0) & (delta <= 900000)).all())
        self.assertFalse(c.duplicated(["uid", "control_ms"]).any())
        self.assertEqual(len(pd.read_csv(OUT / "marks.csv")), len(s) * 8)

    def test_risk_and_slots(self):
        self.assertEqual(bucket(900000), "0915")
        self.assertEqual(bucket(CUT), "1030+")
        d = pd.read_csv(OUT / "daily.csv")
        x = d.query("rule=='all' and mode=='structure' and stress=='base'").pivot(
            index="date", columns="size", values="stop"
        )
        self.assertTrue(np.allclose(x.one, x.capital, equal_nan=True))
        self.assertLessEqual(
            d[(d["mode"] == "sized") & (d.stress == "base")].risk.max(), 3500
        )


if __name__ == "__main__":
    unittest.main()
