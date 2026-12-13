import unittest
from .model import DAY_TAX, STRESS, calibrate


class ModelTests(unittest.TestCase):
    def test_sell_tax_and_minimum(self):
        self.assertEqual(STRESS.fee('BUY',10,1)['total'],20)
        self.assertEqual(STRESS.fee('SELL',100,1000)['tax'],300)
        self.assertEqual(STRESS.long_net(100,100,1000),-584)

    def test_settlement_minimum_identification(self):
        rows=[dict(side=s,turnover=v,commission=max(20,int(v*.001)),tax=int(v*DAY_TAX) if s=='SELL' else 0)
              for s in ('BUY','SELL') for v in (1000,2000,3000,4000,5000,30000,40000,50000,60000,70000)]
        model=calibrate(rows)
        self.assertEqual(model.minimum,20)
        for change in ([dict(rows[0],extra=1)],rows[5:8],rows[:-1]+[dict(rows[-1],tax=1)]):
            with self.assertRaises(ValueError):
                calibrate(change)

    def test_distinct_latency_segments(self):
        from .timing import delays
        row=dict(exchange_time='2026-11-23T09:00:00+08:00',received_at='2026-11-23T09:00:00.250+08:00',
                 decision_at='2026-11-23T09:00:01+08:00',submitted_at='')
        result=delays([row])
        self.assertEqual(result['receive_to_decision']['p50_p95_p99_ms'],[750]*3)
        self.assertEqual(result['decision_to_submit']['n'],0)
