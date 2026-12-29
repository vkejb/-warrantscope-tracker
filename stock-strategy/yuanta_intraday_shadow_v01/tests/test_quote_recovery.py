import contextlib
from datetime import datetime, timedelta
import gzip
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from yuanta_intraday_shadow_v01 import collector_main as collector
from yuanta_intraday_shadow_v01.collector import WatchItem, sha256_file
from yuanta_intraday_shadow_v01.quote_health import QuoteHealth, TAIPEI


class RecoveryTests(unittest.TestCase):
    def simulate(self, root, *, close_ok=True, resume=True, seconds=135, native=False):
        from yuanta_intraday_shadow_v01.g4_probe import Recording
        recording = Recording({}) if native else None
        at = datetime(2026, 12, 2, 9, 0, tzinfo=TAIPEI)
        elapsed = 0
        apis = []
        stamp = Mock(now=lambda tz: at + timedelta(seconds=elapsed))
        clock = Mock(monotonic=lambda: elapsed)
        stock = WatchItem("2330", "測試", 1, 1, "TWSE")
        cert = root/"fixture.pfx"
        cert.touch()
        def credentials():
            return dict(account="S12341234567", pfx=str(cert), pfx_password="x", trading_password="y")

        def login(types, *, on_response, **kwargs):
            api = Mock()
            api.handler = on_response
            if not close_ok:
                api.Close.side_effect = RuntimeError("close failed")
            if apis:
                self.assertTrue(apis[-1].Close.called and apis[-1].Dispose.called)
            apis.append(api)
            return api

        def step(seconds):
            nonlocal elapsed
            elapsed += seconds
            if len(apis) < 2 or not resume or not elapsed.is_integer():
                return
            now = stamp.now(TAIPEI)
            tick = SimpleNamespace(StkCode="2330",Time=SimpleNamespace(bytHour=9,bytMin=now.minute,
                                   bytSec=now.second,ushtMSec=0),SerialNo=int(elapsed),BuyPrice=10,
                                   SellPrice=11,DealPrice=10,DealVol=1,InOutFlag=1,Type=0)
            book = SimpleNamespace(StkCode="2330",IndexFlag="EMPTY",Value=0)
            if native:
                tick.MarketType = book.MarketType = "TWSE"
                from yuanta_intraday_shadow_v01.native_volumes import FLAGS
                for f in FLAGS:
                    raw = SimpleNamespace(StkCode="2330", MarketType="TWSE", IndexFlag=f, Value=25.0)
                    apis[-1].handler(2,0,"SubscribeWatchlistAll",0,raw,entry=recording.clock())
                apis[-1].handler(2,0,"SubscribeStockTick",0,tick,entry=recording.clock())
                apis[-1].handler(2,0,"SubscribeFiveTickA",0,book,entry=recording.clock())
                return
            apis[0].handler(2,0,"SubscribeStockTick",0,tick)
            apis[-1].handler(2,0,"SubscribeStockTick",0,tick)
            apis[-1].handler(2,0,"SubscribeFiveTickA",0,book)

        clock.sleep = step
        with (patch.object(collector,"time",clock), patch.object(collector,"datetime",stamp),
              patch.object(collector,"utc_now",side_effect=lambda: stamp.now(TAIPEI).isoformat()),
              patch.object(collector,"load_stage_a_watchlist",return_value=(
                  {"signal_date":"20261201","seal_hash":"a"*64},[stock],{})),
              patch.object(collector,"_connect_and_login",side_effect=login),
              patch.object(collector,"_vendor_subscription_lists",side_effect=lambda _,items,kind:[kind]),
              patch("yuanta_intraday_shadow_v01.native_volumes.subscription_lists",return_value=["flags"]),
              contextlib.redirect_stdout(io.StringIO())):
            code = collector.run({"Language":SimpleNamespace(UTF8=0)},seconds=seconds,runtime_dir=root,
                                 credentials=credentials(), recovery_credentials=credentials, compress=True, recording=recording)
        directory, = (root/"runs").iterdir()
        manifest = json.loads((directory/"run_manifest.json").read_bytes())
        health = json.loads((directory/"quote_health.json").read_bytes())
        self.assertEqual(manifest["status"], "PARTIAL_SESSION")
        self.assertEqual(manifest["artifacts"]["quote_health.json"], sha256_file(directory/"quote_health.json"))
        self.assertEqual(manifest["broker_order_calls"],0)
        self.assertEqual(manifest["stream_health"], health)
        for api in apis:
            api.SubscribeStockTick.assert_called_once_with("S12341234567","tick",0)
            api.SubscribeFiveTickA.assert_called_once_with("S12341234567","book",0)
        return code, apis, directory, health

    def test_native_stream_resubscribes_and_seals(self):
        with TemporaryDirectory() as temp:
            code, apis, folder, health = self.simulate(Path(temp), native=True)
            self.assertEqual(code, 0)
            self.assertEqual(health["attempts"][-1]["state"], "BOTH_STREAMS_RESUMED")
            for api in apis:
                api.SubscribeWatchlistAll.assert_called_once()
                api.UnSubscribeWatchlistAll.assert_called_once()
            with gzip.open(folder/"books.jsonl.gz","rt") as f:
                row = json.loads(next(f))
            self.assertEqual(row["watchlist_generation"], 2)
            self.assertEqual([row[k] for k in ("total_buy_volume","total_sell_volume","cumulative_volume")],
                             [25,25,25])

    def test_reconnect_resumes_and_old_callbacks_are_fenced(self):
        with TemporaryDirectory() as temp:
            code, apis, d, health = self.simulate(Path(temp))
            self.assertEqual((code,len(apis)),(0,2))
            self.assertIsNotNone(health["gaps"][0]["resumed_at"])
            with gzip.open(d/"ticks.jsonl.gz","rt") as f:
                ids = [json.loads(line)["serial_no"] for line in f]
            self.assertGreater(len(ids),10)
            self.assertEqual(ids,sorted(set(ids)))

    def test_uncertain_close_never_opens_replacement(self):
        with TemporaryDirectory() as temp:
            code, apis, _, health = self.simulate(Path(temp),close_ok=False)
            self.assertEqual((code,len(apis)),(1,1))
            self.assertIsNone(health["gaps"][0]["resumed_at"])

    def test_no_data_after_resubscribe_exhausts_budget(self):
        with TemporaryDirectory() as temp:
            code, apis, _, health = self.simulate(Path(temp),resume=False,seconds=350)
            self.assertEqual((code,len(apis)),(1,3))
            self.assertEqual(health["failure"], "QUOTE_RECOVERY_EXHAUSTED")
            self.assertEqual([a["state"] for a in health["attempts"]], ["NO_RECOVERY"]*2)
            self.assertIsNone(health["gaps"][0]["resumed_at"])

    def test_latency_counts_out_of_order_ticks_and_survives_reconnect(self):
        health = QuoteHealth(Path("."))
        receipt = "2026-12-03T01:25:00+00:00"
        tick = dict(serial_no=1, deal_volume="1", deal_price="30")
        for clock in ["09:24:59", "09:24:40", "09:24:55"]:
            health.observe_trade(dict(tick, quote_time=clock), receipt)
        self.assertEqual(health.latest_trade, "09:24:59")
        health.reset()
        health.observe_trade(dict(tick, quote_time="09:24:50", deal_volume="0"), receipt)
        self.assertEqual(health.latency_summary(), dict(valid_trade_callbacks=3, over_5_seconds=1,
                         maximum_seconds=20.0, delayed_by_receipt_minute={"09:25": 1}))

    def test_book_reads_only_the_matching_vendor_union(self):
        class Book:
            IndexFlag = "IndexFlag50"
            IndexFlag_50 = SimpleNamespace(**{f"{key}{level}": level for level in range(1, 6)
                                             for key in ("BuyPrice", "SellPrice", "BuyVol", "SellVol")})
            def __getattr__(self, key):
                raise AssertionError(key)
        result = collector._book_payload(Book())
        self.assertEqual(result["sell_volumes"], ["1", "2", "3", "4", "5"])
        self.assertEqual(set(result), {"index_flag", "buy_prices", "sell_prices", "buy_volumes", "sell_volumes"})

    def test_quiet_pair_recovers_early_only_after_both_streams_were_fresh(self):
        health = QuoteHealth(Path("."))
        start = datetime(2026, 12, 7, 9, tzinfo=TAIPEI)
        health.inspect(start, 0)
        now = start + timedelta(seconds=2)
        tick = dict(serial_no=1, deal_volume=1, deal_price=10, quote_time="09:00:02")
        health.observe_trade(tick, now.isoformat())
        health.inspect(now, 1)
        self.assertIsNone(health.inspect(now + timedelta(seconds=29), 1))
        self.assertEqual(health.inspect(now + timedelta(seconds=30), 1), "BOTH_STREAMS_SILENT")
        self.assertEqual(health.gap_start, now)
        health.reset()
        self.assertIsNone(health.inspect(now + timedelta(seconds=32), 1))
        self.assertIsNone(health.inspect(now + timedelta(seconds=65), 1))

    def test_late_ticks_in_transit_are_distinguished_from_silence(self):
        health = QuoteHealth(Path("."))
        start = datetime(2026, 12, 7, 9, tzinfo=TAIPEI)
        health.inspect(start, 0)
        tick = dict(serial_no=1, deal_volume=1, deal_price=10, quote_time="09:00:02")
        for second in [2, 34, 36]:
            now = start + timedelta(seconds=second)
            health.observe_trade(tick, now.isoformat())
            with patch("builtins.print") as warn:
                self.assertIsNone(health.inspect(now, 1))
                self.assertEqual(warn.call_count, int(second == 34))
        self.assertEqual(health.inspect(start + timedelta(seconds=95), 2), "STALE_TRADES")

    def test_preopen_and_closing_auction_do_not_trigger(self):
        health = QuoteHealth(Path("."))
        for hour,minute in [(8,50),(8,59),(13,25),(13,29)]:
            self.assertIsNone(health.inspect(datetime(2026,12,2,hour,minute,tzinfo=TAIPEI),0))
        self.assertIsNone(health.started)

    def test_book_updates_do_not_hide_stale_trades(self):
        health = QuoteHealth(Path("."))
        t = datetime(2026,12,2,9,0,tzinfo=TAIPEI)
        health.latest_trade = "09:00:01"
        self.assertIsNone(health.inspect(t,0))
        self.assertEqual(health.inspect(t+timedelta(seconds=100),123),"STALE_TRADES")
