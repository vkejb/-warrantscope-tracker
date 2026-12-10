import csv
import io
import unittest
from .callbacks import summarize

class TimingTests(unittest.TestCase):
    def test_unfilled_has_no_fill_latency(self):
        reader=csv.DictReader(io.StringIO('decision,submit,ack,first_fill,cancel_ack\n2026-12-10T09:15:00+08:00,2026-12-10T09:15:01+08:00,2026-12-10T09:15:01.2+08:00,,\n'))
        value=summarize(reader)
        self.assertEqual(value['submit_to_ack']['p50_p95_p99_ms'],[200]*3)
        self.assertEqual(value['submit_to_first_fill']['n'],0)
