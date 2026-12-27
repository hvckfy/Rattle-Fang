"""Hosted-only finite controls for the private fixed-rate qualification."""
import copy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import fixed_client_phase as f
import fixed_measure as fm
import host
import measure as m
import observe as obs

def raw_sample(count=4):
    n=f.CLIENTS*count
    latency=[];dial=[];blocked=[0]*n;late=[0]*n
    records=[]
    setup=(f.CLIENTS-1)*2_000_000+1000
    origin=setup+100_000_000
    for i in range(f.CLIENTS):
        first=f.BATCH-i*f.BATCH//f.CLIENTS
        records.append({"ordinal":i,"dial_start_ns":i*2_000_000,"dial_end_ns":i*2_000_000+1000,
                        "first_write_ns":origin+f.due(i,0)+1000})
        for j in range(count):
            d=1000 if j>=first and (j-first)%f.BATCH==0 else 0
            dial.append(d);latency.append(20_000_000+d)
    final=max(f.due(i,j)+latency[i*count+j] for i in range(f.CLIENTS) for j in range(count))
    elapsed=final+1_000_000
    return {"profile":f.PROFILE,"preconnect":{"setup_elapsed_ns":setup,"schedule_origin_ns":origin,
                      "attempted":f.CLIENTS,"acquired":f.CLIENTS,"transferred":f.CLIENTS,"records":records},
            "elapsed_ns":elapsed,"connections":f.expected_connections(count),"latency_ns":latency,
            "errors":[],"blocked_ns":blocked,"late_ns":late,"dial_ns":dial,"cpu_ns":50_000_000,
            "heartbeat_ns":100_000,"heartbeat_expirations":elapsed//100_000}

def phase_value(count=4):
    raw=raw_sample(count)
    whole=10*f.SEC
    ready=whole+2_200_000_000
    go=ready+50_000_000
    reap=go+raw["elapsed_ns"]+10_000_000
    outer=reap-whole
    a={"clock_low_ns":100_000_000,"clock_high_ns":101_000_000,"proc_ticks":10,
       "wall_before_ns":go-2_000_000,"wall_after_ns":go-1_000_000}
    b={"clock_low_ns":200_000_000,"clock_high_ns":201_000_000,"proc_ticks":20,
       "wall_before_ns":reap+1_000_000,"wall_after_ns":reap+2_000_000}
    value=f.raw_success(raw,count,0,outer)
    value.update(launch_profile=f.profile(count),client_exit=0,expected_requests=f.CLIENTS*count,
                 expected_connections=f.expected_connections(count),timed_out=False,post_client_observation_failure=None,
                 stderr_bytes=0,stderr_sha256=m.sha(b""),whole_start_ns=whole,reap_ns=reap,
                 outer_wall_ns=outer,active_wall_ns=reap-go,child_cpu_ns=60_000_000,
                 owned_wait4={"exit":0,"reap_ns":reap,"user_us":30000,"system_us":30000},
                 control={"initial_pipe_and_process":True,"ready_exact_eof":True,"go_reader_same_live_owner":True,
                          "go_exact_sent_closed":True,"ready_end_ns":ready,
                          "tcp_pre_go_before_ns":ready+1_000_000,"tcp_pre_go_after_ns":ready+2_000_000,
                          "go_before_ns":go,"go_after_ns":go+1000},
                 server_cpu={"before":a,"after":b,"result":host.cpu_delta(a,b,100,1,f.CLIENTS*count,2)})
    value.update({k:dict(f.ZERO) for k in ("tcp_before","tcp_after_preconnect","tcp_pre_go","tcp_after","tcp_delta")})
    return value,raw

class FixedSourceControls(unittest.TestCase):
    def assertRefused(self,fn,reason=None):
        with self.assertRaises((ValueError,TypeError,KeyError)) as cm:fn()
        if reason is not None:self.assertEqual(str(cm.exception),reason)

    def test_exact_roster_counts_dial_and_due(self):
        self.assertEqual([(r["geometry"],r["wait_ms"]) for r in fm.schedule()],
                         [("C",20),("B",20),("A",20),("A",20),("B",20),("C",20)])
        self.assertEqual(fm.ROWS,6)
        self.assertEqual(f.expected_connections(4),1216)
        self.assertEqual(f.expected_connections(64),5056)
        self.assertEqual(f.due(1023,3),2_559_375_000)
        self.assertEqual(f.due(1023,63),40_959_375_000)
        self.assertEqual(fm.namespace(fm.entry_at(6)),"fang-231-fixed-06")
        self.assertRefused(lambda:fm.entry_at(7))
        self.assertRefused(lambda:fm.entry_at(True))
        self.assertRefused(lambda:f.expected_connections(3))
        self.assertEqual(6*(1+4096+65536),417798)

    def test_full_warmup_and_measured_shape_and_exact_replay(self):
        for count in (4,64):
            value,raw=phase_value(count)
            summary=f.eligible(value,count)
            self.assertEqual(summary["requests"],f.CLIENTS*count)
            self.assertLessEqual(summary["peak_due_to_validation_outstanding"],48)
            self.assertEqual(summary["reconnects"],f.expected_connections(count)-1024)
            self.assertEqual(summary["late_tail_count"],40 if count==4 else 655)
            data=m.strict.canonical_json(raw)
            self.assertLessEqual(len(data),f.RAW_CAP)
            projection,retained=f.project(data,count,0,value["outer_wall_ns"])
            self.assertEqual(retained,data)
            self.assertTrue(f.exactly(projection,{key:value[key] for key in projection}))
        # The maximum numeric success envelope stays below the unchanged cap.
        max_digits=45*f.SEC
        count=65536
        upper=4*count*12+1024*200+8192
        self.assertEqual(len(str(max_digits)),11)
        self.assertLess(upper,f.RAW_CAP)
        extreme=raw_sample(64)
        for key in ("latency_ns","blocked_ns","late_ns","dial_ns"):
            extreme[key]=[max_digits]*count
        for key in ("elapsed_ns","cpu_ns","heartbeat_expirations"):extreme[key]=max_digits
        for record in extreme["preconnect"]["records"]:
            for key in ("dial_start_ns","dial_end_ns","first_write_ns"):record[key]=max_digits
        extreme["preconnect"]["setup_elapsed_ns"]=max_digits
        extreme["preconnect"]["schedule_origin_ns"]=max_digits
        self.assertLessEqual(len(m.strict.canonical_json(extreme)),upper)

    def test_raw_bad_shape_and_safe_partial_refusal(self):
        value,raw=phase_value()
        for change in (
            lambda x:x.update(errors=["not safe to export"]),
            lambda x:x.update(connections=1215),
            lambda x:x.update(latency_ns=x["latency_ns"][:-1]),
            lambda x:x.update(heartbeat_ns=True),
            lambda x:x["preconnect"]["records"][1].update(ordinal=0),
            lambda x:x["preconnect"]["records"][1].update(secret="untrusted value"),
        ):
            bad=copy.deepcopy(raw);change(bad)
            projected,retained=f.project(m.strict.canonical_json(bad),4,0,value["outer_wall_ns"])
            self.assertFalse(projected["wire_complete"]);self.assertIsNone(retained)
        failure={"profile":f.PROFILE,"status":"refused","stage":"preconnect","setup_elapsed_ns":5_000_000,"attempted":3,"acquired":3,
                 "closed_untransferred":2,"close_errors":1,"transferred":0,"workers_finished":0,
                 "completed_requests":0,"connections":0,"worker_errors":0,"heartbeat_failed":False}
        data=m.strict.canonical_json(failure)
        p,safe=f.project(data,4,1,value["outer_wall_ns"])
        self.assertEqual(p["safe_refusal"],failure);self.assertEqual(safe,data)
        failure["closed_untransferred"]=1
        self.assertIsNone(f.project(m.strict.canonical_json(failure),4,1,value["outer_wall_ns"])[1])

    def test_rate_heartbeat_age_and_reconnect_refusals(self):
        value,_=phase_value()
        edits=(
            (lambda x:x.update(elapsed_ns=2_590_000_000),"fixed-achieved-rate-heartbeat"),
            (lambda x:x.update(heartbeat_expirations=1),"fixed-achieved-rate-heartbeat"),
            (lambda x:x.update(heartbeat_expirations=2**63),"fixed-achieved-rate-heartbeat"),
            (lambda x:x["preconnect"]["records"][0].update(first_write_ns=0),"fixed-ordinal-pace-first-write-age"),
            (lambda x:x["preconnect"]["records"][1].update(dial_start_ns=0),"fixed-ordinal-pace-first-write-age"),
            (lambda x:x["preconnect"]["records"][0].update(first_write_ns=4*f.SEC),"fixed-ordinal-pace-first-write-age"),
            (lambda x:x["blocked_ns"].__setitem__(1,1),"fixed-demand-residual-reconnect"),
            (lambda x:x["latency_ns"].__setitem__(1,18_999_999),"fixed-demand-residual-reconnect"),
            (lambda x:x["dial_ns"].__setitem__(1,1),"fixed-demand-residual-reconnect"),
        )
        for edit,reason in edits:
            x=copy.deepcopy(value);edit(x)
            self.assertRefused(lambda:f.timing_eligibility(x,4),reason)

    def test_paced_demand_half_open_ties_and_stable_late_tail(self):
        self.assertEqual(f.peak_outstanding([(0,1),(10,-1),(10,1),(20,-1)]),1)
        self.assertEqual(f.peak_outstanding([(0,1)]*48+[(5,-1)]*48),48)
        self.assertEqual(f.peak_outstanding([(0,1)]*49+[(5,-1)]*49),49)
        self.assertRefused(lambda:f.peak_outstanding([(0,-1)]),"fixed-demand-negative")
        self.assertRefused(lambda:f.peak_outstanding([(0,1)]),"fixed-demand-terminal")
        value,_=phase_value()
        over=copy.deepcopy(value)
        for i in range(80):over["latency_ns"][i*4]=35_000_000
        self.assertRefused(lambda:f.timing_eligibility(over,4),"fixed-client-demand-upper")
        late=copy.deepcopy(value)
        # Sparse slow tails, not a simultaneous artificial burst. All 40
        # longest requests tie; stable worker-major tail is exact.
        for i in range(0,1000,25):
            k=i*4
            late["latency_ns"][k]=50_000_000;late["late_ns"][k]=30_000_000
            late["preconnect"]["records"][i]["first_write_ns"]+=30_000_000
        self.assertRefused(lambda:f.timing_eligibility(late,4),"fixed-late-tail-share")

    def test_phase_control_cpu_tcp_and_whole_vs_active(self):
        value,_=phase_value()
        for edit in (
            lambda x:x["control"].update(ready_exact_eof=False),
            lambda x:x["control"].update(go_after_ns=x["control"]["ready_end_ns"]+250_000_001),
            lambda x:x.update(active_wall_ns=x["active_wall_ns"]+1),
            lambda x:x.update(outer_wall_ns=x["active_wall_ns"]),
            lambda x:x["owned_wait4"].update(user_us=1_000_000),
            lambda x:x.update(inner_client_cpu_ns=2*x["elapsed_ns"]),
            lambda x:x["server_cpu"]["result"].update(clock_bracket_upper_delta_ns=1),
            lambda x:x["tcp_pre_go"].update(RetransSegs=1),
            lambda x:x["tcp_after_preconnect"].update(RetransSegs=False),
            lambda x:x["tcp_after"].update(TCPSynRetrans=1),
            lambda x:x["launch_profile"].update(rate=1600.0),
        ):
            x=copy.deepcopy(value);edit(x)
            self.assertRefused(lambda:f.eligible(x,4))
        # Deliberately retain a matching bracket whose upper crosses 70%;
        # a lower/averaged estimate may not pass the actual upper screen.
        x=copy.deepcopy(value);a=x["server_cpu"]["before"];b=x["server_cpu"]["after"]
        inner=b["wall_before_ns"]-a["wall_after_ns"]
        high=(14*inner+9)//10
        b["clock_high_ns"]=a["clock_low_ns"]+high
        b["clock_low_ns"]=b["clock_high_ns"]-4_000_000
        b["proc_ticks"]=a["proc_ticks"]+round((high-4_000_000)/10_000_000)
        x["server_cpu"]["result"]=host.cpu_delta(a,b,100,1,4096,2)
        self.assertRefused(lambda:f.eligible(x,4),"fixed-server-upper-cpu-headroom")

    def test_coherent_child_origin_cannot_exceed_parent_observation(self):
        value,_=phase_value()
        # The child report is internally consistent: all initial dial
        # records and setup end move together, schedule origin and first
        # writes also move together, still within the child's own bounds.
        # But the setup now ends after the parent's actual READY observation.
        x=copy.deepcopy(value);pc=x["preconnect"]
        pc["setup_elapsed_ns"]+=160_000_000;pc["schedule_origin_ns"]+=60_000_000
        for record in pc["records"]:
            record["dial_start_ns"]+=160_000_000;record["dial_end_ns"]+=160_000_000
            record["first_write_ns"]+=60_000_000
        self.assertIsNotNone(f.timing_eligibility(x,4))
        self.assertLessEqual(pc["schedule_origin_ns"]+x["elapsed_ns"],x["outer_wall_ns"])
        self.assertRefused(lambda:f.eligible(x,4),"fixed-setup-before-ready-observation")
        # No setup/READY change. Coherently move the schedule origin and
        # all first writes, leaving every due-relative timing unchanged.
        y=copy.deepcopy(value);pc=y["preconnect"]
        pc["schedule_origin_ns"]+=120_000_000
        for record in pc["records"]:record["first_write_ns"]+=120_000_000
        self.assertIsNotNone(f.timing_eligibility(y,4))
        self.assertRefused(lambda:f.eligible(y,4),"fixed-schedule-inside-whole-observation")

    def test_exact_eof_and_fifo_identity(self):
        r,w=os.pipe2(os.O_NONBLOCK|os.O_CLOEXEC)
        try:
            self.assertTrue(f.same_pipe(os.fstat(r),os.fstat(w)))
            f.exact_token_write(w,f.GO,time.monotonic_ns()+100_000_000)
            os.close(w);w=-1
            f.exact_token_read(r,f.GO,time.monotonic_ns()+100_000_000)
        finally:
            os.close(r)
            if w>=0:os.close(w)
        for data,close in ((f.READY+b"x",True),(f.READY+f.READY,True),(f.READY[:-1],True),(f.READY,False)):
            r,w=os.pipe2(os.O_NONBLOCK|os.O_CLOEXEC)
            try:
                os.write(w,data)
                if close:os.close(w);w=-1
                self.assertRefused(lambda:f.exact_token_read(r,f.READY,time.monotonic_ns()+20_000_000))
            finally:
                os.close(r)
                if w>=0:os.close(w)

    def test_owned_wait4_specific_direct_child(self):
        child=subprocess.Popen([sys.executable,"-I","-B","-c","pass"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        other=subprocess.Popen([sys.executable,"-I","-B","-c","pass"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        waiter=None
        try:
            waiter=f.OwnedWait(child)
            self.assertTrue(waiter.wait(time.monotonic_ns()+f.SEC))
            got=waiter.finish()
            self.assertEqual(got["exit"],0)
            self.assertEqual(set(got),{"exit","reap_ns","user_us","system_us"})
            self.assertEqual(other.wait(timeout=1),0)
        finally:
            if waiter is not None:
                if child.returncode is None:waiter.terminate()
                waiter.close()
            elif child.poll() is None:child.kill();child.wait(timeout=2)
            if other.poll() is None:other.kill();other.wait(timeout=2)

    def test_missing_full_schedule_never_comparison(self):
        with tempfile.TemporaryDirectory() as d,patch.object(m,"context",return_value={"fixture":"finite-control"}):
            result=fm.inspect_all(Path(d),{})
            self.assertFalse(result["complete_qualified_schedule"])
            self.assertEqual(result["expected_rows"],6)
            self.assertEqual(result["attempted_rows"],0)
            self.assertIsNone(result["comparison"])
            self.assertIsNone(result["complete_exact_total_requests"])

if __name__=="__main__":unittest.main()
