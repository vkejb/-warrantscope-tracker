from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

from yuanta_intraday_shadow_v01 import auto_runner
from yuanta_intraday_shadow_v01.g4_audit import native_verified
from yuanta_intraday_shadow_v01.g4_probe import Recording
from yuanta_intraday_shadow_v01.native_volumes import FLAGS, NativeVolumes, subscription_lists


class Batch(list):
    Add = list.append


class NativeTests(unittest.TestCase):
    def test_sdk_batches(self):
        types = dict(List={Obj: Batch}, WatchlistAll=Obj,
                     Market=Obj(TWSE="TWSE", TWOTC="TWOTC"),
                     QuoteIndex=Obj(**{key:key for key in FLAGS}))
        batches = list(subscription_lists(types, [Obj(stock_id=str(i), market="TPEX") for i in range(201)]))
        self.assertEqual([len(b) for b in batches], [200,1])
        native = NativeVolumes()
        native.receive(Obj(MarketType="TWOTC", StkCode="1234", IndexFlag="IndexFlag29",
                           IndexFlag_29=Obj(TotalVol=123)), (42, ""))
        native.receive(Obj(IndexFlag="IndexFlag22"), (43, ""))
        self.assertEqual(native.latest["TWOTC","1234"]["cumulative_volume"], (42,123))
        self.assertEqual(native.counts["invalid"], 0)
        self.assertTrue(all(row.MarketType == "TWOTC" for b in batches for row in b))

    def test_void_does_not_skip_second_batch(self):
        native = NativeVolumes()
        native.reset()
        types = dict(List={Obj:Batch}, WatchlistAll=Obj, Market=Obj(TWSE="TWSE", TWOTC="TWOTC"))
        items = [Obj(stock_id=str(i), market="TWSE" if i%2 else "TPEX") for i in range(308)]
        sent, cleanup = [], []
        native.subscribe(types, items, lambda batch: sent.append(len(batch)), cleanup)
        self.assertEqual(sent, [200,108])
        self.assertEqual(len(cleanup),2)
        self.assertEqual(native.counts["subscription_failures"],0)
        self.assertEqual(native.batch_log[1]["markets"],{"TWSE":54,"TPEX":54})
        self.assertEqual(native.batch_log[0]["state"],"SUBMITTED_VOID")
        def reject(batch):
            if len(batch) == 200:
                raise RuntimeError("private payload")
        native.subscribe(types, items, reject, cleanup)
        self.assertEqual(native.batch_log[2]["error"],"RuntimeError")
        self.assertEqual(native.batch_log[3]["state"],"SUBMITTED_VOID")
        self.assertNotIn("private payload",str(native.evidence()))

    def test_enum_distribution_and_no_level_one_substitution(self):
        native = NativeVolumes()
        for k in (42,43,"第一買量","第一賣量"):
            native.receive(Obj(IndexFlag=k, StkCode="2330", MarketType="TWSE", Value=999), (1,""))
        self.assertFalse(native.latest)
        for i in (10,17,19,19):
            native.receive(Obj(IndexFlag=i, StkCode="2330", MarketType="TWSE", Value=i), (2,""))
        self.assertEqual(native.evidence()["index_flag_counts"]["19"],2)
        self.assertEqual({k:v[1] for k,v in native.latest["TWSE","2330"].items()},
                         dict(total_buy_volume=17,total_sell_volume=19,cumulative_volume=10))

    def test_causal_join_and_generation(self):
        rec = Recording({})
        rec.native.reset()
        value = Obj(MarketType="TWSE", StkCode="2330")
        for i, flag in enumerate(FLAGS):
            value.IndexFlag, value.Value = flag, float(12+i)
            rec.native.receive(value, (100+i, ""))
        def row(t, stock="2330", market="TWSE"):
            return rec.fields(Obj(MarketType=market), dict(event_type="STOCK_TICK",
                              tick_type="0", deal_volume="1"), stock, (t,""))
        self.assertIsNone(row(101)["cumulative_volume"])
        self.assertEqual([row(102)[key] for key in FLAGS.values()], [12,13,14])
        self.assertIsNone(row(103, "2317")["total_buy_volume"])
        self.assertIsNone(row(104, market="TWSEODD")["total_sell_volume"])
        rec.native.reset()
        self.assertIsNone(row(105)["cumulative_volume"])

    def test_coverage_denominators_and_initial_gap(self):
        rec = Recording({})
        value = Obj(MarketType="TWSE", StkCode="2330")
        for t in range(101):
            if t == 1:
                for flag in (17,19,10):
                    rec.native.receive(Obj(**vars(value), IndexFlag=flag, Value=42), (t,""))
            rec.fields(value, dict(event_type="STOCK_TICK",tick_type="0",deal_volume="1"), "2330",(t,""))
            rec.fields(value, dict(event_type="BOOK"), "2330",(t,""))
        for field in FLAGS.values():
            self.assertEqual(rec.counts[field+"_expected"],101)
            self.assertEqual(rec.counts[field],100)
            self.assertEqual(rec.native.missing[field+"_NO_PRIOR_UPDATE"],1)

    def test_threshold_and_missing_data(self):
        native = NativeVolumes()
        types = dict(List={Obj:Batch}, WatchlistAll=Obj, Market=Obj(TWSE="TWSE"))
        native.subscribe(types, [Obj(stock_id="2330",market="TWSE")], lambda b: None, [])
        with_values = {f: 1.0 for f in FLAGS.values()}
        self.assertFalse(native_verified(native.evidence(), with_values))
        for flag in FLAGS:
            native.receive(Obj(IndexFlag=flag, StkCode="2330", MarketType="TWSE", Value=4.0), (1,""))
        for rate, valid in ((.99, False), (.99001, True), (None, False)):
            self.assertEqual(native_verified(native.evidence(), dict(with_values, cumulative_volume=rate)), valid)
        for bad in (float("nan"), 1.5, -5, float("inf")):
            native.receive(Obj(IndexFlag=flag, StkCode="2330", MarketType="TWSE", Value=bad), (2,""))
        self.assertEqual(native.counts["invalid"], 4)
        self.assertFalse(native_verified(native.evidence(), with_values))

    def test_stale_seal_stops_before_login_and_alerts(self):
        with TemporaryDirectory() as tmp, patch.object(auto_runner, "LOCK", Path(tmp)/"lock"), \
                patch.object(auto_runner, "_calendar", return_value=["20261214","20261215"]), \
                patch.object(auto_runner, "datetime") as dt, \
                patch.object(auto_runner, "latest_seal",return_value={"signal_date":"20261211"}), \
                patch.object(auto_runner, "_warning",return_value={"status":"mock"}) as alert, \
                patch.object(auto_runner, "_append") as log, \
                patch.object(auto_runner, "load_credentials") as login:
            dt.now.return_value = datetime(2026,12,15,8,50,tzinfo=ZoneInfo("Asia/Taipei"))
            self.assertEqual(auto_runner.main(), 1)
            self.assertIn("expected 20261214",alert.call_args.args[1])
            self.assertEqual(log.call_args.args[0]["failure_code"],"STAGE_A_PREFLIGHT_FAILED")
            login.assert_not_called()
