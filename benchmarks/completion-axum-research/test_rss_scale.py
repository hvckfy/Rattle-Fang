#!/usr/bin/env python3
"""Finite source/measurement/RSS projection controls only; no local process workloads."""
from collections import Counter
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import rss_measure as m
import rss_observe as o


class Design(unittest.TestCase):
    def test_equal_512_all_rates_and_six_arm_balance(self):
        self.assertEqual(m.RATES,(1000,4000,8000,12000,16000,20000))
        self.assertEqual([x[4] for x in m.CELLS],[512]*6)
        self.assertEqual([x[5] for x in m.CELLS],[16384,24576,49152,72704,96256,120832])
        for _,workload,delay,rate,clients,requests in m.CELLS:
            self.assertEqual((workload,delay),("mixed",20))
            self.assertGreaterEqual(requests/rate,6)
            self.assertEqual(requests%(2*clients),0)
            self.assertGreaterEqual(clients,rate*0.5*delay/1000)
        self.assertEqual(m.EXPECTED_SAMPLES,216)
        self.assertEqual(m.QUAL_SAMPLES,72)
        self.assertEqual(m.DIAG_SAMPLES,36)
        for column in zip(*m.SQUARE):
            self.assertEqual(set(column),set(range(6)))
        pairs=Counter((a,b) for row in m.SQUARE for a,b in zip(row,row[1:]))
        self.assertEqual(pairs,Counter({(a,b):1 for a in range(6) for b in range(6) if a!=b}))
        self.assertEqual(len(m.PRIOR_BINARIES),4)
        self.assertTrue(all(x["bytes"]>0 and len(x["sha256"])==64 for x in m.PRIOR_BINARIES.values()))

    def test_exact_flags_and_unchanged_timed_no_observer(self):
        placement={"server":[0,2],"client":[1,3]}
        for cell in m.CELLS:
            for arm in m.ARMS:
                d=m.diagnostic_for(cell,placement,arm)
                self.assertEqual(d["rate"],cell[3])
                self.assertFalse(d["trace"])
                self.assertFalse(any(k in d for k in ("sampling","memory_profile","adaptive_profile","fang_only")))
                command=m.run.server_command(Path("/stock"),d)
                expected=["--wait-ms=20","--mixed"] if m.system(arm)=="axum" else [
                    "--workers=64","--deferred","--wait-ms=20","--mixed"]
                self.assertEqual(command[1:],expected)


def qual_rows():
    return [{"phase":"qualification","cell":cell[0],"row":{"repetition":rep,"framework":arm},
             "validated":{"eligible_for_latency_comparison":True,"rate_met":True,"flags":[]}}
            for rep,cells,order in m.qualification_plan() for cell in cells for arm in order]


def comparison_rows(admitted):
    return [{"phase":"comparison","cell":cell[0],"row":{"repetition":rep,"framework":arm},
             "validated":{"eligible_for_latency_comparison":True,"rate_met":True,"flags":[],
                          "metrics":{"rps":float(100+10*m.SYSTEMS.index(m.system(arm)))}}}
            for rep,cells,order in m.plan_blocks() for cell in cells if cell[0] in admitted for arm in order]


class Eligibility(unittest.TestCase):
    def test_all_three_fixed_qualification_and_no_posthoc_rescue(self):
        q=qual_rows()
        yes=m.qualification_results(q)
        self.assertEqual(yes,{cell[0]:True for cell in m.CELLS})
        self.assertEqual(len(q),72)
        for cell in m.CELLS:
            rows=[r for r in q if r["cell"]==cell[0]]
            self.assertEqual(len(rows),12)
            self.assertEqual({r["row"]["framework"] for r in rows},set(m.ARMS))
        for bad in (q[:-1], [q[1],q[0],*q[2:]], q+[q[0]]):
            with self.assertRaises(ValueError):m.qualification_results(bad)
        q[0]["validated"]["flags"]=["client-cpu"]
        for sample in q:
            sample["validated"]["metrics"]={"client_cpu_us_per_request":20.0}
            sample["validated"]["load"]={"achieved_ratio":1.0}
        desc=m.qualification_diagnostics(q)
        self.assertEqual(desc[q[0]["cell"]][m.system(q[0]["row"]["framework"])]["flags"],{"client-cpu":1})
        self.assertEqual(desc[q[0]["cell"]][m.system(q[0]["row"]["framework"])]["client_cpu_us_per_request_range"],[20.0,20.0])
        outcome=m.qualification_results(q)
        refused=q[0]["cell"]
        self.assertFalse(outcome[refused])
        self.assertTrue(all(ok for name,ok in outcome.items() if name!=refused))
        admitted={name for name,ok in outcome.items() if ok}
        raw=comparison_rows(admitted)
        accepted=m.analyze(raw,outcome)
        self.assertEqual(accepted[refused]["status"],"prequalification-refused-no-timed-ranking")
        self.assertEqual(accepted[refused]["intervals"],{})
        self.assertEqual(accepted[refused]["samples"],0)
        for name in admitted:
            self.assertEqual(accepted[name]["status"],"measured-review-required")
        with self.assertRaises(ValueError):m.analyze(comparison_rows(m.CELL_NAMES),outcome)
        raw[0]["validated"]["flags"]=["tcp-noise"]
        bad=m.analyze(raw,outcome)[raw[0]["cell"]]
        self.assertEqual(bad["status"],"rate-missed-headroom-or-tcp-noise")
        self.assertEqual(bad["intervals"],{})
        self.assertEqual(bad["absolute_arm_medians"],{})
        self.assertEqual(m.analyze(raw[:-1],outcome)[raw[-1]["cell"]]["status"],"incomplete-or-wire-error")

    def test_headroom_and_worker_busy_are_explicit(self):
        load={"client_limits":[]}
        classes={"fast":{"late_limit":False,"slowest_percent_share":{"blocked":0.0}},
                 "waiting":{"late_limit":False,"slowest_percent_share":{"blocked":0.49}}}
        tcp={"ListenOverflows":0,"ListenDrops":0,"TCPSynRetrans":0,"RetransSegs":0}
        self.assertEqual(m.eligibility_flags(load,classes,0.89,tcp),[])
        self.assertEqual(m.eligibility_flags(load,classes,0.90,tcp),["server-no-headroom"])
        classes["waiting"]["slowest_percent_share"]["blocked"]=0.5
        tcp["RetransSegs"]=1
        self.assertEqual(m.eligibility_flags(load,classes,0.89,tcp),["waiting-worker-blocked-tail","tcp-noise"])

    def test_class_raw_order_and_wait_floor(self):
        raw={"latency_ns":[100,20_001_000,20_002_000,200],
             "fast_latency_ns":[100,200],"wait_latency_ns":[20_001_000,20_002_000],
             "late_ns":[1,2,2,180],"blocked_ns":[0,0,0,0],"dial_ns":[1,3,3,1],
             "cpu_ns":10,"elapsed_ns":30_000_000}
        indices=m.class_partition(raw,2,2)
        self.assertEqual(indices,{"fast":[0,3],"waiting":[1,2]})
        self.assertTrue(m.measured_class_load(raw,indices,20)["fast"]["late_limit"])
        raw["wait_latency_ns"].reverse()
        with self.assertRaises(ValueError):m.class_partition(raw,2,2)


