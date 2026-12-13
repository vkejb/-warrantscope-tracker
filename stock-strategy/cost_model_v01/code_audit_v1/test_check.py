import unittest
from .check import literals
from cost_model_v01.model import ORDINARY_TAX

class LintTests(unittest.TestCase):
    def test_multiline_decimal_and_reuse(self):
        self.assertTrue(literals(f"sell_tax_rate = (\n Decimal('{ORDINARY_TAX}')\n)",'.py'))
        self.assertTrue(literals('x = {"commission_rate": 8.55e-4}', '.py'))
        self.assertFalse(literals(f"sell_tax_rate = ORDINARY_TAX",'.py'))
