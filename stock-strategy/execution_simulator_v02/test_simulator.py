import unittest
from datetime import datetime,timedelta
from .simulator import SCENARIOS,Tape,execute
from .run import adverse

A=datetime.fromisoformat('2026-11-09T09:15:00+08:00')
B=dict(event_type='FIVE_LEVEL',buy_prices=[10],buy_volumes=[2],sell_prices=[11,12],sell_volumes=[1,3])


class SimulatorTests(unittest.TestCase):
    def test_walk_queue_and_timeout(self):
        def tick(flag,vol):
            return dict(event_type='STOCK_TICK',deal_price=10,deal_volume=vol,in_out_flag=flag)
        tape=Tape([(A,B),(A+timedelta(seconds=1),tick('1',100)),(A+timedelta(seconds=2),tick('0',2)),
                   (A+timedelta(seconds=15),tick('0',10))])
        self.assertEqual(execute(tape,'BUY',A,12,2000,(0,0,15),1000).price,11.5)
        self.assertEqual(execute(tape,'BUY',A,10,2000,(.5,0,15),1000).shares,1000)
        self.assertEqual(execute(tape,'BUY',A,10,2000,(1,0,15),1000).status,'TIMEOUT')
        self.assertEqual(execute(tape,'BUY',A,12,2000,(0,0,15),1).shares,0)
        self.assertEqual(len(set(SCENARIOS)),27)
        self.assertEqual(execute(tape,'SELL',A,None,3000,(1,0,15),1000,ioc=True).shares,2000)

    def test_missing_and_counterfactual(self):
        self.assertEqual(execute(Tape([]),'BUY',A,10,1000,(0,0,5),1).status,'MISSING_BOOK')
        rows=[dict(session=str(i),entry_status='FULL' if i%2 else 'TIMEOUT',filled=i%2,
                   counterfactual_return=float(i%2)) for i in range(8)]
        x=adverse(rows)
        self.assertLess(x['p'],.05)
        self.assertEqual(x['ci95'],[-1,-1])
        self.assertIsNone(adverse([])['p'])

    def test_end_of_window_missing_and_valuation(self):
        from .simulator import residual_valuation
        from cost_model_v01.model import STRESS
        self.assertEqual(execute(Tape([(A,B)]),'BUY',A,10,1000,(1,0,15),1).status,'TRUNCATED_WINDOW')
        self.assertIsNone(residual_valuation(100,1000,100,0,0,1000,None,STRESS))
        self.assertLess(residual_valuation(100,1000,100,0,0,1000,90,STRESS),-10000)
