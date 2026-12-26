#!/usr/bin/env python3
"""Finite research-only measurement controls (hosted CI only)."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure


class MeasurementControls(unittest.TestCase):
    def test_exact_focused_96_sample_plan(self):
        zero=(("owned-zero","owned","mixed",0,2000,128,16384),)
        delayed=(
            ("owned-20-low","owned","mixed",20,1000,128,16384),
            ("owned-20-high","owned","mixed",20,4000,128,16384),
        )
        orders=(("base-1","head-1","head-2","base-2"),
                ("head-1","base-2","base-1","head-2"),
                ("base-2","head-2","head-1","base-1"),
                ("head-2","base-1","base-2","head-1"))
        self.assertEqual(measure.CELLS,zero+delayed)
        blocks=list(measure.plan_blocks())
        self.assertEqual(len(blocks),16)
        for rep in range(1,9):
            rotate=(rep-1)%2
            order=orders[(rep-1)%4]
            self.assertEqual(blocks[rep-1],("owned-immediate",rep,zero,order))
            self.assertEqual(blocks[8+rep-1],("owned-delayed",rep,delayed[rotate:]+delayed[:rotate],order))
        keys=[(phase,rep,c[0],arm) for phase,rep,cells,order in blocks for c in cells for arm in order]
        self.assertEqual(len(keys),96)
        self.assertEqual(len(set(keys)),96)

    def test_exact_base_only_qualification_and_no_partial_eligibility(self):
        plan=list(measure.qualification_plan())
        self.assertEqual(plan,[(1,measure.CELLS,("base-1","base-2")),
                               (2,measure.CELLS[1:]+measure.CELLS[:1],("base-2","base-1"))])
        rows=[{"phase":"qualification","cell":cell[0],"row":{"repetition":rep,"framework":arm},
               "validated":{"eligible_for_latency_comparison":True,"rate_met":True,"flags":[]}}
              for rep,cells,order in plan for cell in cells for arm in order]
        self.assertTrue(measure.qualification_complete(rows))
        self.assertFalse(measure.qualification_complete(rows[:-1]))
        self.assertFalse(measure.qualification_complete(rows[:-1]+[rows[0]]))
        self.assertFalse(measure.qualification_complete(list(reversed(rows))))
        for key,value in (("eligible_for_latency_comparison",False),("rate_met",False),
                          ("rate_met",None),("flags",["late-sends"]),("flags",["client-cpu"]),
                          ("flags",["tcp-noise"])):
            bad=copy.deepcopy(rows)
            bad[-1]["validated"][key]=value
            self.assertFalse(measure.qualification_complete(bad))
        wrong=copy.deepcopy(rows)
        wrong[-1]["row"]["framework"]="head-1"
        self.assertFalse(measure.qualification_complete(wrong))
        wrong=copy.deepcopy(rows)
        wrong[-1]["phase"]="owned-immediate"
        self.assertFalse(measure.qualification_complete(wrong))

    def test_exact_rate_and_flags(self):
        for cell in measure.CELLS:
            label, family, workload, delay, rate, clients, requests = cell
            d = measure.diagnostic_for(cell, {"server": [0, 1], "client": [2, 3]})
            self.assertEqual(d["deferred"], family == "owned")
            self.assertEqual(d["mixed"], family == "owned")
            self.assertEqual(d["wait_ms"], delay)
            self.assertEqual(d["requests"], requests)
            self.assertEqual(d["batch"], 16)
            self.assertEqual(d["rate"], rate)
            self.assertIs(type(d["rate"]), int)
            self.assertFalse(d["trace"])
        for wrong in (None, 0, 13000, 24000):
            bad = (*measure.OWNED_ZERO[0][:4], wrong, *measure.OWNED_ZERO[0][5:])
            with self.assertRaises(ValueError):
                measure.diagnostic_for(bad, {"server": [0, 1], "client": [2, 3]})
        self.assertEqual((measure.run.RATE_MET, measure.run.CLIENT_CPU_LIMIT,
                          measure.run.LATE_TAIL_LIMIT), (0.99, 0.9, 0.5))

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
                 "validated": {"eligible_for_latency_comparison": True, "rate_met": True,
                               "flags": [], "metrics": {"rps": 1000}}}
                for r in range(1, measure.REPETITIONS + 1) for arm in measure.ARMS]
        self.assertEqual(measure.analyze(rows)[label]["status"], "measured-review-required")
        self.assertEqual(measure.analyze(rows)[label]["intervals"]["rps"]["head_base"]["percent"], 0)
        self.assertEqual(measure.analyze(rows[:-1])[label]["status"], "incomplete-or-wire-error")
        self.assertEqual(measure.analyze(rows[:-1] + [rows[0]])[label]["status"], "incomplete-or-wire-error")
        wrong = copy.deepcopy(rows)
        wrong[-1]["phase"] = "owned-immediate"
        self.assertEqual(measure.analyze(wrong)[label]["status"], "incomplete-or-wire-error")
        wrong[-1]["cell"] = "unknown"
        with self.assertRaises(ValueError):
            measure.analyze(wrong)
        for key, value in (("eligible_for_latency_comparison", False), ("rate_met", False),
                           ("rate_met", None), ("flags", ["tcp-noise"]),
                           ("flags", ["client-cpu"]), ("flags", ["late-sends"])):
            rejected_rows = copy.deepcopy(rows)
            rejected_rows[-1]["validated"][key] = value
            rejected = measure.analyze(rejected_rows)[label]
            self.assertEqual(rejected["status"], "generator-limited-rate-missed-or-tcp-noise")
            self.assertEqual(rejected["intervals"], {})
        no_rate = copy.deepcopy(rows)
        del no_rate[-1]["validated"]["rate_met"]
        self.assertEqual(measure.analyze(no_rate)[label]["intervals"], {})

    def test_fixed_rate_and_generator_controls(self):
        requests, offered, elapsed = 100, 14000, 7142857
        raw = {"latency_ns": [100000] * requests, "blocked_ns": [0] * requests,
               "late_ns": [0] * requests, "dial_ns": [0] * requests,
               "elapsed_ns": elapsed, "cpu_ns": elapsed * 4 // 5,
               "heartbeat_ns": 100000, "heartbeat_expirations": 100}

        def measurement(value):
            return {"successes": requests, "load": measure.run.rate_metrics(value, offered, 2)}

        low = measure.fixed_load(raw, measurement(raw), offered, requests, 2)
        self.assertAlmostEqual(low["client_cpu_share"], 0.4)
        self.assertTrue(low["rate_met"])
        self.assertEqual(low["client_limits"], [])
        self.assertGreater(low["client_cpu_us_per_request"], 0)

        busy = dict(raw, cpu_ns=elapsed * 19 // 10)
        self.assertEqual(measure.fixed_load(busy, measurement(busy), offered, requests, 2)["client_limits"],
                         ["client-cpu"])
        late = dict(raw, late_ns=[60000] * requests)
        self.assertEqual(measure.fixed_load(late, measurement(late), offered, requests, 2)["client_limits"],
                         ["late-sends"])
        slow = dict(raw, elapsed_ns=2 * elapsed)
        self.assertFalse(measure.fixed_load(slow, measurement(slow), offered, requests, 2)["rate_met"])
        for wrong in (None, 0, 13000):
            with self.assertRaises(ValueError):
                measure.fixed_load(raw, measurement(raw), wrong, requests, 2)
        with self.assertRaises(ValueError):
            measure.fixed_load(raw, measurement(raw), offered, requests - 1, 2)
        with self.assertRaises(ValueError):
            measure.fixed_load(raw, measurement(raw), offered, requests, 3)
        wrong_load = measurement(raw)
        wrong_load["load"]["rate_met"] = False
        with self.assertRaises(ValueError):
            measure.fixed_load(raw, wrong_load, offered, requests, 2)
        no_load = {"successes": requests}
        with self.assertRaises(KeyError):
            measure.fixed_load(raw, no_load, offered, requests, 2)
        for key in ("heartbeat_ns", "late_ns", "cpu_ns"):
            broken = dict(raw)
            del broken[key]
            with self.assertRaises((ValueError, KeyError)):
                measure.fixed_load(broken, measurement(raw), offered, requests, 2)

if __name__ == "__main__":
    unittest.main()
