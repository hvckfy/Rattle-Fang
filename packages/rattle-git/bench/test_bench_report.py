"""Pure reporting fixture checks; no repository, process or server execution."""

import json
import unittest

from bench_report import expected_stdout, pair_row, summarize


class ReportingTests(unittest.TestCase):
    def test_literal_fixture_rows_for_both_object_formats(self):
        for algorithm, width, old, folder in (
            ("sha1", 40, "489ce0f857e7634a0eb9f328265a3e91fad49f61", "f79e4b89ed542465ea985caa9534c3b24dd95203"),
            ("sha256", 64, "3205f9dd34b2fb2eddf26374f0f8e6496b264fb609dc1a9dc1341a19e0f1357d", "1616ae3191f56e8bb140e5237698efaf653e9ddce674704f44eb89274a4ebce7"),
        ):
            with self.subTest(algorithm=algorithm):
                first, tip = "1" * width, "2" * width
                records = expected_stdout(algorithm, "tree", first, tip, old).splitlines()
                self.assertEqual(len(records), 7)
                self.assertEqual(records[0], "6")
                self.assertEqual([row.split("\t")[-1] for row in records[1:]],
                                 ["empty", "folder", "limit", "link", "overflow", "payload"])
                self.assertEqual(records[2], f"040000\ttree\t{folder}\tfolder")
                self.assertTrue(all(len(row.split("\t")[2]) == width for row in records[1:]))
                self.assertEqual(expected_stdout(algorithm, "log", first, tip, old),
                                 f"2\n{tip}\tArchivist\t1700000000\tNext\n{first}\tArchivist\t1700000000\tInitial\n")
                self.assertEqual(expected_stdout(algorithm, "blob", first, tip, old), "1048576\n")
                with self.assertRaises(ValueError):
                    expected_stdout(algorithm, "tree", first, tip, "3" * width)

    def test_pair_keeps_order_units_and_both_raw_values(self):
        values = {"forge": (3.0, 1.0, 10), "package": (2.0, 0.0, 12)}
        row = pair_row(2, ["package", "forge"], values)
        self.assertEqual(row["pair"], 2)
        self.assertEqual(row["order"], ["package", "forge"])
        self.assertEqual(row["samples"]["package"], dict(wall_ms=2.0, cpu_ms=0.0, peak_rss_kib=12))
        self.assertEqual(json.loads(json.dumps(row, allow_nan=False)), row)
        with self.assertRaises(ValueError):
            pair_row(1, ["forge", "forge"], values)
        with self.assertRaises(ValueError):
            pair_row(1, ["forge", "package"], {"forge": (3, 1, 10)})

    def test_summary_retains_the_original_nearest_rank_and_units(self):
        results = [(float(n), 2.0, 200 + n) for n in range(1, 201)]
        self.assertEqual(summarize(results), dict(cpu_ms_op=2.0, p99_ms=198.0, peak_rss_kib=400))


if __name__ == "__main__":
    unittest.main()
