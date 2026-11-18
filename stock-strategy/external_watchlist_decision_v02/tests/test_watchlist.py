from pathlib import Path
import unittest

from external_watchlist_decision_v02.research import load_watchlist, validate_watchlist


class WatchlistTest(unittest.TestCase):
    def test_supplied_watchlist_has_eighty_unique_rows(self):
        path = Path(__file__).resolve().parents[1] / "watchlist.csv"
        rows = load_watchlist(path)
        result = validate_watchlist(rows)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["row_count"], 80)
        self.assertEqual(set(result["daily_counts"].values()), {10})
        self.assertEqual(result["duplicate_date_symbols"], [])


if __name__ == "__main__":
    unittest.main()
