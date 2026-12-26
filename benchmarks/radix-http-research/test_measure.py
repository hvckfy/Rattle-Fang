"""Finite hosted-only wire, CPU bracket, scheduling and isolation controls."""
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
import measure
import host_guard as host


class ResearchControls(unittest.TestCase):
    def test_exact_common_wire_rosters_and_semantics(self):
        for case,n in measure.CELLS:
            seq=measure.wire_specs((case,n))
            self.assertEqual(len(seq),n+1)
            self.assertEqual(seq[-1],measure.status_body(case))
            self.assertEqual([(x[0],x[1]) for x in seq[:-1]][0],
                             ("POST" if case=="405" else "GET","/api/focus/fixed?q=x"))
            self.assertEqual([x[3] for x in seq[:-1]],[i.to_bytes(2,"big").hex() for i in range(1,n+1)])
        self.assertEqual(measure.semantic_specs("base")[:2],measure.semantic_specs("axum")[:2])
        self.assertEqual(measure.semantic_specs("base")[2][2:],(200,"0001",None))
        self.assertEqual(measure.semantic_specs("axum")[2][2:],(405,"","POST"))
        self.assertEqual(measure.semantic_specs("base")[3][2:],(405,"","GET"))
        self.assertEqual(measure.semantic_specs("axum")[3][2:],(200,"",None))

    def test_exact_target_wire_controls(self):
        for case in measure.CASES:
            spec=measure.status_body(case);method,path,status,body,allow=spec
            value={"method":method,"path":path,"status":status,"version":11,"body_hex":body,
                   "content_type":[],"content_length":[str(len(bytes.fromhex(body)))],
                   "allow":[allow] if allow is not None else [],"connection_close":True}
            self.assertTrue(measure.expected_wire(value,spec,True))
            for key,wrong in (("path","/wrong"),("method","WRONG"),("status",500),("version",10),
                              ("body_hex","ffff"),("content_type",["text/plain"]),("content_length",["1","2"]),
                              ("allow",["GET","POST"]),("connection_close",False)):
                with self.subTest(case=case,key=key):
                    self.assertFalse(measure.expected_wire({**value,key:wrong},spec,True))

    def test_exact_untimed_semantic_content_length_controls(self):
        for system in measure.SYSTEMS:
            for spec in measure.semantic_specs(system):
                method,path,status,body,allow=spec
                length=(["2"] if system=="axum" else []) if method=="HEAD" else [str(len(bytes.fromhex(body)))]
                row={"method":method,"path":path,"status":status,"version":11,"body_hex":body,
                     "content_type":[],"content_length":length,"allow":[allow] if allow is not None else [],
                     "connection_close":True}
                with self.subTest(system=system,spec=spec):
                    self.assertTrue(measure.expected_wire(row,spec,True,True,system))
                    self.assertFalse(measure.expected_wire(row,spec,True,True,None))
                    for wrong in ([],["0"],["2"],["999"],["2","2"]):
                        if wrong!=length:
                            self.assertFalse(measure.expected_wire({**row,"content_length":wrong},spec,True,True,system))

    def test_exact_paced_due_and_outer_process_bounds(self):
        for rate in (1500,2000,3000,4000):
            count=measure.request_count(rate)//measure.CLIENTS
            total=count*measure.CLIENTS
            due=((total-1)*1_000_000_000)//rate
            self.assertEqual(measure.require_paced_elapsed(due,measure.CLIENTS,count,rate,due),due)
            self.assertEqual(measure.require_paced_elapsed(due+1,measure.CLIENTS,count,rate,due+1),due)
            for elapsed,outer in ((due-1,due),(due+1,due),(due,0)):
                with self.subTest(rate=rate,elapsed=elapsed,outer=outer),self.assertRaises(ValueError):
                    measure.require_paced_elapsed(elapsed,measure.CLIENTS,count,rate,outer)

    def test_exact_paced_non_preopened_connection_roster(self):
        measure.require_timed_connections(32,16,16,64)
        measure.require_timed_connections(16,0,16,64)
        measure.require_timed_connections(32,32,16,1)
        for args in ((32,15,16,64),(32,17,16,64),(32,16,16,1),(15,0,16,64),(16,False,16,64)):
            with self.assertRaises(ValueError):measure.require_timed_connections(*args)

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

    def test_cpu_clock_quantization_bracket_and_refusals(self):
        before={"clock_low_ns":1_000_000_000,"clock_high_ns":1_000_001_000,"proc_ticks":100,
                "wall_before_ns":1_000_000_000,"wall_after_ns":1_000_010_000}
        after={"clock_low_ns":1_100_000_000,"clock_high_ns":1_100_002_000,"proc_ticks":110,
               "wall_before_ns":7_000_000_000,"wall_after_ns":7_000_010_000}
        value=host.cpu_delta(before,after,100,1,12000,2)
        self.assertEqual(value["primary_cpu_ns"],99_999_000)
        self.assertEqual(value["proc_delta_ticks"],10)
        self.assertEqual(value["rounding_tolerance_user_system_ticks"],2)
        self.assertEqual(value["endpoint_observer_wall_ns"],20000)
        self.assertTrue(measure.server_has_headroom(value))
        # Inner wall 5,999,990,000 ns: eligible-looking lower share just
        # below 0.70, but upper share above it. Refuse the full bracket.
        crossing={**after,"clock_low_ns":9_399_986_000,"clock_high_ns":9_399_987_000,
                  "proc_ticks":940}
        bound=host.cpu_delta(before,crossing,100,1,12000,2)
        self.assertLess(bound["server_cpu_share"],measure.SERVER_LIMIT)
        self.assertGreater(bound["server_cpu_share_upper"],measure.SERVER_LIMIT)
        self.assertFalse(measure.server_has_headroom(bound))
        self.assertFalse(measure.server_has_headroom({"server_cpu_share_upper":measure.SERVER_LIMIT}))
        # Within exact floor/bracket bound, and strictly outside it.
        host.cpu_delta(before,{**after,"proc_ticks":112},100,1,12000,2)
        for bad in ({**after,"proc_ticks":113},{**after,"proc_ticks":97},
                    {**after,"clock_low_ns":999_999_999},{**after,"clock_high_ns":20_000_000_000},
                    {**after,"wall_before_ns":before["wall_before_ns"]},{**after,"wall_after_ns":8_000_000_000}):
            with self.assertRaises(ValueError):host.cpu_delta(before,bad,100,1,12000,2)
        for hz,res,cores in ((47,1,2),(100,0,2),(100,1001,2),(100,1,4)):
            with self.assertRaises(ValueError):host.cpu_delta(before,after,hz,res,12000,cores)

    def plan_rows(self,plan):
        return [{"phase":p,"rep":r,"case":c[0],"routes":c[1],"arm":a,"offered":rate,"status":"eligible"}
                for p,r,c,a,rate in plan]

    def test_exact_original_v1_2_image_byte_roster(self):
        images=copy.deepcopy(measure.ORIGINAL_V1_2_IMAGES)
        measure.require_original_image_bytes(images)
        for key in images:
            wrong=copy.deepcopy(images);wrong[key]["sha256"]="0"*64
            with self.assertRaises(ValueError):measure.require_original_image_bytes(wrong)
            wrong=copy.deepcopy(images);wrong[key]["bytes"]=float(wrong[key]["bytes"])
            with self.assertRaises(ValueError):measure.require_original_image_bytes(wrong)
        wrong=copy.deepcopy(images);wrong.pop("client")
        with self.assertRaises(ValueError):measure.require_original_image_bytes(wrong)

    def test_fixed_16_second_client_cap_and_complete_time_budget(self):
        self.assertEqual(measure.SECONDS,16)
        self.assertEqual([measure.request_count(rate) for rate in (1500,2000,3000,4000)],
                         [24000,32000,48000,64000])
        self.assertEqual(measure.request_count(4000)//measure.CLIENTS,4000)
        self.assertLessEqual(measure.request_count(4000)//measure.CLIENTS,measure.CLIENT_PER_WORKER_LIMIT)
        self.assertEqual(measure.planned_row_count(list(measure.CASES)),360)
        self.assertEqual(measure.planned_row_count(list(measure.CORE_CASES)),216)
        self.assertEqual(measure.planned_row_count([]),0)
        start=3_000_000_000_000
        # Whole original 360-row roster + reserve fits the predeclared
        # measurement-phase budget; one ns beyond the boundary refuses.
        remaining=360
        last=start+(measure.MEASUREMENT_BUDGET_SECONDS-measure.FINAL_RESERVE_SECONDS-
                    remaining*measure.ROW_PLANNING_SECONDS)*1_000_000_000
        self.assertTrue(measure.budget_status(start,last,remaining,start)["prospective_fit"])
        self.assertFalse(measure.budget_status(start,last+1,remaining,start)["prospective_fit"])
        # Builds or other early CI work consume the actual total job clock.
        self.assertFalse(measure.budget_status(start,start,remaining,start-40*60*1_000_000_000)["prospective_fit"])
        with self.assertRaises(ValueError):measure.budget_status(start,start,remaining,start+1)
        for bad in (-1,361,True):
            with self.assertRaises(ValueError):measure.budget_status(start,start,bad,start)
        with self.assertRaises(ValueError):measure.planned_row_count(["literal","literal"])

    def test_calibration_balanced_fixed_rate_and_mirrored_cell_order(self):
        cases=list(measure.CASES)
        plan=list(measure.calibration_plan(cases))
        cells=[(case,n) for case in cases for n in measure.CAL_COUNTS]
        self.assertEqual(len(plan),60)
        pos={}
        for rep in (1,2):
            subset=[row for row in plan if row[1]==rep]
            expected=cells if rep==1 else list(reversed(cells))
            self.assertEqual([row[2] for row in subset[::3]],expected)
            for cell in cells:
                ordered=[row[4] for row in subset if row[2]==cell]
                self.assertEqual(set(ordered),set(measure.CAL_RATES))
                for i,rate in enumerate(ordered):pos[rep,cell,rate]=i
        self.assertTrue(all(pos[1,cell,rate]!=pos[2,cell,rate] for cell in cells for rate in measure.CAL_RATES))
        for rate in measure.CAL_RATES:
            counts=[sum(pos[r,c,rate]==i for r in (1,2) for c in cells) for i in range(3)]
            self.assertLessEqual(max(counts)-min(counts),1)

    def test_prospective_common_rate_and_whole_case(self):
        cases=list(measure.CASES)
        rows=self.plan_rows(measure.calibration_plan(cases))
        self.assertEqual(len(rows),60)
        self.assertEqual(measure.select_rate(rows,cases)["selected_common_rate"],3000)
        first_fail=copy.deepcopy(rows)
        first_fail[0]["status"]="load-refused"
        self.assertIsNone(measure.select_rate(first_fail,cases)["selected_common_rate"])
        second_fail=copy.deepcopy(rows)
        next(r for r in second_fail if r["offered"]==3000)["status"]="load-refused"
        self.assertEqual(measure.select_rate(second_fail,cases)["selected_common_rate"],1500)
        qualifiers=self.plan_rows(measure.qualifier_plan(cases,3000))
        self.assertEqual(len(qualifiers),120)
        self.assertTrue(all(measure.qualified_cases(qualifiers,cases,3000).values()))
        qualifiers[0]["status"]="load-refused"
        self.assertFalse(measure.qualified_cases(qualifiers,cases,3000)[qualifiers[0]["case"]])
        matched=self.plan_rows(measure.matched_plan(cases,3000))
        self.assertEqual(len(matched),180)
        for case,n in measure.CELLS:
            for position in range(3):
                arms=[]
                for rep in range(1,4):
                    subset=[r["arm"] for r in matched if r["case"]==case and r["routes"]==n and r["rep"]==rep]
                    arms.append(subset[position])
                self.assertEqual(set(arms),set(measure.SYSTEMS))

    def test_own_two_route_scale_and_whole_block_refusal(self):
        rows=self.plan_rows(measure.matched_plan(["literal"],3000))
        for row in rows:
            value=row["routes"]/2
            row["validated"]={"metrics":{"server_cpu_us_per_request":value,"peak_rss_mib":2.0,
                            "p99_ms":1.0,"p99.9_ms":2.0,"rps":3000.0},"flags":[]}
        result=measure.analyze(rows,["literal"],3000)["literal"]
        self.assertEqual(result["counts"]["2"]["systems"]["base"]["median_cpu_relative_to_own_2"],1)
        self.assertEqual(result["counts"]["1000"]["systems"]["indexed"]["median_cpu_relative_to_own_2"],500)
        rows[0]["status"]="load-refused"
        result=measure.analyze(rows,["literal"],3000)["literal"]
        self.assertEqual(result["status"],"whole-four-count-matched-block-refused")
        self.assertNotIn("counts",result)

    def test_exact_effective_listener_calibration_and_ownership(self):
        net="net:[34]"
        raw={"status":"passed","netns":net,"somaxconn":4096,"probes":[
            {"requested":64,"expected":64,"send_q":64,"recv_q":0},
            {"requested":256,"expected":256,"send_q":256,"recv_q":0}]}
        result=host.sanitized_queue_calibration(raw,net)
        self.assertEqual(result["requested_backlog"],4096)
        for bad in ({**raw,"somaxconn":4095},{**raw,"netns":"net:[12]"},
                    {**raw,"probes":[raw["probes"][0],{**raw["probes"][1],"send_q":255}]},
                    {**raw,"probes":[raw["probes"][0]]},{**raw,"status":"unavailable"}):
            with self.assertRaises(ValueError):host.sanitized_queue_calibration(bad,net)
        value=host.listener_receipt({"send_q":4096,"recv_q":0},True)
        host.verify_listener_receipt(value)
        for bad in ({**value,"effective_send_q":4095},{**value,"initial_receive_q":1},
                    {**value,"socket_inode_matches_live_server":False},{**value,"requested_backlog":True},
                    {**value,"effective_send_q":4096.0}):
            with self.assertRaises(ValueError):host.verify_listener_receipt(bad)

    def test_private_namespace_controls(self):
        a,b="net:[12]","net:[34]"
        links=[{"ifname":"lo","flags":["LOOPBACK","UP"]}]
        caps={k:"0000000000000000" for k in host.CAPS}
        args=(a,b,b,links,[],[],1001,1001,(1001,1001,1001,1001),caps)
        value=host.validate_network(*args)
        self.assertEqual(value["process"]["network_namespace"],b)
        self.assertTrue(value["loopback_only"])
        for index,badval in ((0,b),(2,a),(3,[]),(3,[*links,{"ifname":"eth0","flags":["UP"]}]),
                             (4,[{"dst":"default"}]),(5,[{"dst":"default"}]),(6,0),
                             (8,(1001,0,1001,1001)),(9,{**caps,"CapEff":"0000000000000001"})):
            bad=list(args);bad[index]=badval
            with self.assertRaises(ValueError):host.validate_network(*bad)
        prep={"schema":"fang-radix-http-network-preparation-v1","research_commit":"head","run_id":"run","attempt":"1",
              "namespace_name":host.NETNS_NAME,"init_cgroup_ns":"cgroup:[42]","init_network_namespace":a,
              "network_namespace":b,"uid":1001,"gid":1001,"prepared":True}
        cleanup={"schema":"fang-radix-http-network-cleanup-v1","research_commit":"head","run_id":"run",
                 "attempt":"1","namespace_name":host.NETNS_NAME,"network_namespace":b,"removed":True,"measurement_step_exit":0}
        args=(prep,cleanup,value,a,True,"head","run","1")
        measure.same_scope_cleanup(*args)
        for index,badval in ((1,{**cleanup,"removed":False}),(1,{**cleanup,"measurement_step_exit":False}),(3,b),(4,False)):
            bad=list(args);bad[index]=badval
            with self.assertRaises(ValueError):measure.same_scope_cleanup(*bad)


if __name__=="__main__":
    unittest.main()
