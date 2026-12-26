"""Finite hosted-only controls for the fixed 565 method admission/replay."""
import copy
import unittest
import pacer_measure as d
import pacer_client as pc

class PacerControls(unittest.TestCase):
    def sample(self,method=d.NEW):
        cell=("synthetic","mixed",20,1000,2,8)
        per=4;elapsed=100_000_000
        latency=[];blocked=[];late=[];dial=[];release=[];before=[];after=[]
        free=[];deadline=[];ready=[];observed=[];resume=[];close_start=[];close_end=[]
        for w in range(2):
            prior_free=0
            for j in range(per):
                due=d.ordinal_due(w,j,2,1000)
                b=max(0,prior_free-due);r=due+b+1000
                blocked.append(b);late.append(1000);dial.append(0);release.append(r)
                deadline.append(r+100);ready.append(r+200);observed.append(r+300)
                before.append(r+400);after.append(r+500);resume.append(r+600)
                validated=r+600+20_000_000
                latency.append(validated-due);prior_free=validated+100;free.append(prior_free)
                close_start.append(prior_free+100 if j==per-1 else 0)
                close_end.append(prior_free+200 if j==per-1 else 0)
        n=2 if method==d.NEW else 0
        raw={"elapsed_ns":elapsed,"connections":2,"latency_ns":latency,"blocked_ns":blocked,"late_ns":late,"dial_ns":dial,
             "pacing":{"method":method,"setup_elapsed_ns":1_000_000,"setup_cpu_ns":100_000,
                       "timers_created":n,"timers_closed":n,"worker_timer_arms":[4,4] if n else [0,0],
                       "release_ns":release,"before_write_ns":before,"after_write_ns":after}}
        if method==d.NEW:
            seq=[0]*8
            for j,i in enumerate(sorted(range(8),key=lambda i:before[i]),1):seq[i]=j
            counts={"minimum_gap_ns":d.writer_gap(1000),"published":8,"notified":8,"observed":8,
                    "reserved":8,"writes":8,"returned":8,"finish_notify":1,"event_read_sum":9,"event_reads":9,
                    "writer_timer_arms":3,"writer_timer_fired":3,"writer_timer_cancelled":0,
                    "interrupted_wait_or_read":0,"max_queue":1,"max_heap":1,
                    "writer_timer_created":1,"writer_timer_closed":1,"eventfd_created":1,"eventfd_closed":1,
                    "epoll_created":1,"epoll_closed":1,"preconnected":2,"finish_reconciled":True,
                    "admission_closed":True,"leases_empty":True}
            raw["pacing"]["writer"]={"counts":counts,"free_after_ns":free,"deadline_set_ns":deadline,
                  "write_ready_ns":ready,"observed_ns":observed,"observed_seq":seq,"decision_watermark":seq.copy(),
                  "write_seq":seq.copy(),"read_resume_ns":resume,"close_start_ns":close_start,"close_end_ns":close_end}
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
            elif kind=="prior-validated":r["latency_ns"][0]=80_000_000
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
        idx=7;delta=299_000
        r["late_ns"][idx]=300_000;r["latency_ns"][idx]+=delta
        p=r["pacing"]
        for field in ("release_ns","before_write_ns","after_write_ns"):p[field][idx]+=delta
        for field in ("free_after_ns","deadline_set_ns","write_ready_ns","observed_ns","read_resume_ns",
                      "close_start_ns","close_end_ns"):p["writer"][field][idx]+=delta
        checked=d.shape(r,cell,d.NEW)
        self.assertIn("late-p99",checked["flags"]);self.assertFalse(checked["extra_eligible"])


    def test_writer_exact_state_order_and_adjusted_controls(self):
        for rate,l1,l10,gap in ((1000,3,12,833334),(4000,6,45,222223),(8000,11,89,112360),
                                (12000,16,133,75188),(16000,21,177,56498),(20000,26,221,45249)):
            self.assertEqual(d.writer_gap(rate),gap)
            self.assertGreaterEqual(l1*gap,1_000_000);self.assertGreaterEqual(l10*gap,10_000_000)
        cell,r=self.sample();obj=d.shape(r,cell,d.NEW)
        self.assertTrue(obj["extra_eligible"])
        self.assertGreaterEqual(obj["writer"]["adjusted_waiting_residual_min_ns"],19_000_000)
        self.assertEqual(obj["writer"]["adjusted_late_p99_ns"],1300)
        variants=("notify-count","missing-finish","timer-cancel","unclosed-fd","wrong-gap","duplicate-observed",
                  "duplicate-write","watermark","observed-early","observed-future","free-before-valid",
                  "wrong-blocked","deadline-after-ready","resume-before-write","close-missing","close-extra",
                  "reconnect-dial","wrong-burst-gap","hidden-heap","missing-preconnect","wrong-write-order")
        for kind in variants:
            bad=copy.deepcopy(r);p=bad["pacing"];w=p["writer"];c=w["counts"]
            if kind=="notify-count":c["event_read_sum"]=8
            elif kind=="missing-finish":c["finish_notify"]=0
            elif kind=="timer-cancel":c["writer_timer_cancelled"]=1
            elif kind=="unclosed-fd":c["eventfd_closed"]=0
            elif kind=="wrong-gap":c["minimum_gap_ns"]-=1
            elif kind=="duplicate-observed":w["observed_seq"][1]=w["observed_seq"][0]
            elif kind=="duplicate-write":w["write_seq"][1]=w["write_seq"][0]
            elif kind=="watermark":w["decision_watermark"][0]=0
            elif kind=="observed-early":w["observed_ns"][0]=w["write_ready_ns"][0]-1
            elif kind=="observed-future":w["observed_ns"][0]=p["before_write_ns"][0]+1
            elif kind=="free-before-valid":w["free_after_ns"][0]=bad["latency_ns"][0]-1
            elif kind=="wrong-blocked":bad["blocked_ns"][1]+=1;bad["late_ns"][1]-=1
            elif kind=="deadline-after-ready":w["deadline_set_ns"][0]=w["write_ready_ns"][0]+1
            elif kind=="resume-before-write":w["read_resume_ns"][0]=p["after_write_ns"][0]-1
            elif kind=="close-missing":w["close_end_ns"][3]=0
            elif kind=="close-extra":w["close_start_ns"][0]=w["free_after_ns"][0]+1
            elif kind=="reconnect-dial":bad["dial_ns"][0]=1
            elif kind=="wrong-burst-gap":
                # Both starts still follow their nominal due; only the
                # actual new minimum spacing (not early send) is broken.
                for field in ("before_write_ns","after_write_ns"):p[field][0]+=200_000
                w["read_resume_ns"][0]+=200_000
                self.assertGreaterEqual(p["before_write_ns"][4],d.ordinal_due(1,0,2,1000))
                self.assertLess(p["before_write_ns"][4]-p["before_write_ns"][0],d.writer_gap(1000))
            elif kind=="hidden-heap":c["max_heap"]=2
            elif kind=="missing-preconnect":c["preconnected"]=1
            else:w["write_seq"][0],w["write_seq"][4]=w["write_seq"][4],w["write_seq"][0]
            with self.subTest(kind=kind),self.assertRaises(ValueError):d.shape(bad,cell,d.NEW)
        # Original waiting residual remains >19ms, but the new residual
        # subtracts post-write handoff and must conservatively refuse.
        bad=copy.deepcopy(r);bad["pacing"]["writer"]["read_resume_ns"][4]+=2_000_000
        with self.assertRaises(ValueError):d.shape(bad,cell,d.NEW)
        # All original parts fit a positive latency; adjusted residual
        # must still be strictly positive (not merely nonnegative).
        bad=copy.deepcopy(r);p=bad["pacing"];w=p["writer"]
        w["deadline_set_ns"][0]=w["write_ready_ns"][0]=p["release_ns"][0]
        w["observed_ns"][0]=p["before_write_ns"][0]
        p["after_write_ns"][0]=p["before_write_ns"][0]
        w["read_resume_ns"][0]=bad["latency_ns"][0]
        with self.assertRaises(ValueError):d.shape(bad,cell,d.NEW)
        # Original release late remains 1us, but adjusted late fails
        # after a worker handoff delay, with waiting residual still valid.
        bad=copy.deepcopy(r);bad["pacing"]["writer"]["read_resume_ns"][7]+=300_000
        value=d.shape(bad,cell,d.NEW)
        self.assertEqual(value["release_late_p99_ns"],1000)
        self.assertIn("writer-adjusted-late-p99",value["flags"])
        self.assertFalse(value["extra_eligible"])

    def test_writer_adjusted_class_tail_not_hidden(self):
        # A two-request synthetic row, all original release delays clean.
        # Fast request is delayed mostly in writer admission; waiting
        # residual stays >=19ms. Class tail extra threshold must refuse.
        cell=("synthetic","mixed",20,1000,2,2)
        _,source=self.sample()
        c=copy.deepcopy(source["pacing"]["writer"]["counts"])
        for k in ("published","notified","observed","reserved","writes","returned"):c[k]=2
        c["event_read_sum"]=3;c["event_reads"]=3;c["writer_timer_arms"]=1;c["writer_timer_fired"]=1
        raw={"elapsed_ns":30_000_000,"connections":2,"latency_ns":[800_000,20_800_000],
             "blocked_ns":[0,0],"late_ns":[1000,1000],"dial_ns":[0,0]}
        raw["pacing"]={"method":d.NEW,"setup_elapsed_ns":1_000_000,"setup_cpu_ns":100_000,
             "timers_created":2,"timers_closed":2,"worker_timer_arms":[0,1],
             "release_ns":[1000,1_001_000],"before_write_ns":[600_000,1_600_000],
             "after_write_ns":[601_000,1_601_000],
             "writer":{"counts":c,"free_after_ns":[800_100,21_800_100],"deadline_set_ns":[1100,1_001_100],
             "write_ready_ns":[1200,1_001_200],"observed_ns":[1300,1_001_300],
             "observed_seq":[1,2],"decision_watermark":[1,2],"write_seq":[1,2],
             "read_resume_ns":[602_000,1_602_000],"close_start_ns":[800_200,21_800_200],
             "close_end_ns":[800_300,21_800_300]}}
        value=d.shape(raw,cell,d.NEW)
        self.assertIn("fast-writer-adjusted-late-sends",value["flags"])
        self.assertGreaterEqual(value["writer"]["adjusted_waiting_residual_min_ns"],19_000_000)
        self.assertFalse(value["extra_eligible"])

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
        self.assertTrue(all(d.bridge_and_qualification(rows)["writer_method_qualified"].values()))
        old4=next(r for r in rows if r["item"]["method"]==d.OLD and r["item"]["rate"]==4000)
        v=old4["validation"]["checked"];v["shape"]={"flags":["before-write-burst-1000000"],"extra_eligible":False}
        q=d.bridge_and_qualification(rows)
        self.assertTrue(q["bridge_required"]);self.assertTrue(q["writer_method_qualified"]["20000"])
        self.assertEqual(q["method_rows"]["4000"][d.OLD]["extra_shape_eligible"],11)
        old8=next(r for r in rows if r["item"]["method"]==d.OLD and r["item"]["rate"]==8000)
        old8["validation"]={"checked":None,"invalid":"fixed-refusal"}
        self.assertTrue(d.bridge_and_qualification(rows)["bridge_required"])
        new20=next(r for r in rows if r["item"]["method"]==d.NEW and r["item"]["rate"]==20000)
        new20["validation"]["checked"]["shape"]={"flags":["late-p99"],"extra_eligible":False}
        new20["validation"]["checked"]["method_eligible"]=False
        q=d.bridge_and_qualification(rows)
        self.assertFalse(q["writer_method_qualified"]["20000"]);self.assertTrue(q["writer_method_qualified"]["16000"])
        self.assertFalse(q["server_ranking"]);self.assertEqual(q["timed_comparison_rows"],0)
        old4["validation"]["checked"]["old_gates"]=False
        old4["validation"]["checked"]["method_eligible"]=False
        q=d.bridge_and_qualification(rows)
        self.assertFalse(q["bridge_required"]);self.assertFalse(any(q["writer_method_qualified"].values()))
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
        self.assertEqual(good["namespace_name"],"fang-565-writer-v1")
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
