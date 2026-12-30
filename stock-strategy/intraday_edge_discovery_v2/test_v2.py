from stats import *
import unittest


class Contract(unittest.TestCase):
    def test_anchors(self):
        a = pd.read_csv(O / "audit.csv")
        self.assertTrue(a.ok.all())
        self.assertEqual(len(a), 12)
        d = pd.read_csv(O / "decomposition.csv")
        self.assertTrue(d.limit_ok.all())
        self.assertTrue(
            np.allclose(
                d.last_bp + d.tick_ask_minus_last_bp + d.increment_bp,
                d.limit_bp,
                atol=1e-6,
            )
        )

    def test_fee(self):
        for e, x, n in [
            (1000, 1010, 1),
            (13200, 12850, 1),
            (4200, 4400, 4),
            (19000, 17500, 1),
        ]:
            _, c, t, net = money(e / 100, x / 100, 1000 * n)
            self.assertEqual(fee(e, x, n), c + t)
            self.assertEqual(net, (x - e) * 10 * n - c - t)

    def test_boundary(self):
        t = np.array(
            [
                [1, 50000, 1000],
                [1, 299999, 1000],
                [1, 300000, 1005],
                [1, 300010, 1000],
                [1, 300050, 1005],
                [1, 300070, 1100],
            ]
        )
        self.assertEqual(breakout(t), (2, 1000))
        self.assertEqual(pull(t, 2, 1000, [False] * 6), ("CONFIRMED", 300010, 300050))
        self.assertEqual(pull(t, 2, 1000, [False] * 3 + [True] * 3)[0], "GAP")
        self.assertEqual(pull(t[:4], 2, 1000, [False] * 4)[0], "UNCONFIRMED")

    def test_fill(self):
        b = np.array(
            [
                [1, 0, 1000, 1005, 1, 1, 1, 1],
                [1, 2, 1000, 1005, 1, 1, 1, 0],
                [1, 10, 1000, 1010, 2, 2, 2, 2],
            ]
        )
        a = Tape(b)
        self.assertIsNone(a.mark(3))
        self.assertIsNone(a.mark(3011))
        self.assertEqual(a.fill(0, 3), (10, 1010))
        self.assertIsNone(a.fill(10, 3))
        self.assertIsNone(a.fill(0, 3, 3))
        self.assertEqual(a.outcome(0, 60)["state"], "EXIT_UNKNOWN")

    def test_classify_prior(self):
        b = np.array(
            [[1, 50, 1000, 1005, 2, 2, 2, 2], [1, 100, 1005, 1010, 2, 2, 2, 2]]
        )
        t = np.array(
            [
                [1, 100, 1005, 5, 0, 0, 0, 1, 100, 100],
                [1, 120, 1007, 7, 0, 0, 0, 2, 120, 120],
            ]
        )
        z = classification(t, b, goodbook(b), 130)
        self.assertEqual((z["active_buy"], z["active_sell"], z["unknown"]), (5, 0, 7))

    def test_causal_features(self):
        t = np.array([[1, 1, 1000, 3], [1, 20, 1005, 2], [1, 30, 2000, 99]])
        b = np.array(
            [[1, 10, 1000, 1005, 2, 2, 2, 2], [1, 30, 2000, 2010, 20, 20, 20, 20]]
        )
        self.assertTrue(
            np.allclose(
                snapshot(t, b, np.array([30])), snapshot(t[:2], b[:1], np.array([30]))
            )
        )

    def test_matching(self):
        e = pd.read_csv(O / "events.csv")
        self.assertFalse(e.duplicated(["date", "pool", "stock", "kind"]).any())
        seen = {(x.date, x.pool, x.kind, x.stock): x.ms for x in e.itertuples()}
        for r in e.itertuples():
            if pd.notna(r.same):
                self.assertNotEqual(r.stock, r.same)
                self.assertGreater(
                    seen.get((r.date, r.pool, r.kind, r.same), END + 1), r.ms
                )
            if pd.notna(r.other):
                self.assertLess(r.other, r.date)
                self.assertGreater(
                    seen.get((r.other, r.pool, r.kind, r.stock), END + 1), r.ms
                )

    def test_account(self):
        a = pd.read_csv(O / "daily.csv")
        self.assertFalse(a.duplicated(["pool", "date", "kind", "delay"]).any())
        self.assertTrue((a.planned_exit.dropna() <= CUT).all())
        self.assertTrue(
            (a[a.state == "CLOSED"].eval("lots*offer*1000") <= 190000.000001).all()
        )
        self.assertTrue(a[~a.state.isin(["CLOSED", "ZERO"])].net.isna().all())
        self.assertTrue((a[a.state == "ZERO"].net == 0).all())

    def test_marks(self):
        a = pd.read_csv(O / "ten.csv")
        self.assertTrue((a.fill_ms.dropna() > a.loc[a.fill_ms.notna(), "ms"]).all())
        self.assertTrue(
            (a.exit_ms.dropna() > a.loc[a.exit_ms.notna(), "ms"] + 600000).all()
        )
        self.assertTrue(a[a.state != "CLOSED"].net.isna().all())
        self.assertTrue((a[a.state == "CLOSED"].eval("gross-fee-net") == 0).all())

    def test_group(self):
        x = group_stats([1, 2, 100], [1, 1, 2])
        self.assertEqual(x["drop_best"], 1.5)
        self.assertEqual(x["days"], 2)
        self.assertEqual(group_stats([np.nan], [1])["n"], 0)


if __name__ == "__main__":
    unittest.main()
