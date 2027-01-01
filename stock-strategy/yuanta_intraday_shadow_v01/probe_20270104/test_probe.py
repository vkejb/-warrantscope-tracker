from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import Mock

from .probe import Probe, TZ, LIMIT


class ProbeTests(TestCase):
    def setUp(self):
        self.now = datetime(2027,1,4,9,5,tzinfo=TZ)
        self.proof = dict(day='20270104',seal='20261231',coexistence=True,isolated=True,
                          main_healthy=True,sample_covered=True,rate_reserved=True,
                          account_used=1500,connection_used=1000,main_symbols=320)
        self.host = Mock()
        self.host.requests.return_value = ('sub','quotes')
        self.host.query.return_value = True
        self.host.subscribe.return_value = None
        self.sample = [dict(venue=v,symbol=str(i)) for v in ('TWSE','TWOTC') for i in range(10)]
        self.p = Probe(self.sample,self.host)
        self.ok = dict(gap=False,reconnects=0,coverage_ok=True)

    def test_fail_closed(self):
        for change in (dict(coexistence=None),dict(account_used=None),dict(account_used=2941),
                       dict(connection_used=1941),dict(seal='20270101'),dict(day='20261231')):
            self.assertFalse(self.p.start(self.now,dict(self.proof,**change)))
        self.host.subscribe.assert_not_called()

    def test_abort(self):
        for change in (dict(gap=True),dict(reconnects=1),dict(coverage_ok=False)):
            p = Probe(self.sample,self.host)
            self.assertTrue(p.start(self.now,self.proof))
            p.pulse(self.now,**dict(self.ok,**change))
            self.assertEqual(p.status,'ABORT_MAIN_HEALTH')
        self.assertEqual(self.host.unsubscribe.call_count,3)
        self.host.query.assert_not_called()

    def test_no_heartbeat(self):
        self.p.start(self.now,self.proof)
        self.p.pulse(self.now+timedelta(seconds=3),**self.ok)
        self.assertEqual(self.p.status,'ABORT_MAIN_HEALTH')

    def test_snapshot_and_summary_only(self):
        p,t = self.p,self.now
        p.start(t,self.proof)
        p.pulse(t,**self.ok)
        for f,n in [(17,1234567),(19,4),(10,7),(17,-1)]:
            p.receive(t,Obj(MarketType='TWSE',StkCode='0',IndexFlag=f,Value=n))
        p.book(t,('TWSE','0'),[2]*5,[1]*5)
        obj = Obj(MarketNo='TWSE',StkCode='0',OrderBuyQty=1234567,OrderSellQty=4)
        p.snapshot(t,Obj(QueryWatchList=[obj]))
        row = p.stats['TWSE','0']
        self.assertEqual((row['invalid'],row['17_equal'],row['19_ge_depth_x1']),(1,1,0))
        for i in range(1,301):
            stamp = t+timedelta(seconds=i)
            p.pulse(stamp,**self.ok)
            if p.pending:
                p.snapshot(stamp,Obj(QueryWatchList=[obj]))
        self.assertEqual(self.host.query.call_count,60)
        self.assertEqual(row['17_paired'],1)
        self.assertEqual(p.status,'FINISHED')
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'summary.json'
            p.save(path)
            self.assertNotIn('1234567',path.read_text())
            self.assertLessEqual(path.stat().st_size,LIMIT)
            with self.assertRaises(FileExistsError):
                p.save(path)
