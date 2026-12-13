import json
import tempfile
import unittest
from pathlib import Path

from .run import UNKNOWN, price_flags, regimes, route, seal, stock_flags


class RegimeTests(unittest.TestCase):
    def test_dates(self):
        for day, expected in [('20261108',0),('20261109',1),('20261119',1),
                              ('20261120',2),('20261122',2),('20261123',3),('20261211',3)]:
            self.assertEqual(regimes(day)['regime_id'], expected)
        for field, before, after in [('oddlot_regime','20261206','20261207'),
                                     ('maintenance_pct','20261123','20261124'),
                                     ('disposition_regime','20260809','20260810')]:
            self.assertNotEqual(regimes(before)[field], regimes(after)[field])
        self.assertEqual(regimes('20261211')['attention_relaxation'],UNKNOWN)

    def test_threshold(self):
        for close, expected in [(965,'NO'),(966,UNKNOWN),(964,'NO'),(None,UNKNOWN)]:
            flags = price_flags('20261120',close,1000)
            for field in ('margin_short_below_prev_close_allowed',
                          'borrowed_short_below_prev_close_allowed','convert_to_margin_or_borrowed_allowed'):
                self.assertEqual(flags[field],expected)
        for day, expected in [('20261119','UNKNOWN-VERIFY'),('20261123','INFEASIBLE-PRICE')]:
            flags = price_flags(day,100,100)
            for kind in ('margin','borrowed'):
                self.assertEqual(route(flags,99,kind),expected)
                self.assertEqual(route(flags,100,kind),'UNKNOWN-VERIFY')
            self.assertEqual(route(flags,99,'cash'),'UNKNOWN-VERIFY')

    def test_intervals(self):
        events = [('1234','20261118','20261119','20261125')]
        for day, status in [('20261118','NO'),('20261119','YES'),('20261125','YES'),('20261126','NO')]:
            result = stock_flags(day,'1234',{'1234':None},events)
            self.assertEqual(result['disposition'],status)
            self.assertEqual(result['sell_first_suspended'],UNKNOWN)
        self.assertEqual(stock_flags('20261120','1234',{'1234':'＊'},[])['sell_first_suspended'],'YES')

    def test_seal(self):
        with tempfile.TemporaryDirectory() as temp:
            source, target = Path(temp)/'in', Path(temp)/'out'
            source.write_text('{"day":"2026-11-23"}')
            seal(source,target)
            self.assertEqual(json.loads(target.read_text())['regime_id'],3)
            with self.assertRaises(FileExistsError):
                seal(source,target)
            source.write_text('{"day":"2026-11-23","regime_id":0}')
            with self.assertRaises(ValueError):
                seal(source,target)
