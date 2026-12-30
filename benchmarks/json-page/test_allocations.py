"""Synthetic fixtures only. No compiler, measured binary or Memcheck invocation."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("page_allocations", Path(__file__).with_name("allocations.py"))
allocation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(allocation)


def observation(args, expected, totals):
    calls, frees, size = totals
    log = (f"==123==   total heap usage: {calls:,} allocs, {frees:,} frees, {size:,} bytes allocated\n"
           "==123== ERROR SUMMARY: 0 errors from 0 contexts (suppressed: 0 from 0)\n")
    receipt = ("ALLOC " + " ".join(args[1:]) + "\n").encode("ascii")
    return SimpleNamespace(stdout=receipt + expected + b"\n", stderr=log.encode("ascii"))


def readings(slopes):
    base = dict(allocs=123, frees=122, bytes_allocated=2000000)
    rates = dict(zip(allocation.COUNTERS, slopes))
    return [(n, {key: base[key] + n * rates[key] for key in allocation.COUNTERS})
            for n in allocation.COUNTS]


def fixture():
    cell = {mode: readings((3, 3, 1000)) for mode in allocation.ARMS}
    cell["borrow"] = readings((0, 0, 0))
    cell["copy"] = readings((1, 1, 100))
    return cell


class AllocationTests(unittest.TestCase):
    def test_fixed_width_arguments_and_exact_page(self):
        plan = {allocation.arguments(kind, size, mode, count)
                for kind, size in allocation.page.CELLS
                for mode in allocation.ARMS for count in allocation.COUNTS}
        self.assertEqual(len(plan), 105)
        self.assertEqual({tuple(map(len, args)) for args in plan}, {(5, 1, 1, 3, 3)})
        args = allocation.arguments("page-plain", 0, "nested", 1)
        result = observation(args, b"[]", (1012, 1011, 1200345))
        parsed = allocation.parse_result(args, b"[]", result.stdout, result.stderr)
        self.assertEqual(parsed["totals"], dict(allocs=1012, frees=1011, bytes_allocated=1200345))
        for output in (result.stdout.replace(b"[]", b"{}"), result.stdout[:-1],
                       result.stdout.replace(b"001", b"005"), result.stdout + b"\n"):
            with self.assertRaises(ValueError):
                allocation.parse_result(args, b"[]", output, result.stderr)
        log = result.stderr
        for invalid in (b"", log + log, log.splitlines()[0], log.replace(b"1,012", b"1,12"),
                        log.replace(b"0 errors", b"1 errors"), log.replace(b"123== ERROR", b"456== ERROR")):
            with self.assertRaises(ValueError):
                allocation.parse_result(args, b"[]", result.stdout, invalid)

    def test_unequal_intervals_and_controls(self):
        result = allocation.calibrate(fixture(), 100)["nested"]
        self.assertEqual(result["per_document"], dict(allocs=3, frees=3, bytes_allocated=1000))
        self.assertEqual(result["fixed"], dict(allocs=123, frees=122, bytes_allocated=2000000))
        self.assertEqual([row["delta"]["allocs"] for row in result["intervals"]], [12, 24])
        for mode, rates in (("copy", (1, 1, 101)), ("copy", (0, 0, 0)), ("borrow", (1, 1, 100)),
                            ("fixed", (1, 0, 100)), ("nested", (1, 1, 99)), ("buffer", (0, 0, 0))):
            cell = fixture()
            cell[mode] = readings(rates)
            with self.assertRaises(ValueError):
                allocation.calibrate(cell, 100)

    def test_rejects_biased_overhead_and_bad_deltas(self):
        for key in allocation.COUNTERS:
            for affected in ((0,), (1,), (2,), (0, 1, 2)):
                cell = fixture()
                for index in affected:
                    cell["fixed"][index][1][key] += 1
                with self.assertRaises(ValueError):
                    allocation.calibrate(cell, 100)
        partial = fixture()
        partial.pop("copy")
        with self.assertRaises(ValueError):
            allocation.calibrate(partial, 100)
        sample = readings((1, 1, 10))
        for bad in (sample[:2], sample[::-1], [sample[0], sample[0], sample[2]], readings((-1, 0, 0))):
            with self.assertRaises(ValueError):
                allocation.derive(bad)

    def test_jsonl_keeps_every_raw_reading_and_no_timing_fields(self):
        pages = {(allocation.PROFILES[kind], f"{size:03d}"): allocation.page.expected_page(kind, size)
                 for kind, size in allocation.page.CELLS}

        def synthetic(command, **kwargs):
            args = command[-5:]
            _, profile, code, size, count = args
            expected = pages[(profile, size)]
            n = int(count)
            calls = 0 if code == "r" else n
            return observation(args, expected, (123 + calls, 122 + calls, 2000000 + calls * len(expected)))

        output = io.StringIO()
        with (patch.object(allocation.page, "BINARY", Path(__file__)),
              patch.object(allocation.page, "emit", return_value=b"VERIFIED\n"),
              patch.object(allocation, "identity", return_value={"binary_sha256": "0" * 64}),
              patch.object(allocation.subprocess, "run", side_effect=synthetic),
              patch.object(allocation.sys, "argv", ["allocations.py"]), redirect_stdout(output)):
            allocation.main()
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(rows[0]["type"], "allocation_manifest")
        self.assertEqual(rows[-1]["type"], "allocation_complete")
        self.assertEqual(rows[-1]["processes"], 105)
        raw = [row for row in rows if row["type"] == "allocation_raw"]
        self.assertEqual(len(raw), 105)
        self.assertEqual(len({tuple(row["arguments"]) for row in raw}), 105)
        self.assertEqual(sum(row["type"] == "allocation_delta" for row in rows), 35)
        self.assertTrue(all("metrics" not in row and "latencies_ns" not in row for row in rows))


if __name__ == "__main__":
    unittest.main()
