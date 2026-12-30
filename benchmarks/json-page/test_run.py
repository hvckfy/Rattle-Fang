"""Finite pure checks of the page oracle, plan and observation shape."""
import importlib.util
import itertools
from pathlib import Path
import math
import unittest

spec = importlib.util.spec_from_file_location("page_run", Path(__file__).with_name("run.py"))
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


class OracleTests(unittest.TestCase):
    def test_exact_quote_and_fixture(self):
        self.assertEqual(run.expected_page("page-plain", 0), b"[]")
        self.assertEqual(run.canonical('"\x00\n\t\\é'), '"\\"\\u0000\\u000a\\u0009\\\\é"')
        for profile in ("page-plain", "page-escaped"):
            page = run.oracle_value(profile, 100)
            self.assertEqual(len(page), 100)
            self.assertEqual(page[0]["data"]["data"][:2], "00")
            self.assertEqual(page[99]["data"]["data"][:2], "99")
            self.assertEqual(page[3]["idx"], -(1 << 63))
            self.assertEqual(page[4]["idx"], (1 << 63) - 1)
            self.assertEqual(page[0]["host"]["name"], "")
            self.assertTrue(all(len(row["data"]["data"].encode("utf-8")) == 750
                                for row in page))
        escaped = run.expected_page("page-escaped", 1)
        self.assertIn(b"\\u000a", escaped)
        self.assertIn(b"\\u0009", escaped)
        self.assertIn(b"\xc3\xa9", escaped)
        self.assertGreater(len(escaped), len(run.expected_page("page-plain", 1)))

    def test_emit_is_exact(self):
        expected = run.expected_page("page-plain", 0)
        self.assertEqual(run.parse_emit(b"[]\n2 8\n", expected)["output_capacity_bytes"], 8)
        for actual in (b"[] \n3 8\n", b"[]\n2 1\n", b"[]\n2 8\nextra\n",
                       b"[]\n2 x\n", b"[]\n2 8", b"{}\n2 8\n"):
            with self.assertRaises(ValueError):
                run.parse_emit(actual, expected)

    def test_ordinary_git_marker(self):
        self.assertEqual(run.git_blob(b"a"), "2e65efe2a145dda7ee51d1741299f848e5bf752e")


class PlanTests(unittest.TestCase):
    def test_fixed_complete_balanced_plan(self):
        schedule = list(run.schedule())
        self.assertEqual(len(schedule), 234)
        self.assertEqual(len(set(schedule)), len(schedule))
        for kind, size in run.CELLS:
            orders = []
            aa_orders = []
            for pair in range(6):
                orders.append(tuple(row[4] for row in schedule
                                    if row[:4] == ("primary", kind, size, pair)))
                if pair < 4:
                    aa = [row for row in schedule if row[:4] == ("aa", kind, size, pair)]
                    self.assertTrue(all(row[5] == "buffer" for row in aa))
                    aa_orders.append(tuple(row[4] for row in aa))
            self.assertEqual(set(orders), set(itertools.permutations(run.MAIN_ARMS)))
            self.assertEqual(aa_orders.count(("buffer-a", "buffer-b")), 2)
            self.assertEqual(aa_orders.count(("buffer-b", "buffer-a")), 2)
        for family in ("buffer", "fixed"):
            for kind, size in run.CELLS[1:]:
                orders = [tuple(row[4] for row in schedule
                                if row[:4] == ("growth-" + family, kind, size, pair))
                          for pair in range(4)]
                self.assertEqual(orders.count((family, family + "-grow")), 2)
                self.assertEqual(orders.count((family + "-grow", family)), 2)
        self.assertEqual(sum(row[0] == "component" for row in schedule), 40)
        self.assertTrue(all(row[2] > 0 and row[5] == "component"
                            for row in schedule if row[0] == "component"))


class SampleTests(unittest.TestCase):
    def valid(self):
        raw = list(range(1, run.OPERATIONS + 1))
        elapsed = sum(raw) + 10000
        metrics = {"latencies_ns": raw, "ops_per_s": run.OPERATIONS * 1e9 / elapsed,
                   "cpu_ns": 100000, "cpu_ns_per_op": 100000 / run.OPERATIONS,
                   "peak_rss_kib": 100}
        for q in (50, 55, 95, 99):
            metrics[f"p{q}_ns"] = raw[math.ceil(run.OPERATIONS * q / 100) - 1]
        return metrics, elapsed

    def test_valid(self):
        metrics, elapsed = self.valid()
        self.assertEqual(run.validate_sample(metrics, 300000, [1]), elapsed)

    def test_refusals(self):
        valid, _ = self.valid()
        for change in (
            {"cpu_ns": 0}, {"cpu_ns_per_op": 0},
            {"cpu_ns": 2000000, "cpu_ns_per_op": 2000000 / run.OPERATIONS},
            {"latencies_ns": valid["latencies_ns"][:-1]},
            {"latencies_ns": [0] + valid["latencies_ns"][1:]},
            {"p99_ns": 1}, {"ops_per_s": float("nan")},
            {"ops_per_s": 1}, {"ops_per_s": 1e12},
            {"peak_rss_kib": 0}, {"unexpected": 1},
        ):
            with self.assertRaises(ValueError):
                run.validate_sample({**valid, **change}, 300000, [1])
        with self.assertRaises(ValueError):
            run.validate_sample(valid, 300000, [])


if __name__ == "__main__":
    unittest.main()
