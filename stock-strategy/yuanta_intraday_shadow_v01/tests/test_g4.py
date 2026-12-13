from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zoneinfo import ZoneInfo

from expanded_shadow_universe_v01.universe import ExpandedWatchItem
from yuanta_intraday_shadow_v01.collector import AppendOnlyRun, WatchItem, canonical_bytes
from yuanta_intraday_shadow_v01.g4_probe import Recording, InstrumentedShadow, clock
from yuanta_intraday_shadow_v01.g4_disposition import parse
from yuanta_intraday_shadow_v01.g4_audit import publish, distribution


class ProbeTests(unittest.TestCase):
    def test_market_and_units(self):
        r = Recording({"TWSE": dict(status="OK", active=[["2330"]], unknown=[])})
        book = dict(index_flag="IndexFlag50", event_type="FIVE_LEVEL",
                    buy_volumes=["2"]*5, sell_volumes=["1"]*5)
        fields = r.fields(SimpleNamespace(MarketType="TWSEODD"), book, "2330", clock())
        self.assertEqual((fields["board"], fields["disposition"]), ("ODD", "YES"))
        self.assertEqual(fields["depth5_buy_sum"], 10)
        self.assertIsNone(fields["total_buy_volume"])
        self.assertIsNone(fields["total_sell_volume"])
        tick = dict(event_type="STOCK_TICK", tick_type="0", deal_volume="12")
        raw = SimpleNamespace(MarketType="TWOTC", TotalVol=145)
        fields = r.fields(raw, tick, "1234", clock())
        self.assertEqual(fields["disposition"], "UNKNOWN")
        self.assertEqual((fields["observed_tick_sum"], fields["cumulative_volume"]), (12, 145))
        self.assertEqual(r.fields(SimpleNamespace(MarketType="?"), tick, "1234", clock())["board"], "UNKNOWN")

    def test_notices(self):
        t = dict(title="115/08/16 ~ 115/12/14", fields=["證券代號","公布日期","處置起訖時間","處置內容"],
                 data=[["", "115/12/01", "", "本日無處置資料"],
                       ["1111", "115/12/10", "", ""],
                       ["2222", "115/12/10", "115/12/11 ~ 115/12/14", ""]])
        self.assertEqual(parse(t, date(2026,8,16), date(2026,12,14)),
                         ([["2222","20261210","20261211","20261214"]], ["1111"]))
        with self.assertRaises(ValueError):
            parse(t, date(2026,8,16), date(2026,12,15))

    def test_offline_session(self):
        with TemporaryDirectory() as tmp:
            stocks = [WatchItem(str(1000+i), "T", i, i/100, "TWSE") for i in range(1,31)]
            expanded = [ExpandedWatchItem("2330","T","TWSE",1,100.,1000000,100000000.,"","24")]
            run = AppendOnlyRun(Path(tmp), dict(signal_date="20260921", seal_hash="a"*64),
                                stocks, dict(audit_sha256="b"*64), expanded_items=expanded,
                                expanded_seal=dict(signal_date="20260921", seal_hash="c"*64,
                                                   policy=dict(policy_id="TEST")))
            r = Recording({})
            obs = InstrumentedShadow(r)
            obs.start(run_dir=run.run_dir, run_id=run.run_id, expanded_items=expanded)
            at = datetime(2026,11,12,9,15,30,tzinfo=ZoneInfo("Asia/Taipei"))
            # Supply a previous selection from a different scheduling callback.
            obs.current = dict(callback_seq=1, stock_id="2330", callback_monotonic_ns=clock()[0],
                               callback_utc=clock()[1], _queued=clock())
            obs.dequeue = clock()
            obs.evaluation = obs.trigger = clock()
            obs.grid = (at-timedelta(minutes=3)).isoformat()
            obs._write("SHADOW_SIGNAL_SELECTED", stock_id="2330")
            obs._next_decision = at
            obs._selected = dict(stock_id="2330", stock_name="T", decision_time=at-timedelta(minutes=3),
                                 entry_price=50., quantity=3000, rs_challenger_passed=True,
                                 continuation_due_at=at)
            data = obs._data["2330"]
            data["ticks"].append(dict(time=at,bid=51.,ask=51.1))
            data["books"].append(dict(time=at,buy_prices=[51.],buy_volumes=[10],
                                      sell_prices=[51.1],sell_volumes=[10]))
            event = dict(stock_id="2330", event_type="STOCK_TICK", received_at=(at+timedelta(seconds=1)).isoformat(),
                         tick_type="0", deal_volume="1", deal_price="51", quote_time="09:15:31.000",
                         buy_price="51", sell_price="51.1", serial_no=12, in_out_flag="1")
            event.update(r.fields(SimpleNamespace(MarketType="TWSE"), event, "2330", clock()))
            run.append("expanded_ticks", event)
            self.assertTrue(obs.offer("expanded_ticks", event))
            for p in obs.close()+[r.seal(run.run_dir)]:
                run.register_artifact(p)
            self.assertNotIn("_queued", event)
            manifest = run.finalize(status="COMPLETE", started_at="a", ended_at="b")
            session = dict(source_manifest_hash=manifest["manifest_hash"], source_run_id=run.run_id,
                           session_date="20261112", coverage_status="FULL_SESSION")
            partial = dict(session, coverage_status="PARTIAL_SESSION")
            partial["analysis_hash"] = sha256(canonical_bytes(partial)).hexdigest()
            with self.assertRaises(ValueError):
                publish(run.run_dir, partial)
            session["analysis_hash"] = sha256(canonical_bytes(session)).hexdigest()
            result = publish(run.run_dir, session)
            self.assertEqual(result["recording"], "NOT_READY")
            self.assertEqual(result["local_timing"], "OBSERVED", result)
            self.assertEqual(result["latency_ms"]["decision_to_mock_boundary"]["n"], 1)
            self.assertEqual(result["counters"]["broker_order_calls"], [0,0])
            self.assertEqual(result["drop_rate"], 0)
            self.assertEqual(obs.traces[-1]["mock"]["mode"], "SHADOW_ONLY")
            with self.assertRaises(FileExistsError):
                publish(run.run_dir, session)
            (run.run_dir/"g4_traces.json").write_text("{}")
            with self.assertRaises(ValueError):
                publish(run.run_dir, session)

    def test_empty_and_rank(self):
        self.assertIsNone(distribution([])["p90"])
        self.assertEqual(distribution([0, 100, 251])["p90"], 251)
