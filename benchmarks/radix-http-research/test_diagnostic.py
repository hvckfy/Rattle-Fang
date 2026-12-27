import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest import mock
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import diagnostic_trace as o
import diagnostic_host as h
import diagnostic_study as d

def line(t,kind,detail="",g=-1):
    return f"M=1 P=0 G={g} {kind} Time={t}"+(" "+detail if detail else "")

def parsed_fixture():
    t0=1_000_000_000
    rows=[line(900_000_000,"Sync","N=1"),
          line(910_000_000,"RangeActive",'Name="GC concurrent mark phase" Scope=None')]
    for g in range(1,17):
        rows.append(line(950_000_000+g,"Log",f'Task=0 Category="fang-worker-ordinal" Message="{g-1}"',g))
    rows += [
        line(t0,"Log",'Task=0 Category="fang-phase-anchor" Message="begin"',40),
        line(t0+100,"StateTransition",'GoID=1 Running->Waiting Reason="sleep"',1),
        line(t0+200,"Sync","N=2"),
        line(t0+500,"StateTransition",'GoID=1 Waiting->Waiting Reason=""',40),
        line(t0+600,"RangeActive",'Name="GC concurrent mark phase" Scope=None'),
        line(t0+1_000_000,"StateTransition",'GoID=1 Waiting->Runnable Reason=""',40),
        line(t0+2_000_000,"StateTransition",'GoID=1 Runnable->Running Reason=""',1),
        line(t0+3_000_000,"RangeEnd",'Name="GC concurrent mark phase" Scope=None Attributes=[]'),
        line(t0+16_000_000_100,"Log",'Task=0 Category="fang-phase-anchor" Message="end"',40),
        line(t0+16_001_000_000,"Sync","N=3")]
    return rows

def anchors():
    return [{"name":"begin","before_ns":0,"after_ns":20},
            {"name":"end","before_ns":16_000_000_080,"after_ns":16_000_000_120}]

def raw():
    return {"latency_ns":[250_000]*o.COUNT,"late_ns":[0]*o.COUNT,"blocked_ns":[0]*o.COUNT}

