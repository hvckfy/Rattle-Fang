"""Hosted-only finite controls for the idle-only research envelope."""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import idle_measure as idle
import measure as m
import host

class IdleControls(unittest.TestCase):
    def refusal(self,call,*args):
        with self.assertRaises((ValueError,TypeError,KeyError)):call(*args)

    def test_exact_mirrored_schedule(self):
        plan=idle.schedule()
        self.assertEqual(len(plan),12)
        self.assertEqual([r["index"] for r in plan],list(range(1,13)))
        self.assertEqual([idle.namespace(r) for r in plan],[f"fang-231-idle-{i:02d}" for i in range(1,13)])
        self.assertTrue(all((r["clients"],r["requests_per_client"],r["batch"],r["wait_ms"])==(1,1,1,0) for r in plan))
        for geometry,values in m.GEOMETRIES.items():
            items=[r for r in plan if r["geometry"]==geometry]
            self.assertEqual(len(items),4)
            self.assertTrue(all((r["workers"],r["queue_capacity"])==values for r in items))
        for a,b in (("A","B"),("A","C"),("B","C")):
            self.assertEqual(sum(block.index(a)<block.index(b) for block in idle.BLOCKS),2)
        for bad in (0,13,True,"1"):self.refusal(idle.entry_at,bad)
        self.refusal(idle.namespace,{**plan[0],"wait_ms":20})

    def test_distinct_namespace_projection(self):
        initial,expected="net:[1]","net:[2]"
        caps={key:"0000000000000000" for key in host.CAPS}
        args=(initial,expected,expected,[{"ifname":"lo","flags":["LOOPBACK","UP"]}],[],[],1,1,(1,1,1,1),caps)
        self.assertEqual(host.validate_network(*args)["namespace_name"],host.NETNS_NAME)
        self.assertEqual(host.validate_network(*args,idle.namespace(idle.entry_at(12)))["namespace_name"],"fang-231-idle-12")
        self.refusal(host.validate_network,*args[:2],initial,*args[3:],"fang-231-idle-12")
        changed=list(args); changed[4]=[{"dst":"default"}]
        self.refusal(host.validate_network,*changed,"fang-231-idle-12")

    def test_exact_cleanup_witness(self):
        entry=idle.entry_at(1)
        with patch.dict(os.environ,{"GITHUB_SHA":"1"*40,"GITHUB_RUN_ID":"1","GITHUB_RUN_ATTEMPT":"1"}):
            ctx=idle.row_context(entry)
            prep={"network_namespace":"net:[2]"}
            good={"schema":"fang-231-idle-network-cleanup-v1",
                  **{k:ctx[k] for k in ("research_commit","run_id","attempt","row_index","namespace_name")},
                  "network_namespace":"net:[2]","removed":True,"namespace_empty":True,
                  "namespace_identity_verified":True,"namespace_roster_read_success":True,
                  "measurement_step_exit":1,"fresh_handle_absent_before_add":True}
            self.assertEqual(idle.clean_namespace_record(good,prep,entry,1),good)
            for key in ("removed","namespace_empty","namespace_identity_verified","namespace_roster_read_success",
                        "fresh_handle_absent_before_add"):
                for bad in (False,1):self.refusal(idle.clean_namespace_record,{**good,key:bad},prep,entry,1)
            for key,bad in (("network_namespace","net:[3]"),("namespace_name","fang-231-idle-02"),
                            ("row_index",2),("row_index",True),("measurement_step_exit",0),
                            ("measurement_step_exit",True),("run_id","2")):
                self.refusal(idle.clean_namespace_record,{**good,key:bad},prep,entry,1)
            self.refusal(idle.clean_namespace_record,good,prep,entry,0)
            self.refusal(idle.clean_namespace_record,{**good,"extra":True},prep,entry,1)

    def test_quiet_phase_adapter_exact(self):
        phase={"phase":"P3","offset_ns":100,"observation_complete":True}
        private={"raw":"not-retained-by-adapter"}
        sink={}
        def fake(*args,**kwargs):
            self.assertEqual(args[-1],"P3")
            self.assertEqual(kwargs["origin"],5)
            self.assertEqual(kwargs["page0"],{"anchors":{}})
            kwargs["sink"]["P3"]=phase
            return phase,private
        with patch.object(m,"snapshot",side_effect=fake):
            value,result=idle.parked_p1(None,None,None,[0,1],64,None,None,5,{"anchors":{}},sink)
        self.assertEqual(value,{**phase,"phase":"P1"})
        self.assertIs(result,private)
        self.assertEqual(sink,{"P1":value})
        def interrupted(*args,**kwargs):
            kwargs["sink"]["P3"]={"phase":"P3","observation_complete":False}
            raise ValueError("fixed")
        with patch.object(m,"snapshot",side_effect=interrupted):
            self.refusal(idle.parked_p1,None,None,None,[0,1],64,None,None,5,{},sink)
        self.assertEqual(sink,{"P1":{"phase":"P1","observation_complete":False}})

    def test_idle_wire_roster_and_no_partial_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp)
            for name in ("network-preparation.json","network-cleanup.json","admission.json","row.json"):
                (d/name).write_text("{}")
            idle.validate_wire(d,{"client_phases":{}},False)
            self.refusal(idle.validate_wire,d,{"client_phases":{}},True)
            self.refusal(idle.validate_wire,d,{"client_phases":{"warmup":{}}},False)
            (d/"measured.json").write_text("{}")
            self.refusal(idle.validate_wire,d,{"client_phases":{}},False)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{"GITHUB_SHA":"1"*40,"GITHUB_RUN_ID":"1","GITHUB_RUN_ATTEMPT":"1"}):
            d=Path(temp)
            result=idle.inspect_all(d,{})
            self.assertFalse(result["complete_eligible_comparison"])
            self.assertIsNone(result["comparison"])
            self.assertEqual(result["passed_rows"],0)
            self.assertEqual(len(result["raw_rows"]),12)
            (d/"row-01").mkdir()
            (d/"row-01"/"row.json").write_text("{}")
            result=idle.inspect_all(d,{})
            self.assertEqual(result["raw_rows"][0]["status"],"structural-refusal")
            self.assertIsNone(result["comparison"])

    def test_host_limits_replay(self):
        topology={str(i):{"physical_package_id":"0","core_id":str(i//2),
                          "thread_siblings_list":f"{2*(i//2)},{2*(i//2)+1}"} for i in range(4)}
        placement={"server":[0,1],"client":[2,3]}
        limits={key:{"soft":-1,"hard":-1} for key in ("STACK","AS","NPROC","NOFILE")}
        prep={"original_rlimits":limits}
        value={"schema":"fang-231-worker-residency-host-v1","cpu_affinity":[0,1,2,3],
               "cpu_model":"test","topology":topology,"effective_cpu_capacity":4.0,
               "quota_chain":[{"cpu_max":None,"scope":"v2-root-unlimited"},
                              {"cpu_max":"400000 100000","scope":"v2-non-root"}],
               "actual_host_init_cgroup_namespace":True,"runner_image":"test","kernel":"test",
               "limits":{"rlimits":limits,"pids_ancestors":[{"max":1200,"current":48}],
                         "memory_ancestors":[{"max":128*1024**2,"current":0}],
                         "address_space_budget_floor":8*1024*1024*1026+1024**3,"limits_unchanged":True}}
        idle.validate_host_replay(value,placement,prep)
        for group,key,new in (("quota_chain",1,{"cpu_max":"399999 100000","scope":"v2-non-root"}),
                              ("quota_chain",0,{"cpu_max":"max 100000","scope":"v2-root-unlimited"}),
                              ("limits","pids_ancestors",[{"max":1200,"current":49}]),
                              ("limits","memory_ancestors",[{"max":128*1024**2,"current":1}]),
                              ("limits","address_space_budget_floor",0),
                              ("limits","limits_unchanged",False)):
            bad=copy.deepcopy(value);bad[group][key]=new
            self.refusal(idle.validate_host_replay,bad,placement,prep)
        self.refusal(idle.validate_host_replay,value,{"server":[0,2],"client":[1,3]},prep)

    def test_exact_clean_server_terminal(self):
        good={"reaped":True,"forced":False,"exit":0,"stdout_drain_status":"eof","stdout_eof":True,
              "stdout_tail_bytes":0,"stdout_tail_sha256":m.sha(b""),"stderr_bytes":0,"stderr_sha256":m.sha(b"")}
        self.assertTrue(idle.clean_server(good))
        for key,bad in (("reaped",False),("forced",True),("exit",True),("stdout_drain_status","deadline"),
                        ("stdout_eof",False),("stdout_tail_bytes",1),("stderr_bytes",1),
                        ("stdout_tail_sha256","x")):
            self.assertFalse(idle.clean_server({**good,key:bad}))

if __name__=="__main__":
    unittest.main()
