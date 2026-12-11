import unittest
from .profile import MAIN

class ConfirmedProfileTests(unittest.TestCase):
    def test_handoff_settlement(self):
        self.assertEqual(MAIN.fee('BUY',148.5,1000),dict(commission=126,tax=0,total=126))
        self.assertEqual(MAIN.fee('SELL',148.5,1000),dict(commission=126,tax=222,total=348))

    def test_assumed_minimum(self):
        self.assertEqual(MAIN.fee('BUY',1,100)['commission'],20)
