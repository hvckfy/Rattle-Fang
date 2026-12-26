"""Hosted-only finite controls for the fixed, qualification-only active schedule."""
import copy
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import active_measure as active
import measure as m

class ActiveControls(unittest.TestCase):
    def refusal(self,call,*args):
        with self.assertRaises((ValueError,TypeError,KeyError)):call(*args)

    def test_exact_schedule_and_counts(self):
        plan=active.schedule()
        self.assertEqual(len(plan),12)
        self.assertEqual([r["index"] for r in plan],list(range(1,13)))
        self.assertEqual([active.namespace(r) for r in plan],[f"fang-231-active-{i:02d}" for i in range(1,13)])
        self.assertEqual([(r["wait_ms"],r["geometry"]) for r in plan],
                         [(0,"A"),(0,"B"),(0,"C"),(20,"C"),(20,"B"),(20,"A"),
                          (20,"A"),(20,"B"),(20,"C"),(0,"C"),(0,"B"),(0,"A")])
        self.assertTrue(all((r["clients"],r["requests_per_client"],r["batch"])==(1024,64,16) for r in plan))
        for delay in (0,20):
            for geometry,values in m.GEOMETRIES.items():
                group=[r for r in plan if r["wait_ms"]==delay and r["geometry"]==geometry]
                self.assertEqual(len(group),2)
                self.assertTrue(all((r["workers"],r["queue_capacity"])==values for r in group))
        self.assertEqual(12*1024*64,786432)
        self.assertEqual(12*1024*4,49152)
        self.assertEqual(12*(1+1024*(4+64)),835596)
        for bad in (0,13,True,"1"):self.refusal(active.entry_at,bad)
        self.refusal(active.namespace,{**plan[0],"wait_ms":20})

    def test_fixed_actual_argument_profile(self):
        def words(clients,count,batch):
            return ("client","-port",1234,"-workload","json","-clients",clients,"-requests",count,"-batch",batch)
        for clients,count,batch,spread in ((1,1,1,0),(1024,4,16,1000),(1024,64,16,1000)):
            actual,profile=m.phase_launch("client",1234,clients,count,batch,spread)
            self.assertEqual(actual,words(clients,count,batch)+(("-stagger","1s") if spread else ()))
            self.assertEqual(profile,{"workload":"json","clients":clients,"requests_per_client":count,
                                      "batch":batch,"stagger_ms":spread,"rate":0,"trace":False})
        # Exact pre-existing default helper does not add a flag or profile.
        self.assertEqual(m.phase_launch("client",1234,1024,4,16,None),(words(1024,4,16),None))
        for bad in ((1024,4,16,0),(1,1,1,1000),(1024,64,16,999),(1024,64,16,1001),
                    (1024,4,16,True),(True,1,1,0),(1024,8,16,1000),(1024,64,1,1000),
                    (256,64,16,1000),(1024,64,16,"1000")):
            self.refusal(m.phase_launch,"client",1234,*bad)

    def wire_fixture(self,d):
        row={"client_phases":{}}
        for name in ("network-preparation.json","network-cleanup.json","admission.json","row.json"):
            (d/name).write_text("{}")
        for name,clients,count,batch,spread in (("readiness",1,1,1,0),("warmup",1024,4,16,1000),
                                               ("measured",1024,64,16,1000)):
            elapsed=1_000_100_000 if spread else 1000
            raw={"elapsed_ns":elapsed,"connections":clients*math.ceil(count/batch),
                 "latency_ns":[100]*(clients*count),"errors":[]}
            data=m.strict.canonical_json(raw)
            value=m.phase_shape(raw,clients,count,batch,0,elapsed+1000)
            _,profile=m.phase_launch("client",1234,clients,count,batch,spread)
            value.update(raw_client_stdout=m.strict.digest(data),stderr_bytes=0,stderr_sha256=m.sha(b""),
                         tcp_before=active.ZERO_TCP,tcp_after=active.ZERO_TCP,tcp_delta=active.ZERO_TCP,
                         child_cpu_ns=100,timed_out=False,post_client_observation_failure=None,launch_profile=profile)
            m.write_phase(d,name,value,row,data)
        return row

    def rewrite(self,d,row,name,value):
        path=d/(name+".json")
        path.write_bytes(m.strict.canonical_json(value))
        row["client_phases"][name]["identity"]=m.identity(path)

    def test_full_wire_profile_and_absolute_tcp(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp);row=self.wire_fixture(d)
            values=active.validate_wire(d,row,True)
            self.assertEqual(set(values),{"readiness","warmup","measured"})
            baseline=values["warmup"]
            for key,bad in (("stagger_ms",0),("rate",1),("trace",True),("clients",True)):
                altered=copy.deepcopy(baseline);altered["launch_profile"][key]=bad
                self.rewrite(d,row,"warmup",altered)
                self.refusal(active.validate_wire,d,row,True)
            self.rewrite(d,row,"warmup",{**baseline,"tcp_before":{**active.ZERO_TCP,"RetransSegs":1},
                         "tcp_after":{**active.ZERO_TCP,"RetransSegs":1}})
            self.refusal(active.validate_wire,d,row,True)
            self.rewrite(d,row,"warmup",baseline)
            # Even a plausible count-valid short raw phase cannot qualify
            # as the source-defined one-second spread.
            original=d/"warmup-stdout.json";old_data=original.read_bytes()
            raw=m.strict.exact_json(old_data);raw["elapsed_ns"]=999_999_999
            data=m.strict.canonical_json(raw);original.write_bytes(data)
            altered={**baseline,"elapsed_ns":raw["elapsed_ns"],"raw_client_stdout":m.strict.digest(data)}
            row["client_phases"]["warmup"]["original_stdout"]=m.identity(original)
            row["client_phases"]["warmup"]["summary"]=m.validate_client(altered,1024,4,16)
            self.rewrite(d,row,"warmup",altered)
            self.refusal(active.validate_wire,d,row,True)
            original.write_bytes(old_data)
            row["client_phases"]["warmup"]["original_stdout"]=m.identity(original)
            row["client_phases"]["warmup"]["summary"]=m.validate_client(baseline,1024,4,16)
            self.rewrite(d,row,"warmup",baseline)
            active.validate_wire(d,row,True)
            (d/"alternate.json").write_text("{}")
            self.refusal(active.validate_wire,d,row,True)

    def test_partial_wire_and_no_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp)
            for name in ("network-preparation.json","network-cleanup.json","admission.json","row.json"):
                (d/name).write_text("{}")
            active.validate_wire(d,{"client_phases":{}},False)
            self.refusal(active.validate_wire,d,{"client_phases":{}},True)
            self.refusal(active.validate_wire,d,{"client_phases":{"another":{}}},False)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{"GITHUB_SHA":"1"*40,"GITHUB_RUN_ID":"1","GITHUB_RUN_ATTEMPT":"1"}):
            d=Path(temp);result=active.inspect_all(d,{})
            self.assertFalse(result["complete_qualified_schedule"])
            self.assertIsNone(result["comparison"])
            self.assertEqual(result["passed_rows"],0)
            self.assertEqual(len(result["raw_rows"]),12)
            for key in ("complete_exact_readiness_requests","complete_exact_warmup_requests",
                        "complete_exact_measured_requests","complete_exact_total_requests"):
                self.assertIsNone(result[key])
            (d/"row-01").mkdir(); (d/"row-01"/"row.json").write_text("{}")
            result=active.inspect_all(d,{})
            self.assertEqual(result["raw_rows"][0]["status"],"structural-refusal")
            self.assertFalse(result["complete_qualified_schedule"])
            self.assertIsNone(result["comparison"])

    def test_exact_phase_order_and_quiet_window(self):
        end=2*m.SEC+300
        row={"phases":{"P0":{"offset_ns":0,"duration_ns":100},"P1":{"offset_ns":200,"duration_ns":100},
                       "P2":{"offset_ns":end,"duration_ns":100},"P3":{"offset_ns":end+m.QUIET,"duration_ns":100}},
             "readiness_end_offset_ns":200,"warmup_end_offset_ns":m.SEC+300,"measurement_end_offset_ns":end,
             "quiet_target_offset_ns":end+m.QUIET,"quiet_start_lateness_ns":0,"row_wall_ns":end+m.QUIET+100}
        values={"readiness":{"outer_wall_ns":100},"warmup":{"outer_wall_ns":m.SEC},"measured":{"outer_wall_ns":m.SEC}}
        active.validate_phase_order(row,values)
        for key,bad in (("readiness_end_offset_ns",199),("warmup_end_offset_ns",m.SEC+299),
                        ("measurement_end_offset_ns",end-1),("quiet_target_offset_ns",end+m.QUIET+1),
                        ("quiet_start_lateness_ns",True),("row_wall_ns",end+m.QUIET+99)):
            self.refusal(active.validate_phase_order,{**row,key:bad},values)
        for phase,bad in (("P1",199),("P2",end+500_000_001),("P3",end+m.QUIET-1)):
            altered=copy.deepcopy(row);altered["phases"][phase]["offset_ns"]=bad
            self.refusal(active.validate_phase_order,altered,values)

    def test_owned_cleanup_exact_scope(self):
        entry=active.entry_at(12)
        with patch.dict(os.environ,{"GITHUB_SHA":"1"*40,"GITHUB_RUN_ID":"1","GITHUB_RUN_ATTEMPT":"1"}):
            ctx=active.row_context(entry);prep={"network_namespace":"net:[2]"}
            good={"schema":"fang-231-active-network-cleanup-v1",
                  **{k:ctx[k] for k in ("research_commit","run_id","attempt","row_index","namespace_name")},
                  "network_namespace":"net:[2]","removed":True,"namespace_empty":True,
                  "namespace_identity_verified":True,"namespace_roster_read_success":True,
                  "measurement_step_exit":1,"fresh_handle_absent_before_add":True}
            self.assertEqual(active.clean_namespace_record(good,prep,entry,1),good)
            for key in ("removed","namespace_empty","namespace_identity_verified","namespace_roster_read_success",
                        "fresh_handle_absent_before_add"):
                self.refusal(active.clean_namespace_record,{**good,key:False},prep,entry,1)
            for key,bad in (("schema","fang-231-idle-network-cleanup-v1"),("namespace_name","fang-231-idle-12"),
                            ("network_namespace","net:[3]"),("row_index",11),("measurement_step_exit",0)):
                self.refusal(active.clean_namespace_record,{**good,key:bad},prep,entry,1)
            self.refusal(active.clean_namespace_record,good,prep,entry,0)

if __name__=="__main__":
    unittest.main()
