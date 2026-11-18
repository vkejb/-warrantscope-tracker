import gzip
import json
from pathlib import Path
import tempfile
import unittest

from external_watchlist_decision_v02.forward_shadow import _events


class ForwardShadowTest(unittest.TestCase):
    def test_reads_flushed_gzip_before_writer_closes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "live.jsonl.gz"
            raw = path.open("wb")
            writer = gzip.GzipFile(fileobj=raw, mode="wb")
            writer.write((json.dumps({"stock_id": "4916", "value": 1}) + "\n").encode())
            writer.flush()
            raw.flush()
            try:
                self.assertEqual(_events(path, {"4916"})[0]["value"], 1)
            finally:
                writer.close()
                raw.close()


if __name__ == "__main__":
    unittest.main()
