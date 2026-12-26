"""Finite hosted-only exact Phase A schedule, class, clock and eligibility controls."""
import copy
import os
from pathlib import Path
import platform
import select
import subprocess
import sys
import time
import unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import phase_a_measure as measure
import phase_a_host as host
import phase_a_prior as prior


class PhaseAControls(unittest.TestCase):
    def test_exact_ordered_mixed_partition_and_class_components(self):
        raw={"latency_ns":[100,200,300,400,500,600,700,800],
             "fast_latency_ns":[100,300,600,800],"wait_latency_ns":[200,400,500,700],
             "blocked_ns":[0]*8,"late_ns":[1,2,3,4,5,6,7,8],"dial_ns":[0]*8}
        indices=measure.compare_class_arrays(raw,2,4)
        self.assertEqual(indices,{"fast":[0,2,5,7],"waiting":[1,3,4,6]})
        result=measure.class_components(raw,indices)
        self.assertEqual(result["fast"]["slowest_percent_share"]["late"],0.01)
        self.assertEqual(result["waiting"]["slowest_percent_share"]["late"],0.01)
        # Exact class sequence, not merely a sorted multiset.
        for broken in ({**raw,"fast_latency_ns":[300,100,600,800]},
                       {**raw,"wait_latency_ns":[200,400,700,500]}):
            with self.assertRaises(ValueError):measure.compare_class_arrays(broken,2,4)
        ready={"elapsed_ns":1000,"connections":1,"latency_ns":[100],"errors":[],"fast_latency_ns":[100]}
        self.assertEqual(measure.phase_wire(ready,1,1,1,0)["classes"]["fast"]["count"],1)
        with self.assertRaises(ValueError):measure.phase_wire({**ready,"wait_latency_ns":[]},1,1,1,0)
        delayed={"elapsed_ns":30_000_000,"connections":2,"latency_ns":[100,20_000_000],
                 "errors":[],"fast_latency_ns":[100],"wait_latency_ns":[20_000_000]}
        self.assertEqual(measure.phase_wire(delayed,2,1,16,0)["classes"]["waiting"]["min_ms"],20)
        early={**delayed,"latency_ns":[100,18_999_999],"wait_latency_ns":[18_999_999]}
        with self.assertRaises(ValueError):measure.phase_wire(early,2,1,16,0)

    def test_old_and_new_exact_eligibility_all_boundaries(self):
        load={"client_limits":[],"rate_met":True,"achieved_ratio":1.0,
              "client_cpu_share":.1,"slowest_percent_share":{"late":.1}}
        cpu={"server_cpu_share_upper":.1,"proc_delta_ticks":150}
        comp={k:{"slowest_percent_share":{"late":.1,"blocked":.1}} for k in ("fast","waiting")}
        zeros={k:0 for k in host.TCP_FIELDS}
        self.assertEqual(measure.eligibility(load,cpu,comp,zeros,zeros),[])
        for values,flag in (({**load,"rate_met":False},"offered-rate-missed"),
                            ({**load,"achieved_ratio":.989},"offered-rate-missed"),
                            ({**load,"client_cpu_share":.90},"original-client-limit"),
                            ({**load,"client_cpu_share":.70},"client-no-headroom"),
                            ({**load,"slowest_percent_share":{"late":.50}},"original-late-limit")):
            self.assertIn(flag,measure.eligibility(values,cpu,comp,zeros,zeros))
        self.assertIn("server-no-headroom",measure.eligibility(load,{**cpu,"server_cpu_share_upper":.70},comp,zeros,zeros))
        self.assertIn("insufficient-independent-proc-tick-resolution",
                      measure.eligibility(load,{**cpu,"proc_delta_ticks":149},comp,zeros,zeros))
        for label in ("fast","waiting"):
            for field in ("late","blocked"):
                bad=copy.deepcopy(comp);bad[label]["slowest_percent_share"][field]=.25
                self.assertIn(label+"-"+field+"-tail",measure.eligibility(load,cpu,bad,zeros,zeros))
        noisy={**zeros,"RetransSegs":1}
        self.assertIn("measured-tcp-noise",measure.eligibility(load,cpu,comp,noisy,zeros))
        self.assertIn("warmup-tcp-noise",measure.eligibility(load,cpu,comp,zeros,noisy))

    def test_actual_fixed_N_and_williams_complete_cell(self):
        self.assertEqual((measure.CLIENTS,measure.COUNT,measure.COUNT//measure.CLIENTS,measure.RATE),(128,98304,768,4000))
        q=list(measure.qualifier_plan());m=list(measure.matched_plan())
        self.assertEqual(q,[("qualification",1,"base-1"),("qualification",1,"base-2"),
                            ("qualification",2,"base-2"),("qualification",2,"base-1")])
        self.assertEqual(len(m),32)
        for arm in measure.ARMS:
            self.assertEqual([sum(m[i][2]==arm for i in range(pos,len(m),4)) for pos in range(4)],[2]*4)
        rows=[{"phase":phase,"rep":rep,"arm":arm,"status":"eligible",
               "validated":{"eligible":True,"metrics":{"server_cpu_us_per_request":20.0 if arm.startswith("base") else 18.0}}}
              for phase,rep,arm in m]
        result=measure.analyze(rows)
        self.assertEqual(result["status"],"complete-qualified-phase-a-review-required")
        self.assertAlmostEqual(result["intervals"]["server_cpu_us_per_request"]["head_base"]["percent"],-10.0)
        rows[0]["status"]="load-refused"
        result=measure.analyze(rows)
        self.assertEqual(result["status"],"whole-phase-a-refused-no-comparison")
        self.assertNotIn("absolute_arm_medians",result);self.assertNotIn("intervals",result)
        qualifiers=[{"phase":phase,"rep":rep,"arm":arm,"status":"eligible","validated":{"eligible":True}}
                    for phase,rep,arm in q]
        self.assertTrue(measure.qualification_clean(qualifiers))
        qualifiers[1]["status"]="load-refused";self.assertFalse(measure.qualification_clean(qualifiers))
        with self.assertRaises(ValueError):measure.qualification_clean(qualifiers[:-1])

    def test_paced_due_actual_window_and_switches(self):
        due=(measure.COUNT-1)*1_000_000_000//measure.RATE
        self.assertEqual(measure.require_paced_elapsed(due,128,768,4000,due),due)
        for elapsed,outer in ((due-1,due),(due+1,due),(due,0)):
            with self.assertRaises(ValueError):measure.require_paced_elapsed(elapsed,128,768,4000,outer)
        placement={"server":[0,1],"client":[2,3]}
        value={"before":{"threads":67,"affinity":[0,1],"switches":100},
               "after":{"threads":67,"affinity":[0,1],"switches":101},"exact_stable_cohort":True}
        self.assertEqual(measure.validate_switches(value,placement),1)
        for broken in ({**value,"exact_stable_cohort":False},
                       {**value,"after":{**value["after"],"threads":66}},
                       {**value,"after":{**value["after"],"switches":99}},
                       {**value,"after":{**value["after"],"affinity":[0,2]}}):
            with self.assertRaises(ValueError):measure.validate_switches(broken,placement)

    def test_bounded_whole_phase_budget_and_prior_refusal(self):
        start=3_000_000_000_000
        last=start+(measure.MEASUREMENT_BUDGET_SECONDS-measure.FINAL_RESERVE_SECONDS-
                    measure.MAX_ROWS*measure.ROW_PLANNING_SECONDS)*1_000_000_000
        self.assertTrue(measure.budget_status(start,last,36,start)["prospective_fit"])
        self.assertFalse(measure.budget_status(start,last+1,36,start)["prospective_fit"])
        with self.assertRaises(ValueError):measure.budget_status(start,start,37,start)
        with self.assertRaises(ValueError):measure.budget_status(start,start,36,start+1)
        with self.assertRaises(ValueError):prior.verify_prior(b"{}",b"{}")

    def test_linux_process_clock_id_exact_profile_and_invalid_ids(self):
        for pid,expected in ((1,-14),(42,-342),((1<<28)-1,-2147483646)):
            clock=host.linux_process_clock_id(pid,"Linux","x86_64")
            self.assertEqual(clock,expected)
            host.verify_process_clock_id(pid,clock)
            for bad in (clock|4,clock|1,clock&~3,clock-8,-(1<<31)-1,0,True):
                with self.subTest(pid=pid,bad=bad),self.assertRaises(ValueError):
                    host.verify_process_clock_id(pid,bad)
        for args in ((0,"Linux","x86_64"),(-1,"Linux","x86_64"),(True,"Linux","x86_64"),
                     (1<<28,"Linux","x86_64"),(1,"Darwin","x86_64"),(1,"Linux","aarch64")):
            with self.assertRaises(ValueError):host.linux_process_clock_id(*args)

    def test_actual_hosted_linux_process_clock_id_kernel_controls(self):
        # This is a finite hosted CI control, not a benchmark. A real
        # exact child remains alive over both process clock samples.
        # Linux CPUCLOCK_SCHED selector is group CPU, not pthread.
        self.assertEqual(platform.system(),"Linux")
        self.assertEqual(platform.machine(),"x86_64")
        code=("import sys,time\n"
              "sys.stdout.buffer.write(b'READY\\n');sys.stdout.buffer.flush()\n"
              "assert sys.stdin.buffer.readline()==b'GO\\n'\n"
              "end=time.process_time_ns()+20_000_000\n"
              "while time.process_time_ns()<end: pass\n"
              "sys.stdout.buffer.write(b'WORK\\n');sys.stdout.buffer.flush()\n"
              "assert sys.stdin.buffer.readline()==b'STOP\\n'\n")
        with subprocess.Popen([sys.executable,"-I","-B","-u","-c",code],stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
            try:
                def marker(expected):
                    self.assertTrue(select.select([child.stdout],[],[],10)[0])
                    self.assertEqual(os.read(child.stdout.fileno(),64),expected)
                marker(b"READY\n")
                binary=Path(sys.executable).resolve()
                start=host.pid_start(Path("/proc")/str(child.pid))
                clock,res,hz=host.process_clock(child,binary,start)
                self.assertEqual(clock,host.linux_process_clock_id(child.pid,platform.system(),platform.machine()))
                self.assertGreater(res,0)
                self.assertLessEqual(res,1000)
                self.assertGreater(hz,0)
                for absent in ("clock_getres","clock_gettime_ns"):
                    with mock.patch.object(time,absent,None):
                        self.assertRaises(ValueError,host.process_clock,child,binary,start)
                before=time.clock_gettime_ns(clock)
                self.assertGreater(before,0)
                child.stdin.write(b"GO\n");child.stdin.flush()
                marker(b"WORK\n")
                after=time.clock_gettime_ns(clock)
                self.assertGreater(after,before)
                self.assertEqual(host.process_clock(child,binary,start),(clock,res,hz))
                # The Linux ABI explicitly reserves lowbits 111; neither
                # resolution nor time read may treat it as a valid clock.
                self.assertRaises(OSError,time.clock_getres,clock|7)
                self.assertRaises(OSError,time.clock_gettime_ns,clock|7)
                child.stdin.write(b"STOP\n");child.stdin.flush()
                out,err=child.communicate(timeout=10)
                self.assertEqual((child.returncode,out,err),(0,b"",b""))
            finally:
                if child.poll() is None:
                    child.kill();child.wait(timeout=10)


    def test_cpu_dual_clock_exact_quantization_bracket(self):
        before={"clock_low_ns":1_000_000_000,"clock_high_ns":1_000_001_000,"proc_ticks":100,
                "wall_before_ns":1_000_000_000,"wall_after_ns":1_000_010_000}
        after={"clock_low_ns":3_000_000_000,"clock_high_ns":3_000_002_000,"proc_ticks":300,
               "wall_before_ns":17_000_000_000,"wall_after_ns":17_000_010_000}
        actual=host.cpu_delta(before,after,100,1,98304,2)
        self.assertEqual(actual["primary_cpu_ns"],1_999_999_000)
        self.assertEqual(actual["proc_delta_ticks"],200)
        self.assertEqual(actual["rounding_tolerance_user_system_ticks"],2)
        self.assertGreaterEqual(actual["server_cpu_share_upper"],actual["server_cpu_share"])
        with self.assertRaises(ValueError):host.cpu_delta(before,{**after,"proc_ticks":303},100,1,98304,2)

    def test_exact_namespace_cleanup_and_listener_controls(self):
        net1,net2="net:[12]","net:[34]"
        caps={k:"0000000000000000" for k in host.CAPS}
        network=host.validate_network(net1,net2,net2,[{"ifname":"lo","flags":["LOOPBACK","UP"]}],[],[],
                                      1001,1001,(1001,1001,1001,1001),caps)
        prep={"schema":"fang-553-drop-phase-a-network-preparation-v1","research_commit":"head","run_id":"run","attempt":"1",
              "namespace_name":host.NETNS_NAME,"init_cgroup_ns":"cgroup:[42]","init_network_namespace":net1,
              "network_namespace":net2,"uid":1001,"gid":1001,"prepared":True}
        cleanup={"schema":"fang-553-drop-phase-a-network-cleanup-v1","research_commit":"head","run_id":"run",
                 "attempt":"1","namespace_name":host.NETNS_NAME,"network_namespace":net2,"removed":True,"measurement_step_exit":0}
        measure.same_scope_cleanup(prep,cleanup,network,net1,True,"head","run","1")
        with self.assertRaises(ValueError):measure.same_scope_cleanup(prep,cleanup,network,net2,True,"head","run","1")
        host.verify_listener_receipt(host.listener_receipt({"send_q":4096,"recv_q":0},True))
        with self.assertRaises(ValueError):host.listener_receipt({"send_q":4095,"recv_q":0},True)


if __name__=="__main__":
    unittest.main()