class DiagnosticControls(unittest.TestCase):
    def timeline(self):
        return o.modeled_timeline(o.consume(parsed_fixture()),anchors(),16_000_000_000,16_010_000_000)
    def test_exact_generation_scope_and_conditional_model(self):
        v=self.timeline()
        self.assertEqual(v["sync_count"],3)
        self.assertEqual([x["state"] for x in v["worker_states"]["0"]],["Running","Waiting","Runnable","Running"])
        self.assertEqual(len(v["worker_states"]),16)
        self.assertEqual(v["ranges"][0]["category"],"GC-mark")
        self.assertTrue(v["ranges"][0]["left_censored"])
        self.assertFalse(v["physical_overlap_or_cause_claim"])
        self.assertTrue(v["causal_reader_fixup_unbounded_by_quantum"])
    def test_marker_generation_and_range_near_misses(self):
        rows=parsed_fixture()
        changed=[
            [l for l in rows if 'Message="15"' not in l],
            [l.replace('Task=0 Category="fang-worker-ordinal"','Task=1 Category="fang-worker-ordinal"',1) if 'Message="0"' in l else l for l in rows],
            [l.replace('Message="15"','Message="0"') for l in rows],
            [l.replace('N=2','N=4') for l in rows],
            [l.replace('Waiting->Waiting','Runnable->Runnable') for l in rows],
            [l for l in rows if 'RangeActive' not in l or 'Time=1000000600' in l],
            [l.replace('GoID=1 Waiting->Runnable','GoID=1 Running->Runnable') for l in rows],
            rows[:-1],
        ]
        for value in changed:
            with self.assertRaises(ValueError):o.consume(value)
    def test_model_anchor_boundaries_causal_quantization_not_hard_proof(self):
        v=self.timeline()
        bad=anchors();bad[1]["before_ns"]+=2_000_000;bad[1]["after_ns"]+=2_000_000
        with self.assertRaises(ValueError):
            o.modeled_timeline(o.consume(parsed_fixture()),bad,16_000_000_000,16_010_000_000)
        # Parsed timestamps can be incremented by the causal reader, even
        # beyond a quantum. Do not equate any nonzero model bound with
        # definite physical time. Equal parsed timestamp is refused.
        rows=parsed_fixture();rows[-2]=rows[-2].replace("17000000100","17000000101")
        result=o.modeled_timeline(o.consume(rows),anchors(),16_000_000_000,16_010_000_000)
        self.assertFalse(result["physical_overlap_or_cause_claim"])
        self.assertTrue(result["causal_reader_fixup_unbounded_by_quantum"])
        broken=copy.deepcopy(v);broken["worker_states"]["0"][1]["start"][0]+=1
        with self.assertRaises(ValueError):o.validate_timeline(broken,anchors(),16_000_000_000,16_010_000_000)
    def test_exact_due_cluster_sample_not_send(self):
        r=raw();r["late_ns"][0]=2_000_000;r["late_ns"][3000]=1_666_667
        r["latency_ns"][0]=2_250_000;r["latency_ns"][3000]=1_916_667
        v=o.raw_diagnostics(r)
        self.assertEqual(len(v["clusters"]),1)
        self.assertEqual(v["clusters"][0]["sampled_timestamp_span_ns"],0)
        self.assertEqual(v["clusters"][0]["rows"][1]["due_ns"],333333)
        self.assertTrue(v["not_wire_send_timestamps"])
        self.assertNotIn("actual_send_ns",v["clusters"][0]["rows"][0])
        assoc=o.associations(v,self.timeline())
        self.assertFalse(assoc["physical_overlap_or_cause_claim"])
        first=next(x for x in assoc["selected"] if x["index"]==0)
        self.assertTrue(first["boundary_sensitive"])
        self.assertIn("parsed_model_overlap_lower_ns",first["overlap"]["Waiting"])
        self.assertNotIn("definite_physical_overlap_ns",first["overlap"]["Waiting"])
    def test_metrics_and_unavailable_not_zero(self):
        a,b=[],[]
        for name,kind in o.METRICS:
            if kind=="uint64":
                a.append({"name":name,"kind":kind,"uint":1});b.append({"name":name,"kind":kind,"uint":2})
            elif kind=="float64":
                a.append({"name":name,"kind":kind,"float":1.0});b.append({"name":name,"kind":kind,"float":2.0})
            else:
                a.append({"name":name,"kind":kind,"buckets":["-Inf","0","+Inf"],"counts":[1,2]})
                b.append({"name":name,"kind":kind,"buckets":["-Inf","0","+Inf"],"counts":[2,2]})
        data={"schema":"fang-radix-go-trace-anchors-v1","trace_bytes":10,"anchors":anchors(),
              "before":a,"after":b,"before_start_ns":-100,"before_end_ns":-1,
              "after_start_ns":16_000_000_150,"after_end_ns":16_000_000_200}
        result=o.metric_replay(data,16_000_000_000,16_010_000_000,10)
        self.assertEqual(result[o.METRICS[0][0]]["delta"],1)
        missing={"name":o.METRICS[0][0],"kind":"unavailable"}
        data["before"][0]=missing;data["after"][0]=missing
        self.assertEqual(o.metric_replay(data,16_000_000_000,16_010_000_000,10)[o.METRICS[0][0]]["status"],"unavailable")
        data["after"][0]={"name":o.METRICS[0][0],"kind":"uint64","uint":0}
        with self.assertRaises(ValueError):o.metric_replay(data,16_000_000_000,16_010_000_000,10)
    def test_host_missing_and_counter_reset(self):
        self.assertEqual(h.cpu_stat("usage_usec 4\n")["nr_throttled"]["status"],"unavailable")
        self.assertEqual(h.counter_delta(h.measured(1),h.measured(2)),h.measured(1))
        with self.assertRaises(ValueError):h.counter_delta(h.measured(2),h.measured(1))
        with self.assertRaises(ValueError):h.counter_delta(h.measured(1),h.missing())
        with self.assertRaises(ValueError):h.cpu_stat("usage_usec 4\nusage_usec 5\n")
        p=h.pressure("some avg10=0.00 avg60=0.00 avg300=0.00 total=8\n")
        self.assertEqual(p["some"],h.measured(8));self.assertEqual(p["full"],h.missing())
    def test_fixed_schedule_and_budget(self):
        self.assertEqual(len(d.SCHEDULE),8)
        self.assertEqual(set(d.SCHEDULE),{(c,r,a) for c in ("404","wild") for r in (1,2) for a in ("U","I")})
        self.assertTrue(d.budget(2,1,list(d.SCHEDULE),3)["prospective_fit"])
        self.assertFalse(d.budget(2,1,list(d.SCHEDULE),1500_000_000_002)["prospective_fit"])
        self.assertEqual(d.EXPECTED["U"],d.primary.ORIGINAL_V1_2_IMAGES["client"])
    def test_refused_shape_never_overhead(self):
        rows=[{"case":c,"rep":r,"arm":a,"status":"load-refused","diagnostic_status":"not-requested"} for c,r,a in d.SCHEDULE]
        result=d.pairs(rows)
        self.assertTrue(all(x["status"]=="observer-overhead-not-cleanly-quantifiable" and "descriptive_I_over_U_percent" not in x for x in result["pairs"]))
    def test_privacy_and_projection_sources(self):
        original=(HERE/"client.go").read_text()
        i=(HERE/"diagnostic_client.go").read_text()
        for old,new in (
            ("\t\t\tready.Done()\n\t\t\t<-start","\t\t\tdiagnosticWorker(i)\n\t\t\tready.Done()\n\t\t\t<-start"),
            ("\tready.Wait()\n\tvar beat *heartbeat","\tready.Wait()\n\tdiagnosticBeforeMetrics()\n\tvar beat *heartbeat"),
            ("\tclose(start)\n\tdone.Wait()","\tdiagnosticAnchor(begin, \"begin\")\n\tclose(start)\n\tdone.Wait()"),
            ("\tout.Workers = traces\n","\tdiagnosticAnchor(begin, \"end\")\n\tdiagnosticAfterMetrics()\n\tout.Workers = traces\n"),
        ):
            self.assertEqual(i.count(new),1);i=i.replace(new,old,1)
        begin=i.index("\tif *rate != 3000 ||")
        end=i.index("\tif err := json.NewEncoder(os.Stdout).Encode(out);")
        self.assertEqual(i[begin:end].count("out := measure("),1)
        i=i[:begin]+"\tout := measure(address, want, *clients, *perClient, *batch, *trace, *stagger, *rate)\n"+i[end:]
        self.assertEqual(i,original)
        driver=(HERE/"diagnostic_study.py").read_text()
        self.assertIn('row["readiness"],ready_e=unpaced(u,',driver)
        self.assertIn('row["warmup"],warm_e=unpaced(u,',driver)
        self.assertIn('shutil.rmtree(private)',driver)

