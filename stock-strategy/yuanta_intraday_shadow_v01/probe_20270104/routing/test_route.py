"""No SDK startup, account, login, network or collector required."""
from datetime import datetime, timedelta
from queue import Queue
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import Mock

from .route import Route, QuoteHost, SUB, SNAP, TZ, preflight, frozen_sample


class Routing(TestCase):
    def setUp(self):
        self.now = datetime(2027,1,4,9,5,tzinfo=TZ)
        self.before = self.now.replace(hour=8,minute=49)
        self.proof = dict(day='20270104',seal='20261231',measured_at=self.before,
                          coexistence=True,isolated=True,exclusive_callbacks=True,
                          main_healthy=True,sample_covered=True,rate_reserved=True,
                          account_used=2940,connection_used=1940,main_symbols=317)
        self.host = QuoteHost(Mock(return_value=None),Mock(return_value=None),Mock(return_value=True))
        self.host.requests = lambda keys: ([(k,f) for k in keys for f in (17,19,10)],keys)
        self.route = Route(self.host,1,clock=lambda:self.now)
        self.keys = list(self.route.probe.stats)
        self.healthy = dict(gap=False,reconnects=0,coverage_ok=True)

    def start(self):
        self.assertTrue(self.route.start(self.proof))

    def test_preflight_and_cutoff(self):
        self.assertEqual(len(frozen_sample()),20)
        self.assertEqual(preflight(self.before,{})['status'],'BLOCKED_LIVE')
        deadline = self.before + timedelta(minutes=1)
        self.assertEqual(preflight(deadline,{})['status'],'DEFER_NEXT_SESSION')
        self.assertEqual(preflight(deadline,self.proof)['remaining'],dict(connection=60,account=60))
        for diff in [dict(measured_at=deadline),dict(measured_at=self.before-timedelta(days=1)),
                     dict(exclusive_callbacks=False),dict(coexistence=None),dict(account_used=None),
                     dict(connection_used=1941),dict(account_used=2941),dict(sample_covered=False)]:
            gate = preflight(deadline,dict(self.proof,**diff))
            self.assertEqual(gate['status'],'DEFER_NEXT_SESSION')
            self.assertTrue(gate['missing'])
        self.route.serve({})
        self.host.subscribe.assert_not_called()
        self.host.unsubscribe.assert_not_called()

    def test_main_callbacks_untouched_and_synthetic_snapshot(self):
        self.start()
        self.assertEqual(len(self.host.subscribe.call_args.args[0]),60)
        r = self.route
        r.pulse(1,**self.healthy)
        r.step()
        self.host.query.assert_called_once_with(self.keys)
        for name in ['SubscribeWatchlistAll','SubscribeFiveTickA','SubscribeStockTick','Login']:
            self.assertIsNone(r.on_response(1,2,1644840458,name,None,object()))
        r.on_response(0,*SUB,None,object())
        r.on_response(1,*SUB,None,Obj(MarketType='TWSE',StkCode='outside'))
        self.assertTrue(r.queue.empty())
        rows = []
        for venue,symbol in self.keys:
            for f in (17,19,10):
                obj = Obj(MarketType=venue,StkCode=symbol,IndexFlag=f,Value=7)
                r.on_response(1,*SUB,None,obj)
                obj.Value = -1
            r.book(1,(venue,symbol),[1]*5,[1]*5)
            rows.append(Obj(MarketNo=venue,StkCode=symbol,OrderBuyQty=7,OrderSellQty=7))
        r.on_response(1,*SNAP,None,Obj(QueryWatchList=rows))
        rows.clear()
        while not r.queue.empty():
            r.step()
        self.assertEqual(r.probe.flags,{'17':20,'19':20,'10':20})
        for row in r.probe.stats.values():
            self.assertEqual((row['17_equal'],row['19_equal'],row['17_ge_depth_x1']),(1,1,1))
        r.abort()
        r.step()
        self.host.unsubscribe.assert_called_once_with(self.host.subscribe.call_args.args[0])

    def test_priority_stop(self):
        for delta in [dict(gap=True),dict(coverage_ok=False),dict(reconnects=1)]:
            r = Route(self.host,1,clock=lambda:self.now)
            r.start(self.proof)
            r.pulse(1,**self.healthy)
            r.pulse(1,**dict(self.healthy,**delta))
            r.step()
            self.assertEqual(r.probe.status,'ABORT_MAIN_HEALTH')
        self.host.query.assert_not_called()
        self.assertEqual(self.host.unsubscribe.call_count,3)

    def test_idle_timeout(self):
        self.start()
        self.now += timedelta(seconds=3)
        self.route.step()
        self.assertEqual(self.route.probe.status,'ABORT_MAIN_HEALTH')

    def test_wrong_snapshot(self):
        self.start()
        r = self.route
        r.pulse(1,**self.healthy)
        r.step()
        foreign = Obj(MarketNo='TWSE',StkCode='outside')
        r.on_response(1,*SNAP,None,Obj(QueryWatchList=[foreign]))
        r.step()
        self.assertEqual(r.probe.status,'QUERY_COLLISION')

    def test_overflow_and_disconnect(self):
        self.start()
        r = self.route
        r.queue = Queue(1)
        r.pulse(1,**self.healthy)
        r.pulse(1,**self.healthy)
        r.step()
        self.assertEqual(r.probe.status,'OVERFLOW')
        self.host.query.assert_not_called()
        other = Route(self.host,1,clock=lambda:self.now)
        other.start(self.proof)
        other.on_response(1,0,2,'',None,object())
        other.step()
        self.assertEqual(other.probe.status,'SDK_ERROR')

    def test_malformed_does_not_escape(self):
        self.start()
        self.route.on_response(1,*SUB,None,object())
        self.route.step()
        self.assertEqual(self.route.probe.status,'ROUTING_ERROR')

    def test_worker_does_not_block_main_or_repeat_cleanup(self):
        from threading import Thread, Event
        ready = Event()
        self.host.subscribe.side_effect = lambda _: ready.set()
        worker = Thread(target=self.route.serve,args=(self.proof,),daemon=True)
        worker.start()
        try:
            self.assertTrue(ready.wait(2))
            self.route.pulse(2,**self.healthy)
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(self.route.probe.status,'ABORT_MAIN_HEALTH')
            self.host.unsubscribe.assert_called_once()
            self.host.query.assert_not_called()
        finally:
            self.route.abort()
            worker.join(2)
