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

    def test_excludes_neighboring_syncs(self):
        spans = [(a, b, 0, 0, 0, 0, 0) for a, b in [
            (982000000, 999999999), (999000000, 1099000000),
            (1101000000, 1118000000)]]
        row, = tool["correlate"]([(1000000000, 1100000000, "now", "other")], spans, {})
        self.assertEqual(row["sync_count"], 1)
        self.assertEqual(row["sync_ms"], 99)
        self.assertEqual(row["seconds"], 1)

    def test_clip_and_union_with_concurrent_threads(self):
        spans = [(a, b, 10000000, 0, 0, 0, 0) for a, b in [
            (900000000, 1060000000), (1030000000, 1070000000),
            (1090000000, 1200000000)]]
        row, = tool["correlate"]([(1000000000, 1100000000, "now", "other")], spans, {})
        self.assertEqual((row["sync_count"], row["complete_spans"]), (3, 1))
        self.assertEqual((row["sync_ms"], row["log_ms"]), (80, 10))

    def test_clock_overlaps_and_controls(self):
        lines = [{"MESSAGE": x} for x in (
            "create 1000000000 1002000000 1500000",
            "write 1002000000 1010000000 7500000 5000000",
            "write 1010000000 1011000000 0 0",
            "write 1011000000 1012000000 0 0",
            "write 1012000000 1013000000 0 0",
            "test_write 1000000000 1010000000 0 0",
            "offcpu 1003000000 1008000000 1009000000",
            "offcpu 1012000000 0 1015000000",
            "sync 1014000000 1030000000 15000000 0 0 0 0")]
        events = tool["intervals"](lines)
        row, = tool["clock_rows"]([dict(__MONOTONIC_TIMESTAMP="1031000",
            __REALTIME_TIMESTAMP="1000", MESSAGE="event=caller_complete "
            "operation=prepare_webhook_compaction tx_end=committed "
            "resume_ms=1 commit_ms=16 tx_body_ms=14 clock_write_ms=13")], events)
        self.assertEqual(row["candidate_journal_ms"], 13)
        self.assertEqual(row["clock_overlap"], dict(create_ms=2, btrfs_create_ms=1.5,
                         write_ms=11, buffered_ms=7.5, balance_dirty_pages_ms=5,
                         blocked_ms=5, runnable_ms=1, offcpu_ms=7, unknown_ms=1))
        self.assertEqual(row["commit_overlap"]["sync_ms"], 16)
        self.assertNotIn("sync_ms", row["clock_overlap"])

    def test_missing_bucket_suppresses_attribution(self):
        line = dict(__MONOTONIC_TIMESTAMP="5090000", __REALTIME_TIMESTAMP="1000",
                    MESSAGE="event=caller_complete operation=prepare_webhook_compaction "
                    "tx_end=committed resume_ms=0 commit_ms=50 tx_body_ms=40 clock_write_ms=39")
        blocks = {i: (0,)*7 for i in range(3, 7)}
        good, = tool["clock_rows"]([line], [], blocks)
        self.assertEqual(good["coverage"], "buckets_present")
        for value in (None, (0,)*6+(1,)):
            if value is None:
                del blocks[5]
            else:
                blocks[5] = value
            partial, = tool["clock_rows"]([line], [], blocks)
            self.assertEqual(partial["coverage"], "incomplete")
            self.assertNotIn("clock_overlap", partial)
            self.assertNotIn("commit_overlap", partial)

    def test_journal_loss_is_independent_of_kernel_loss(self):
        blocks = {3: (0,)*7, 6: (0,)*6+(4,)}
        notices = [{"MESSAGE": f"Suppressed {n} messages from test.service"} for n in (8, 19)]
        self.assertEqual(tool["coverage"](blocks, notices),
                         dict(blocks=2, lost=4, missing_seconds=2, journal_suppressed=27))
        self.assertIsNone(tool["coverage"]({}, [])["missing_seconds"])

    def test_zero_byte_writes_are_separate_from_missing_and_lost(self):
        _, blocks, gaps, _ = tool["parse_trace"]([{"MESSAGE": line} for line in [
            "block 1 6 2 0 0 0 2 0", "block 2 4 2 0 0 0 1 3 5",
            "block 3 4 2 0 0 0 0 0 7", "block 4 0 0 0 0 0 0 0 0 0"]])
        self.assertEqual(gaps, 1)
        self.assertEqual(tool["coverage"](blocks, [])["lost"], 3)
        def window(start):
            return next(tool["correlate"]([(start*10**9, 4*10**9, "", "")], [], blocks))
        self.assertIsNone(window(1)["zero_byte_writes"])
        row = window(2)
        self.assertEqual((row["writes"], row["flushes"], row["zero_byte_writes"],
                          row["missing_timestamps"], row["lost"]), (8, 4, 12, 1, 3))

    def test_secondary_windows_and_shared_loss(self):
        lines = [{"MESSAGE": text} for text in [
            "block 1 7 2 0 0 0 0 3 0", "block_other 1 42 6 0 0 0 0 0 0",
            "block_other 2 42 6 0 0 0 0 0 0",
            "sync 1000000000 1003000000 0 0 0 0 0 2000000 1000000",
            "create 1000000000 1002000000 0 900000",
            "write 1000000000 1003000000 0 0 700000"]]
        spans, blocks, gaps, _ = tool["parse_trace"](lines, "block_other")
        self.assertEqual((gaps, list(blocks), blocks[1][0], blocks[1][6]), (1, [1], 42, 3))
        self.assertEqual(tool["parse_trace"](lines)[1][1][0], 7)
        row, = tool["correlate"]([(10**9, 2*10**9, "", "")], spans, blocks)
        self.assertEqual((row["xfs_sync_ms"], row["xfs_force_ms"]), (2, 1))
        detail = tool["breakdown"](tool["intervals"](lines), 10**9, 2*10**9)
        self.assertEqual((detail["xfs_create_ms"], detail["xfs_buffered_ms"]), (.9, .7))
