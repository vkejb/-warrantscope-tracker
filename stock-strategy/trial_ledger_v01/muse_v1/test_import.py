import unittest
from .run import load_inventory,outcome,repriced

class MuseTests(unittest.TestCase):
    def test_inventory(self):
        inv=load_inventory()
        self.assertEqual(len(inv),61)
        self.assertEqual(sum(int(v['floor']) for v in inv.values()),780)
        self.assertEqual(inv['stitched_session_backtest_v01']['family'],'C')

    def test_unfilled_and_unknown(self):
        self.assertEqual(outcome({'status':'NO_ENTRY','net':'0'},'net'),('NO_FILL',None))
        self.assertEqual(outcome({'status':'UNSCORABLE','net':'0'},'net'),('UNSCORABLE',None))
        self.assertIsNone(repriced({'entry_price':'10'},'UNKNOWN'))
