#!/usr/bin/env python3
"""Finite research-only measurement controls (hosted CI only)."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure


class MeasurementControls(unittest.TestCase):
    def test_exact_focused_128_sample_plan(self):
        ordinary = (
            ("default-plaintext", "ordinary", "plaintext", 0, None, 16, 65536),
            ("default-json", "ordinary", "json", 0, None, 16, 65536),
        )
        delayed = (
            ("owned-20-low", "owned", "mixed", 20, 1000, 128, 16384),
            ("owned-20-high", "owned", "mixed", 20, 4000, 128, 16384),
        )
        orders = (("base-1", "head-1", "head-2", "base-2"),
                  ("head-1", "base-2", "base-1", "head-2"),
                  ("base-2", "head-2", "head-1", "base-1"),
                  ("head-2", "base-1", "base-2", "head-1"))
        self.assertEqual(measure.CELLS, ordinary + delayed)
        blocks = list(measure.plan_blocks())
        self.assertEqual(len(blocks), 16)
        for rep in range(1, 9):
            rotate = (rep - 1) % 2
            order = orders[(rep - 1) % 4]
            self.assertEqual(blocks[rep - 1], ("ordinary-control", rep, ordinary[rotate:] + ordinary[:rotate], order))
            self.assertEqual(blocks[8 + rep - 1], ("owned-delayed", rep, delayed[rotate:] + delayed[:rotate], order))
        keys = [(phase, rep, c[0], arm) for phase, rep, cells, order in blocks for c in cells for arm in order]
        self.assertEqual(len(keys), 128)
        self.assertEqual(len(set(keys)), 128)

    def test_exact_rate_and_flags(self):
        for cell in measure.CELLS:
            label, family, workload, delay, rate, clients, requests = cell
            d = measure.diagnostic_for(cell, {"server": [0, 1], "client": [2, 3]})
            self.assertEqual(d["deferred"], family == "owned")
            self.assertEqual(d["mixed"], family == "owned")
            self.assertEqual(d["wait_ms"], delay)
            self.assertEqual(d["requests"], requests)
            self.assertEqual(d["batch"], 16)
            self.assertEqual(d.get("rate"), rate)
            self.assertFalse(d["trace"])

    def test_bad_tails_and_incomplete_pairs(self):
        for value in ([], [0], [1, -1], [True]):
            with self.assertRaises(ValueError):
                measure.tails(value)
        with self.assertRaises(ValueError):
            measure.interval([0] * (measure.REPETITIONS - 1))
        self.assertEqual(measure.interval([0] * measure.REPETITIONS)["percent"], 0)

    def test_missing_duplicate_wrong_phase_and_limited_never_get_intervals(self):
        label = "owned-20-low"
        rows = [{"phase": "owned-delayed", "cell": label,
                 "row": {"repetition": r, "framework": arm},
                 "validated": {"eligible_for_latency_comparison": True, "metrics": {"rps": 1000}}}
                for r in range(1, measure.REPETITIONS + 1) for arm in measure.ARMS]
        self.assertEqual(measure.analyze(rows)[label]["status"], "measured-review-required")
        self.assertEqual(measure.analyze(rows)[label]["intervals"]["rps"]["head_base"]["percent"], 0)
        self.assertEqual(measure.analyze(rows[:-1])[label]["status"], "incomplete-or-wire-error")
        self.assertEqual(measure.analyze(rows[:-1] + [rows[0]])[label]["status"], "incomplete-or-wire-error")
        wrong = copy.deepcopy(rows)
        wrong[-1]["phase"] = "ordinary-control"
        self.assertEqual(measure.analyze(wrong)[label]["status"], "incomplete-or-wire-error")
        wrong[-1]["cell"] = "unknown"
        with self.assertRaises(ValueError):
            measure.analyze(wrong)
        rows[-1]["validated"]["eligible_for_latency_comparison"] = False
        rejected = measure.analyze(rows)[label]
        self.assertEqual(rejected["status"], "generator-limited-rate-missed-or-tcp-noise")
        self.assertEqual(rejected["intervals"], {})

    def test_ordinary_cpu_scope_and_wrong_rate_flag(self):
        measurement = {"client_cpu": {"seconds": 0.8}, "server_cpu_window": {"seconds": 1.0}, "successes": 100}
        low = measure.ordinary_load({}, measurement, 2)
        self.assertEqual(low["client_cpu_share"], 0.4)
        self.assertIsNone(low["rate_met"])
        self.assertEqual(low["client_limits"], [])
        measurement["client_cpu"]["seconds"] = 1.9
        high = measure.ordinary_load({}, measurement, 2)
        self.assertEqual(high["client_limits"], ["client-cpu"])
        for bad in ({"heartbeat_ns": 100000}, {"cpu_ns": 1}, {"late_ns": [1]}):
            with self.assertRaises(ValueError):
                measure.ordinary_load(bad, measurement, 2)
        measurement["load"] = {}
        with self.assertRaises(ValueError):
            measure.ordinary_load({}, measurement, 2)


if __name__ == "__main__":
    unittest.main()
