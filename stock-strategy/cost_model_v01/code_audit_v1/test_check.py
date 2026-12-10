import unittest
from .check import literals

class LintTests(unittest.TestCase):
    def test_multiline_decimal_and_reuse(self):
        self.assertTrue(literals("sell_tax_rate = (\n Decimal('0.003')\n)",'.py'))
        self.assertTrue(literals('x = {"commission_rate": 8.55e-4}', '.py'))
        self.assertFalse(literals("sell_tax_rate = ORDINARY_TAX",'.py'))
