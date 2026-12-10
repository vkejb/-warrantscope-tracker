import unittest
from .stats import adjusted, metrics, paired_interval

class AuditTests(unittest.TestCase):
    def test_loss_tails(self):
        r=metrics([10,-7,-5,2])
        self.assertEqual(r['max_drawdown'],12)
        self.assertEqual(r['longest_loss_streak'],2)
        self.assertAlmostEqual(r['without_best_1_ev'],-10/3)
        self.assertIsNone(paired_interval([('day',1)]))

    def test_joint_null(self):
        r=adjusted({'flat':[0]*5,'positive':[1]*5})
        self.assertEqual(r['flat']['romano_wolf_panel_p'],1)
        self.assertEqual(r['positive']['p'],1/32)
        self.assertGreaterEqual(r['positive']['bh_panel_q'],r['positive']['p'])
