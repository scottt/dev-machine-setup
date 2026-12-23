import runpy
import unittest
from pathlib import Path

tool = runpy.run_path(str(Path(__file__).with_name("correlate")))


class Correlation(unittest.TestCase):
    def test_boundary(self):
        rows = tool["commits"]([dict(MESSAGE="event=caller_complete operation=oauth_refresh "
                                   "commit_ms=100 resume_ms=30 tx_end=committed secret=NO",
                                   __MONOTONIC_TIMESTAMP="2080000", __REALTIME_TIMESTAMP="1000")])
        spans, blocks, gaps, _ = tool["parse_trace"]([{"MESSAGE": msg} for msg in [
            "block 1 10 0 1000000 2000000 0 0 0", "block 2 5 1 0 4000000 1000000 1 1",
            "sync 1950000000 2040000000 80000000 0 0 0 70000000",
            "sync 2053000000 2055000000 0 0 0 0 0", "sync invalid"]])
        row, = tool["correlate"](rows, spans, blocks)
        self.assertEqual(gaps, 1)
        self.assertEqual((row["sync_count"], row["sync_ms"], row["io_sleep_ms"]), (1, 90, 70))
        self.assertEqual((row["observed_seconds"], row["writes"], row["max_service_ms"],
                          row["lost"]), (2, 15, 4, 1))
        self.assertNotIn("NO", str(row))

    def test_missing(self):
        row, = tool["correlate"]([(1000000000, 1100000000, "now", "other")], [], {})
        self.assertEqual((row["sync_count"], row["observed_seconds"]), (0, 0))
        self.assertNotIn("sync_ms", row)
        self.assertNotIn("max_flush_ms", row)
