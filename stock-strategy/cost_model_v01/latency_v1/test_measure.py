import json
import unittest
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from .measure import COUNTERS, EVENTS, shadow, stamp, stats, tick_lag


class TimingTests(unittest.TestCase):
    def test_nearest_rank_and_missing(self):
        self.assertIsNone(stats({})['p50'])
        self.assertEqual(stats({-1: 5, 250: 4, 251: 1}),
                         dict(n=10, p50=-1, p90=250, p99=251, over_250=1))

    def test_clock(self):
        day = date(2026, 12, 11)
        row = dict(quote_time='09:00:00.030', received_at='2026-12-11T01:00:00Z',
                   tick_type=0, deal_volume=1)
        self.assertEqual(tick_lag(row, day), -30)
        self.assertIsNone(tick_lag(dict(row, deal_volume=0), day))
        with self.assertRaises(ValueError):
            stamp('2026-12-11T09:00:00')

    def test_pairing_and_safety(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)/'20261211T010000'
            folder.mkdir()
            base = dict.fromkeys(COUNTERS, 0)
            base.update(run_id=folder.name, decision_time='2026-12-11T01:00:00Z')
            rows = [dict(base, event='CANDIDATE_SEEN', stock_id=s,
                         at=f'2026-12-11T01:00:00.00{i}Z') for i,s in enumerate('AB')]
            rows += [dict(base, event='SHADOW_SIGNAL_SELECTED', stock_id='A',
                          at='2026-12-11T01:00:00.003Z'),
                     dict(base, event='OBSERVER_FINAL', status='VALID_SHADOW_EVIDENCE',
                          dropped=0, errors=0)]

            def read():
                (folder/EVENTS).write_text('\n'.join(map(json.dumps, rows)))
                samples = []
                shadow(folder, base, defaultdict(Counter), samples)
                return samples

            self.assertEqual(read()[-1]['ms'], 3)
            rows[2]['stock_id'] = 'C'
            self.assertEqual(len(read()), 3)
            rows[2]['actual_orders'] = 1
            with self.assertRaises(ValueError):
                read()