def id_of(raw):
    return {"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}

def stream_receipt(**delta):
    item={"eof":True,"natural_exit":0,"guard_reason":None,"guard_terminated_child":False,
          "observed_ns":10,"stdout":id_of(b"synthetic parsed"),"stderr":id_of(b"")}
    item.update(delta)
    reason=o.stream_reason(item)
    return item|{"reason":reason,"status":"admitted" if reason is None else "refused"}

class PreparedDecoderControls(unittest.TestCase):
    def test_strict_operational_receipt_and_natural_late_boundary(self):
        clean=stream_receipt()
        self.assertEqual(o.validate_stream(clean)["status"],"admitted")
        cases=[
            {"natural_exit":1},{"stderr":id_of(b"fixed failure")},{"stderr":None},
            {"stdout":id_of(b"")},{"natural_exit":None,"eof":False},
            {"guard_reason":"timeout","observed_ns":o.DECODE_LIMIT_NS},
            {"guard_reason":"timeout","natural_exit":None,"observed_ns":o.DECODE_LIMIT_NS,"guard_terminated_child":True},
            {"guard_reason":"selector-expired-before-deadline","natural_exit":None,"eof":False,
             "observed_ns":o.DECODE_LIMIT_NS-1},
            {"guard_reason":"wait-expired-before-deadline","natural_exit":None,"eof":True,
             "observed_ns":o.DECODE_LIMIT_NS-1},
            {"guard_reason":"utf8","natural_exit":None,"eof":False},
        ]
        for delta in cases:
            receipt=stream_receipt(**delta)
            self.assertEqual(o.validate_stream(receipt)["status"],"refused")
            with self.assertRaises(ValueError):o.validate_stream(receipt|{"status":"admitted","reason":None})
        for delta in ({"observed_ns":o.DECODE_LIMIT_NS},{"observed_ns":True},{"observed_ns":-1},
                      {"guard_terminated_child":True},
                      {"guard_reason":"timeout","observed_ns":1},
                      {"guard_reason":"timeout","natural_exit":None,"eof":False,"observed_ns":o.DECODE_LIMIT_NS-1},
                      {"guard_reason":"timeout","natural_exit":0,"eof":False,"observed_ns":o.DECODE_LIMIT_NS},
                      {"guard_reason":"selector-expired-before-deadline","natural_exit":None,"eof":False,
                       "observed_ns":o.DECODE_LIMIT_NS},
                      {"guard_reason":"selector-expired-before-deadline","natural_exit":None,"eof":True,
                       "observed_ns":o.DECODE_LIMIT_NS-1},
                      {"guard_reason":"wait-expired-before-deadline","natural_exit":None,"eof":True,
                       "observed_ns":o.DECODE_LIMIT_NS},
                      {"guard_reason":"wait-expired-before-deadline","natural_exit":None,"eof":False,
                       "observed_ns":o.DECODE_LIMIT_NS-1},
                      {"stdout":{"bytes":o.PARSED_CAP+65537,"sha256":"1"*64}},
                      {"stderr":{"bytes":o.STDERR_CAP+1,"sha256":"1"*64}}):
            with self.assertRaises(ValueError):o.validate_stream(stream_receipt(**delta))

    def test_early_selector_or_wait_expiry_is_never_observed_timeout(self):
        self.assertEqual(o.selector_expiry(o.DECODE_LIMIT_NS-1),"selector-expired-before-deadline")
        self.assertEqual(o.selector_expiry(o.DECODE_LIMIT_NS),"timeout")
        self.assertEqual(o.selector_expiry(o.DECODE_LIMIT_NS+1),"timeout")
        class Process:
            def __init__(self,status,expires=False):
                self.status=status;self.expires=expires;self.waits=[];self.polls=0
            def poll(self):
                self.polls+=1;return self.status
            def wait(self,timeout):
                self.waits.append(timeout)
                if self.expires:raise o.prep.subprocess.TimeoutExpired("synthetic",timeout)
                return self.status
        start=100;limit=o.DECODE_LIMIT_NS;deadline=start+limit
        cases=[
            (deadline-100,deadline-1,None,True,(None,limit-1,"wait-expired-before-deadline"),1,0),
            (deadline-100,deadline,None,True,(None,limit,"timeout"),1,0),
            (deadline-100,deadline+1,None,True,(None,limit+1,"timeout"),1,0),
            (deadline-100,deadline-1,0,False,(0,limit-1,None),1,0),
            (deadline-100,deadline,0,False,(0,limit,"timeout"),1,0),
            (deadline,deadline,0,False,(0,limit,"timeout"),0,1),
        ]
        for before,after,status,expires,expected,waits,polls in cases:
            proc=Process(status,expires);clock=iter((before,after))
            self.assertEqual(o.observed_wait(proc,start,deadline,lambda:next(clock)),expected)
            self.assertEqual(len(proc.waits),waits)
            self.assertEqual(proc.polls,polls)

    def test_model_failure_drains_without_restarting_or_relaxing_model(self):
        def run(rows,receipt,accepted):
            seen=[];starts=[]
            def fake(go,binary,raw,stderr,out):
                starts.append(1)
                for item in rows:
                    seen.append(item)
                    yield item
                out.update(receipt)
            attempt={}
            with mock.patch.object(o,"lines_from_trace",side_effect=fake):
                if accepted:
                    parsed=o.decode_model(None,None,None,None,attempt)
                    self.assertEqual(parsed["sync_count"],3)
                else:
                    with self.assertRaises(ValueError):o.decode_model(None,None,None,None,attempt)
            self.assertEqual(seen,rows)
            self.assertEqual(starts,[1])
            self.assertEqual(attempt["decoder"],receipt)
            return attempt
        good=run(parsed_fixture(),stream_receipt(),True)
        self.assertEqual(good["parse_status"],"accepted")
        bad=run(["not a legal event",*parsed_fixture()],stream_receipt(),False)
        self.assertEqual(bad["parse_status"],"refused")
        self.assertEqual(bad["decoder"]["status"],"admitted")
        other=run(parsed_fixture(),stream_receipt(natural_exit=1),False)
        self.assertEqual(other["parse_status"],"accepted")
        self.assertEqual(other["decoder"]["status"],"refused")

    def test_full_trace_attempt_exact_prepared_identity_and_refusal(self):
        binding={"decoder":d.decoder_binding.EXPECTED_DECODER,"tool_receipt":id_of(b"tool"),
                 "tiny_report":id_of(b"tiny")}
        identity=d.attempt_identity(binding)
        before=identity|{"parse_status":"not-reached","selected_model_status":"not-reached"}
        d.validate_attempt(before,binding,False)
        accepted=identity|{"decoder":stream_receipt(),"parse_status":"accepted","selected_model_status":"accepted"}
        d.validate_attempt(accepted,binding,True)
        for delta in ({"decoder_image":id_of(b"other")},{"tool_receipt":id_of(b"other")},
                      {"fresh_tiny_report":id_of(b"other")},{"invocation":"go tool trace"},
                      {"parse_status":"refused"},{"decoder":stream_receipt(natural_exit=1)},
                      {"selected_model_status":"refused"}):
            with self.assertRaises(ValueError):d.validate_attempt(accepted|delta,binding,True)
        refused=accepted|{"parse_status":"refused","selected_model_status":"not-reached"}
        d.validate_attempt(refused,binding,False)
        with self.assertRaises(ValueError):d.validate_attempt(before,binding,True)
        self.assertEqual(d.EXPECTED["I"],{"bytes":6423945,"sha256":"26f54fc1d6978549bf55657f51bbb79533ffc428e534702f6b64fe2851eb6709"})

if __name__=="__main__":unittest.main()
