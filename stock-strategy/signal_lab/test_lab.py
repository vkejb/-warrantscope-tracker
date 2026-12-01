import gzip
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from lab import Stream, Symbol, report


class SignalTests(unittest.TestCase):
    def test_rearm_and_independent_lots(self):
        state, rows = Symbol(), []
        for t, price in [(0, 240), (60, 243), (61, 243), (62, 240), (63, 237), (64, 237),
                         (361, 245), (364, 235)]:
            state.tick(t, price-.1, price+.1, price, "X", "sample", rows, 0)
        self.assertEqual([r["side"] for r in rows[:2]], ["多","空"])
        self.assertEqual([(r["entered"],r["exited"]) for r in rows[:2]], [(61,361),(64,364)])
        self.assertTrue(all(r["net"] > 0 for r in rows[:2]))

    def test_missing_entry(self):
        state, rows = Symbol(), []
        for t, price in [(0,100), (60,99), (66,99)]:
            state.tick(t, price,price,price,"X","sample",rows,0)
        self.assertEqual(rows[0]["status"], "缺進場報價")
        self.assertIsNone(rows[0]["net"])

    def test_incremental_gzip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"ticks.gz"
            stream = Stream(path, {"X"})
            with gzip.open(path,"wb") as writer:
                writer.write(b'one\ntw')
                writer.flush()
                self.assertEqual(list(stream.lines()), [b'one'])
                writer.write(b'o\n')
            self.assertEqual(list(stream.lines()), [b'two'])
            self.assertTrue(stream.decoder.eof)

    def test_next_day_only(self):
        sessions = []
        for day in ("01","02","03"):
            rows = [dict(side="多",spread=i,move=.5,ts=i,net=1 if i<=15 else -1)
                    for _ in range(3) for i in range(31)]
            sessions.append(SimpleNamespace(rows=rows,date=day,streams=[],symbols={},closed=True))
        policies = [p[2] for p in report(sessions)["policies"] if p[1]=="多"]
        self.assertEqual(policies, ["全部訊號","全部訊號","價差 ≤ 15 bp"])


if __name__ == "__main__":
    unittest.main()
