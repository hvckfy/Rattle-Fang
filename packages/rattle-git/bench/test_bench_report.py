"""Pure reporting fixture checks; no repository, process or server execution."""

from contextlib import nullcontext, redirect_stdout, redirect_stderr
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare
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


class ComparisonTests(unittest.TestCase):
    def test_compact_and_extended_defaults(self):
        compact = compare.options(["forge"])
        self.assertEqual((compact.raw, compact.rounds, compact.samples), (None, 1, 200))
        extended = compare.options(["forge", "--raw", "pairs.csv"])
        self.assertEqual((extended.rounds, extended.samples), (2, 100))
        with patch.object(Path, "exists", return_value=True), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                compare.options(["forge", "--raw-json", "taken.json"])

    def test_extended_csv_and_json_describe_the_same_order_and_measurements(self):
        args = compare.options(["forge", "--raw", "pairs.csv", "--rounds", "2", "--samples", "2"])
        job = (None, "sha1", "tree", "first", "tip", {"forge": 2, "package": 3}, None)
        out = io.StringIO()
        summary = io.StringIO()
        values = [((float(i), i / 2, 100 + i), None) for i in range(1, 9)]
        with patch.object(compare, "invoke", side_effect=values), redirect_stdout(summary):
            cells = list(compare.compare(None, args, csv.writer(out), job))
        self.assertEqual(len(summary.getvalue().splitlines()), 4)
        self.assertEqual(len(cells), 2)
        raw = list(csv.reader(io.StringIO(out.getvalue())))
        self.assertEqual(len(raw), 8)
        for i, row in enumerate(raw):
            run, pair, position = map(int, row[4:7])
            self.assertEqual((run, pair, position), (i // 4, (i // 2) % 2, i % 2))
            entry = cells[run]["pairs"][pair]
            side = ("forge", "package")[(pair + run + position) % 2]
            self.assertEqual((entry["pair"], entry["order"][position]), (pair + 1, side))
            self.assertEqual(row[7], side)
            self.assertEqual(int(row[8]), cells[run]["git_execs"][side])
            self.assertEqual(tuple(map(float, row[9:])), values[i][0])
            self.assertEqual(entry["samples"][side], dict(wall_ms=float(row[9]),
                             cpu_ms=float(row[10]), peak_rss_kib=int(row[11])))

    def test_trace_rejects_equal_length_wrong_bytes(self):
        result = subprocess.CompletedProcess([], 0, stdout=b"wrong\n", stderr=b'execve("/usr/bin/git") = 0')
        with (patch.object(compare.tempfile, "TemporaryDirectory", return_value=nullcontext("scratch")),
              patch.object(compare.subprocess, "run", return_value=result) as run):
            with self.assertRaisesRegex(RuntimeError, "synthetic result differs"):
                compare.invoke("read", Path("repo"), "forge", "log", "first", "tip", b"right\n", True)
            self.assertEqual(run.call_args.args[0][-1], "verify-fixture")


if __name__ == "__main__":
    unittest.main()
