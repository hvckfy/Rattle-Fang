#!/usr/bin/env python3
"""Finite design/raw/eligibility controls; no real benchmark is run here."""
from collections import Counter
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure as m


class Design(unittest.TestCase):
    def test_exact_balance_and_one_run_per_arm(self):
        self.assertEqual(len(m.ARMS), 6)
        for column in zip(*m.SQUARE):
            self.assertEqual(set(column), set(range(6)))
        pairs = Counter((left,right) for row in m.SQUARE for left,right in zip(row,row[1:]))
        self.assertEqual(pairs, Counter({(a,b):1 for a in range(6) for b in range(6) if a!=b}))
        self.assertEqual(m.EXPECTED_SAMPLES, 72)
        self.assertEqual(m.QUAL_SAMPLES, 8)
        self.assertEqual([cell[3] for cell in m.CELLS], [1000,4000])
        roster = [(rep,cell[0],arm) for rep,cells,order in m.plan_blocks() for cell in cells for arm in order]
        self.assertEqual(len(roster), len(set(roster)))
        self.assertEqual(len(roster), m.EXPECTED_SAMPLES)

    def test_only_stock_flags_per_system(self):
        from pathlib import Path
        placement = {"server":[0,1],"client":[2,3]}
        for cell in m.CELLS:
            for arm in m.ARMS:
                diagnostic = m.diagnostic_for(cell,placement,arm)
                command = m.run.server_command(Path("/stock"),diagnostic)
                expected = ["--wait-ms=20","--mixed"] if m.system(arm)=="axum" else [
                    "--workers=64","--deferred","--wait-ms=20","--mixed"]
                self.assertEqual(command[1:],expected)
        with self.assertRaises(ValueError):
            m.diagnostic_for(m.CELLS[0],placement,"other")

    def test_ordered_worker_class_and_late_limit(self):
        # worker 0 fast/wait, worker 1 wait/fast; cumulative raw worker order.
        raw={"latency_ns":[100,20_001_000,20_002_000,200],
             "fast_latency_ns":[100,200],"wait_latency_ns":[20_001_000,20_002_000],
             "late_ns":[1,2,2,180],"blocked_ns":[0,0,0,0],"dial_ns":[1,3,3,1],
             "cpu_ns":10,"elapsed_ns":30_000_000}
        indices=m.class_partition(raw,2,2)
        self.assertEqual(indices,{"fast":[0,3],"waiting":[1,2]})
        load=m.measured_class_load(raw,indices,20)
        self.assertTrue(load["fast"]["late_limit"])
        self.assertFalse(load["waiting"]["late_limit"])
        self.assertEqual(load["fast"]["requests"],2)
        bad=copy.deepcopy(raw);bad["fast_latency_ns"].reverse()
        with self.assertRaises(ValueError):m.class_partition(bad,2,2)
        for key,value in (("late_ns",[1,2,2,True]),("late_ns",[1,2,2,-1]),
                          ("dial_ns",[1,20_000_000,3,1]),("blocked_ns",[0]),("cpu_ns",False)):
            bad=copy.deepcopy(raw);bad[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                m.measured_class_load(bad,indices,20)


def rows():
    return [{"phase":"comparison","cell":cell[0],
             "row":{"repetition":rep,"framework":arm},
             "validated":{"eligible_for_latency_comparison":True,"rate_met":True,"flags":[],
                          "metrics":{"rps":float(100+10*m.SYSTEMS.index(m.system(arm)))}}}
            for rep,cells,order in m.plan_blocks() for cell in cells for arm in order]


class Eligibility(unittest.TestCase):
    def test_reject_any_flag_and_incomplete_cell(self):
        good=rows()
        accepted=m.analyze(good)
        self.assertTrue(all(c["status"]=="measured-review-required" for c in accepted.values()))
        for value in accepted.values():
            self.assertEqual(set(value["intervals"]["rps"]),{
                "owned_vs_base","owned_vs_axum","base_vs_axum","base_copies","owned_copies","axum_copies"})
            self.assertAlmostEqual(value["intervals"]["rps"]["owned_vs_base"]["percent"],10)
            self.assertAlmostEqual(value["intervals"]["rps"]["owned_copies"]["percent"],0)
        for field,bad in (("eligible_for_latency_comparison",False),("rate_met",False),
                          ("flags",["fast-late-sends"]),("flags",["tcp-noise"])):
            mutant=copy.deepcopy(good)
            mutant[0]["validated"][field]=bad
            refusal=m.analyze(mutant)[mutant[0]["cell"]]
            self.assertEqual(refusal["status"],"generator-limited-rate-missed-or-tcp-noise")
            self.assertEqual(refusal["intervals"],{})
            self.assertEqual(refusal["absolute_arm_medians"],{})
        self.assertEqual(m.analyze(good[:-1])[good[-1]["cell"]]["status"],"incomplete-or-wire-error")
        self.assertEqual(m.analyze(good+[good[0]])[good[0]["cell"]]["status"],"incomplete-or-wire-error")

    def test_qualification_requires_all_eight_ordered_eligible(self):
        q=[{"phase":"qualification","cell":cell[0],"row":{"repetition":r,"framework":arm},
            "validated":{"eligible_for_latency_comparison":True,"rate_met":True,"flags":[]}}
           for r,cells,order in m.qualification_plan() for cell in cells for arm in order]
        self.assertTrue(m.qualification_complete(q))
        self.assertFalse(m.qualification_complete(q[:-1]))
        self.assertFalse(m.qualification_complete([q[1],q[0],*q[2:]]))
        q[0]["validated"]["flags"]=["client-cpu"]
        self.assertFalse(m.qualification_complete(q))


if __name__=="__main__":
    unittest.main()
