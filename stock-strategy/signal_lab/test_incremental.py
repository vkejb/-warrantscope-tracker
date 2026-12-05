import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from strategy_replay import SessionReader, replay


class IncrementalSessionTests(unittest.TestCase):
    def test_closing_auction_received_after_last_decision_updates_average(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/"20261203T005000Z_test"
            path.mkdir()
            (path/"watchlist.json").write_text('{"stocks":[]}')
            reader = SessionReader(path,"lots")
            reader.decision = reader.end + reader.interval
            tick = dict(stock_id="0050", quote_time="13:30:00.000", serial_no=1,
                        deal_price="98", deal_volume="10")
            reader._apply((("2026-12-03T05:30:02.000Z",0),"ticks",tick))
            self.assertEqual(reader.engine.vwaps["0050"].average,98)
            self.assertFalse(reader.engine.rows)
            self.assertFalse(reader.engine.observed)

    def test_gap_excludes_discontinuous_results(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/"20261202T005000Z_test"
            path.mkdir()
            (path/"watchlist.json").write_text('{"stocks":[]}')
            reader = SessionReader(path,"lots")
            first = "2026-12-02T09:00:00+08:00"
            gap = "2026-12-02T09:02:00+08:00"
            late = "2026-12-02T09:10:00+08:00"
            reader.gaps = [{"start_at":gap}]
            reader.engine.rows = [dict(signal_at=first,exited=first,net=5),
                                  dict(signal_at=first,side="SHORT",symbol="X",exited=late,net=8),
                                  dict(signal_at=late,exited=late,net=9)]
            reader.engine.challenger_entries.add(("X",first))
            result = reader.report()
            self.assertTrue(result["coverage_incomplete"])
            self.assertEqual([r["net"] for r in result["rows"]], [5,None])
            self.assertEqual([r["net"] for r in result["challenger_rows"]], [None])

    def test_late_benchmark_flush_replays_in_receipt_order(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/"20261202T005000Z_test"
            path.mkdir()
            (path/"watchlist.json").write_text(json.dumps({"stocks":[{"stock_id":"X","stock_name":"X"}]}))
            with gzip.open(path/"ticks.jsonl.gz","wb") as ticks, gzip.open(path/"market_context_ticks.jsonl.gz","wb") as market:
                def append(dest, symbol, sec):
                    stamp = f"2026-12-02T01:00:{sec:02}.000Z"
                    row = dict(stock_id=symbol, received_at=stamp,quote_time=f"09:00:{sec:02}",
                               deal_price=100,deal_volume=1,buy_price=99.9,sell_price=100,
                               in_out_flag="1",serial_no=sec)
                    dest.write(json.dumps(row).encode()+b"\n")
                    dest.flush()

                reader = SessionReader(path,"lots",follow=True)
                append(ticks,"X",10)
                reader.refresh()
                offset = reader.sources[0][0].offset
                self.assertFalse(reader.refresh())
                self.assertEqual(reader.sources[0][0].offset,offset)
                append(market,"0050",8)
                append(ticks,"X",13)
                reader.refresh()
                self.assertEqual(reader.report(),replay(path,"lots"))
                self.assertEqual(reader.engine.engine._states["X"].cumulative_volume,2)
                self.assertTrue(reader.report()["benchmark"])
