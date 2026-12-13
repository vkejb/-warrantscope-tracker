import unittest
from tempfile import TemporaryDirectory

from collections import Counter, defaultdict
from pathlib import Path

from .run import FIELDS, check_prices, main, pair


def book(size):
    return dict(buy_prices=[10]*5, sell_prices=[11]*5,
                buy_volumes=[size]*5, sell_volumes=[size]*5)


class UnitTest(unittest.TestCase):
    def test_price_and_single_print(self):
        counts, ratios = Counter(), defaultdict(list)
        for prints in ([], [(9,1)], [(10,1),(10,1)], [(10,0)]):
            pair(book(5), book(3), prints, counts, ratios)
        self.assertFalse(counts)
        for price, volume in [(10,2),(11,1),(10,4)]:
            pair(book(5), book(3), [(price,volume)], counts, ratios)
        self.assertEqual(ratios, {'buy':[1,.5], 'sell':[2]})
        self.assertEqual(counts['buy_equal'], 1)
        self.assertEqual(counts['sell_greater'], 1)

    def test_grid(self):
        row = book(5)
        row['buy_prices'] = [99999.9999,10.02,10,9.99,0]
        counts = Counter()
        check_prices(row, counts)
        self.assertEqual(counts['buy0_special'], 1)
        self.assertEqual(counts['buy1_bad'], 1)
        self.assertEqual(counts['buy2_bad'], 0)
        self.assertEqual(counts['buy4_n'], 0)
        row['sell_prices'].pop()
        with self.assertRaises(ValueError):
            check_prices(row, counts)

    def test_immutable(self):
        self.assertEqual(len(set(FIELDS)), 11)
        with TemporaryDirectory() as directory, self.assertRaises(FileExistsError):
            main(Path(directory))