def mapping(start,end,perms,name,rss=4,pss=3):
    header=f"{start:x}-{end:x} {perms} 00000000 00:00 0 {name}".rstrip()
    fields={"Size":(end-start)//1024,"Rss":rss,"Pss":pss,"Anonymous":rss,
            "Private_Clean":0,"Private_Dirty":rss,"Shared_Clean":0,"Shared_Dirty":0,"Swap":0}
    return header+"\n"+"\n".join(f"{key}: {value} kB" for key,value in fields.items())+"\nVmFlags: rd wr mr mw me ac sd\n"


class Memory(unittest.TestCase):
    def test_disjoint_vma_replay_no_addresses_or_paths(self):
        a=mapping(0x1000,0x3000,"rw-p","[heap]")
        b=mapping(0x3000,0x5000,"rw-p","",8,5)
        c=mapping(0x6000,0x8000,"r-xp","/private/fixture/elf",4,2)
        row=o.map_projection(a+b+c)
        self.assertEqual(row["total"]["Rss"],16384)
        self.assertEqual(row["total"]["Pss"],10240)
        self.assertEqual(row["categories"]["heap"]["mappings"],1)
        self.assertEqual(row["categories"]["private_anon_writable"]["Rss"],8192)
        self.assertEqual(row["categories"]["file_executable"]["Pss"],2048)
        self.assertNotIn("/private",repr(row))
        self.assertNotIn("start",repr(row))
        self.assertEqual(row["total"]["mappings"],3)
        for bad in (a+a, a.replace("Rss: 4 kB","Rss: 12 kB"),
                    a.replace("Pss: 3 kB","Pss: 9 kB"),
                    a.replace("Rss: 4 kB","Rss: 4 kB\nRss: 4 kB"),
                    a.replace("Private_Clean: 0 kB\n",""), "orphan\n"+a):
            with self.assertRaises(ValueError):o.map_projection(bad)

    def test_complete_whole_groups_and_no_missing_cpu(self):
        topo={str(i):{"core_id":str(i%2),"physical_package_id":"0",
                     "thread_siblings_list":"0,2" if i%2==0 else "1,3"} for i in range(4)}
        self.assertTrue(o.complete_whole_cores(topo,{"server":[0,2],"client":[1,3]}))
        self.assertFalse(o.complete_whole_cores(topo,{"server":[0,1],"client":[2,3]}))
        bad=copy.deepcopy(topo);bad["0"]["thread_siblings_list"]="0,2,4"
        self.assertFalse(o.complete_whole_cores(bad,{"server":[0,2],"client":[1,3]}))
        self.assertEqual(o.parse_cpulist("0-2,4"),{0,1,2,4})
        with self.assertRaises(ValueError):o.parse_cpulist("0,0")

    def test_tcp_refusal(self):
        counters={name:{"status":"measured","value":2} for name in o.TCP_FIELDS}
        self.assertEqual(set(o.tcp_delta(counters,counters).values()),{0})
        bad=copy.deepcopy(counters);bad["RetransSegs"]["value"]=1
        with self.assertRaises(ValueError):o.tcp_delta(counters,bad)
        bad=copy.deepcopy(counters);bad["RetransSegs"]["status"]="unavailable"
        with self.assertRaises(ValueError):o.tcp_delta(counters,bad)


if __name__=="__main__":
    unittest.main()
