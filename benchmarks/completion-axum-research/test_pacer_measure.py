"""Finite hosted-only controls for the fixed 565 method admission/replay."""
import copy
import unittest
import pacer_measure as d
import pacer_client as pc

class PacerControls(unittest.TestCase):
    def sample(self,method=d.NEW):
        cell=("synthetic","mixed",20,1000,2,8)
        per=4;elapsed=20_000_000
        latency=[];blocked=[];late=[];dial=[];release=[];before=[];after=[]
        for w in range(2):
            for j in range(per):
                due=d.ordinal_due(w,j,2,1000)
                latency.append(200_000);blocked.append(0);late.append(1000);dial.append(0)
                release.append(due+1000);before.append(due+2000);after.append(due+3000)
        n=2 if method==d.NEW else 0
        raw={"elapsed_ns":elapsed,"latency_ns":latency,"blocked_ns":blocked,"late_ns":late,"dial_ns":dial,
             "pacing":{"method":method,"setup_elapsed_ns":1_000_000,"setup_cpu_ns":100_000,
                       "timers_created":n,"timers_closed":n,"worker_timer_arms":[4,4] if n else [0,0],
                       "release_ns":release,"before_write_ns":before,"after_write_ns":after}}
        return cell,raw

    def test_exact_schedule_and_budget(self):
        plan=d.schedule()
        self.assertEqual(len(plan),108)
        self.assertEqual(sum(r["method"]==d.OLD for r in plan),36)
        self.assertEqual(sum(r["method"]==d.NEW for r in plan),72)
        design=d.budget(1,2,plan)
        self.assertEqual(design["scheduled_rows"],108)
        self.assertEqual(design["remaining_bound_s"],sum(x["cap_s"]+d.POLL_ALLOWANCE+d.KILL_ALLOWANCE for x in plan)+d.RESERVE)
        with self.assertRaises(ValueError):d.budget(1,1+d.JOB_LIMIT*1_000_000_000,plan)
        with self.assertRaises(ValueError):d.budget(1,2,plan[:-1])
        for rate in d.rss.RATES:
            self.assertLessEqual(d.measure_cap(rate),45)
            self.assertGreaterEqual(d.measure_cap(rate),d.ceildiv(d.cell_at(rate)[5]*100,rate*99))
        for rep in (1,2):
            for rate in d.OLD_RATES:
                for arm in d.rss.ARMS:
                    pair=[r for r in plan if (r["rep"],r["rate"],r["arm"])==(rep,rate,arm)]
                    self.assertEqual({x["method"] for x in pair},{d.NEW,d.OLD})
                    self.assertEqual(pair[1]["index"],pair[0]["index"]+1)

    def test_actual_shape_raw_invariants(self):
        cell,raw=self.sample()
        good=d.shape(raw,cell,d.NEW)
        self.assertEqual(good["release_late_p99_ns"],1000)
        self.assertEqual(good["timer_arms"],8)
        self.assertTrue(good["extra_eligible"])
        variants=("missing","extra","misordered","noninteger","shifted-release","early-write","late-write","zero-arm",
                  "timer-closed","mode","prior-validated","dial-before-write","unknown","nonpositive-setup")
        for kind in variants:
            r=copy.deepcopy(raw);p=r["pacing"]
            if kind=="missing":p["release_ns"].pop()
            elif kind=="extra":p["before_write_ns"].append(1)
            elif kind=="misordered":p["after_write_ns"][0],p["after_write_ns"][1]=p["after_write_ns"][1],p["after_write_ns"][0]
            elif kind=="noninteger":p["before_write_ns"][1]=True
            elif kind=="shifted-release":p["release_ns"][0]+=1
            elif kind=="early-write":p["before_write_ns"][1]=p["release_ns"][1]-1
            elif kind=="late-write":p["after_write_ns"][1]=r["elapsed_ns"]
            elif kind=="zero-arm":p["worker_timer_arms"]=[0,0]
            elif kind=="timer-closed":p["timers_closed"]=1
            elif kind=="mode":p["method"]=d.OLD
            elif kind=="prior-validated":r["latency_ns"][0]=3_000_000
            elif kind=="dial-before-write":r["dial_ns"][0]=1_100
            elif kind=="unknown":p["private"]="bad"
            else:p["setup_cpu_ns"]=0
            with self.subTest(kind=kind),self.assertRaises(ValueError):d.shape(r,cell,d.NEW)
        c,r=self.sample(d.OLD);self.assertEqual(d.shape(r,c,d.OLD)["timer_arms"],0)

    def test_fixed_late_and_half_open_rolling(self):
        self.assertEqual(d.rolling([999_999,1_000_000,1_000_001,1_999_999],1_000_000),3)
        self.assertEqual(d.rolling([0,1_000_000],1_000_000),1)
        self.assertEqual(d.rolling([2,2,2],1),3)
        self.assertEqual(d.ceildiv(20000*(1_000_000+250_000),1_000_000_000)+1,26)
        self.assertEqual(d.ceildiv(20000*(10_000_000+1_000_000),1_000_000_000)+1,221)
        cell,r=self.sample()
        # One late request of 300us remains structurally valid but fails
        # nearest-rank p99 in this small raw fixture. No guard relaxation.
        idx=7;due=d.ordinal_due(1,3,2,1000)
        r["late_ns"][idx]=300_000;r["latency_ns"][idx]=500_000
        r["pacing"]["release_ns"][idx]=due+300_000
        r["pacing"]["before_write_ns"][idx]=due+310_000
        r["pacing"]["after_write_ns"][idx]=due+320_000
        checked=d.shape(r,cell,d.NEW)
        self.assertIn("late-p99",checked["flags"]);self.assertFalse(checked["extra_eligible"])

    def rows(self):
        result=[]
        for item in d.schedule():
            original={"flags":[],"rate_met":True,"metrics":{"client_cpu_us_per_request":20.0}}
            shape={"flags":[],"extra_eligible":True}
            checked={"original":original,"shape":shape,"old_gates":True,"method_eligible":True}
            result.append({"item":item,"validation":{"checked":checked,"invalid":None}})
        return result

    def test_bridge_old_shape_diagnostic_new_shape_hard(self):
        rows=self.rows()
        self.assertTrue(all(d.bridge_and_qualification(rows)["one_shot_method_qualified"].values()))
        old4=next(r for r in rows if r["item"]["method"]==d.OLD and r["item"]["rate"]==4000)
        v=old4["validation"]["checked"];v["shape"]={"flags":["before-write-burst-1000000"],"extra_eligible":False}
        q=d.bridge_and_qualification(rows)
        self.assertTrue(q["bridge_required"]);self.assertTrue(q["one_shot_method_qualified"]["20000"])
        self.assertEqual(q["method_rows"]["4000"][d.OLD]["extra_shape_eligible"],11)
        old8=next(r for r in rows if r["item"]["method"]==d.OLD and r["item"]["rate"]==8000)
        old8["validation"]={"checked":None,"invalid":"fixed-refusal"}
        self.assertTrue(d.bridge_and_qualification(rows)["bridge_required"])
        new20=next(r for r in rows if r["item"]["method"]==d.NEW and r["item"]["rate"]==20000)
        new20["validation"]["checked"]["shape"]={"flags":["late-p99"],"extra_eligible":False}
        new20["validation"]["checked"]["method_eligible"]=False
        q=d.bridge_and_qualification(rows)
        self.assertFalse(q["one_shot_method_qualified"]["20000"]);self.assertTrue(q["one_shot_method_qualified"]["16000"])
        self.assertFalse(q["server_ranking"]);self.assertEqual(q["timed_comparison_rows"],0)
        old4["validation"]["checked"]["old_gates"]=False
        old4["validation"]["checked"]["method_eligible"]=False
        q=d.bridge_and_qualification(rows)
        self.assertFalse(q["bridge_required"]);self.assertFalse(any(q["one_shot_method_qualified"].values()))
        with self.assertRaises(ValueError):d.bridge_and_qualification(rows[:-1])
        with self.assertRaises(ValueError):d.bridge_and_qualification([rows[1],rows[0],*rows[2:]])

    def network(self):
        initial,private="net:[12]","net:[34]"
        links=[{"ifname":"lo","flags":["LOOPBACK","UP","LOWER_UP"]}]
        creds=(1001,1001,1001,1001)
        caps={k:"0000000000000000" for k in ("CapPrm","CapEff","CapAmb")}
        args=(initial,private,private,links,[],[],1001,1001,creds,caps)
        return args,d.validate_network(*args)

    def test_exact_isolated_network_shape(self):
        args,good=self.network()
        self.assertEqual(good["namespace_name"],"fang-565-pacer-v11")
        self.assertTrue(good["loopback_only"])
        self.assertEqual(good["nonlocal_routes4"],[])
        self.assertEqual(good["nonlocal_routes6"],[])
        self.assertEqual(good["links"],[{"ifname":"lo","flags":["LOOPBACK","LOWER_UP","UP"]}])
        self.assertEqual(good["process"]["network_namespace"],"net:[34]")
        caps=args[-1];links=args[3]
        for index,value in (
            (0,"net:[34]"),(1,"net:[56]"),(2,"net:[12]"),(2,"net:[0]"),(2,"net:[34] extra"),
            (3,[]),(3,[*links,{"ifname":"eth0","flags":["UP"]}]),
            (3,[{"ifname":"eth0","flags":["UP","LOOPBACK"]}]),
            (3,[{"ifname":"lo","flags":["LOOPBACK"]}]),(3,[{"ifname":"lo","flags":"UP"}]),
            (4,[{"dst":"default"}]),(5,[{"dst":"2001:db8::/64"}]),
            (6,0),(7,0),(8,(0,0,1001,1001)),(8,(1001,1002,1001,1001)),
            (9,{k:v for k,v in caps.items() if k!="CapAmb"}),
            (9,{**caps,"CapEff":"0000000000000001"}),
            (9,{**caps,"CapPrm":"0000000000000001"}),
            (9,{**caps,"CapAmb":"0000000000000001"})):
            bad=list(args);bad[index]=value
            with self.assertRaises(ValueError,msg=str(index)):d.validate_network(*bad)
        status="CapPrm:\t0000000000000000\nCapEff:\t0000000000000000\nCapAmb:\t0000000000000000\n"
        self.assertEqual(d.status_caps(status),caps)
        with self.assertRaises(ValueError):d.status_caps(status+"CapEff:\t0000000000000000\n")

    def test_row_network_bound_all_phases_and_actual_server(self):
        _,network=self.network();w=network["process"]
        phases=[{"phase":key,"before":w,"after":w,
                 "server_before":w if key=="measurement" else None,
                 "server_after":w if key=="measurement" else None}
                for key in ("readiness","warmup","measurement")]
        row={"before":w,"after":w,"phases":phases}
        d.validate_row_network(row,w)
        for kind in ("missing","changed-parent","wrong-phase","detached-server","missing-after","early-server"):
            bad=copy.deepcopy(row)
            if kind=="missing":bad["phases"].pop()
            elif kind=="changed-parent":bad["after"]={**w,"network_namespace":"net:[12]"}
            elif kind=="wrong-phase":bad["phases"][1]["phase"]="readiness"
            elif kind=="detached-server":bad["phases"][2]["server_before"]={**w,"network_namespace":"net:[12]"}
            elif kind=="missing-after":bad["phases"][2]["server_after"]=None
            else:bad["phases"][0]["server_after"]=w
            with self.subTest(kind=kind),self.assertRaises(ValueError):d.validate_row_network(bad,w)

    def test_cleanup_exact_identity_and_named_absence(self):
        _,network=self.network()
        prep={"schema":"fang-565-pacer-network-preparation-v1.1","network_namespace":"net:[34]","init_network_namespace":"net:[12]",
              "research_commit":"head","run_id":"run","attempt":"1","namespace_name":d.NETNS_NAME,"prepared":True,
              "init_cgroup_ns":"cgroup:[56]","uid":1001,"gid":1001}
        cleanup={"schema":"fang-565-pacer-network-cleanup-v1.1","research_commit":"head","run_id":"run","attempt":"1",
                 "namespace_name":d.NETNS_NAME,"network_namespace":"net:[34]","removed":True,"measurement_step_exit":0}
        args=(prep,cleanup,network,"net:[12]",True,"head","run","1")
        d.clean_namespace(*args)
        for index,value in ((0,{**prep,"prepared":False}),(0,{**prep,"uid":0}),(0,{**prep,"init_cgroup_ns":"cgroup:[0]"}),(1,{**cleanup,"removed":False}),
                            (1,{**cleanup,"measurement_step_exit":False}),(1,{**cleanup,"measurement_step_exit":1}),
                            (1,{**cleanup,"network_namespace":"net:[56]"}),(1,{**cleanup,"run_id":"other"}),
                            (3,"net:[34]"),(4,False),(5,"other"),(6,"other"),(7,"2")):
            bad=list(args);bad[index]=value
            with self.assertRaises(ValueError):d.clean_namespace(*bad)

    def test_source_pins(self):
        actual=pc.source_bytes()
        self.assertEqual({name:pc.source_id(v) for name,v in actual.items()},pc.SOURCE_PINS)
        self.assertNotEqual(pc.mode_binary_name(d.OLD),pc.mode_binary_name(d.NEW))
        with self.assertRaises(ValueError):pc.mode_binary_name("adaptive")

if __name__=="__main__":unittest.main()
