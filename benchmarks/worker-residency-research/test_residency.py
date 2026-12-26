"""Hosted-only finite refusal controls for the private observer and replay."""
import copy
import os
import time
from pathlib import Path
import stat
from types import SimpleNamespace
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import observe as o
import host
import measure as m

class Controls(unittest.TestCase):
    def refusal(self,call,*args):
        with self.assertRaises((ValueError,TypeError,KeyError)):call(*args)

    def test_schedule(self):
        plan=m.schedule()
        self.assertEqual(len(plan),24)
        self.assertEqual([x["index"] for x in plan],list(range(1,25)))
        self.assertEqual(sum(x["clients"]*x["requests_per_client"] for x in plan),1572864)
        self.assertEqual(24*(m.CLIENTS*m.WARMUP_PER_CLIENT+1)+1572864,1671192)
        for delay in (0,20):
            for geometry,geometry_values in m.GEOMETRIES.items():
                group=[x for x in plan if x["wait_ms"]==delay and x["geometry"]==geometry]
                self.assertEqual(len(group),4)
                self.assertTrue(all((x["workers"],x["queue_capacity"])==geometry_values for x in group))
        self.assertEqual(m.GEOMETRIES["A"][0]+m.GEOMETRIES["A"][1],1088)
        self.assertEqual(m.GEOMETRIES["B"][0]+m.GEOMETRIES["B"][1],1088)
        self.assertEqual(m.GEOMETRIES["C"][0]+m.GEOMETRIES["C"][1],2048)

    def cohort(self):
        pid=100; workers=4
        fd={0:"pipe:[22]",1:"pipe:[23]",2:"/private/test",3:"socket:[9]",4:"anon_inode:[eventpoll]"}
        def task(tid,call,args):
            return {"tid":tid,"start":tid+2,"state":"S","syscall":(call,tuple(args),0x800000+tid*0x20000),"ticks":1,"switches":2}
        tasks={pid:task(pid,7,[0]*6),101:task(101,0,[0,0x1000,8192,0,0,0]),
               102:task(102,202,[0x4000,128,1,0,0,0]),103:task(103,202,[0x4000,128,1,0,0,0]),
               104:task(104,232,[4,0x3000,1,0xffffffff,0,0]),105:task(105,232,[4,0x3000,1,0xffffffff,0,0])}
        return tasks,fd,pid,workers

    def test_exact_parked_roles(self):
        tasks,fd,pid,w=self.cohort()
        park=o.parked(tasks,pid,w,fd,"socket:[9]","pipe:[22]")
        self.assertEqual(o.parked_receipt(park,park,w)["futex"],2)
        mutations=[(101,0,[0,0x1000,1,0,0,0]),(101,0,[1,0x1000,8192,0,0,0]),
                   (102,202,[0x4004,128,1,0,0,0]),(102,202,[0x4000,0,1,0,0,0]),
                   (102,202,[0x4000,128,1,0x2000,0,0]),(104,232,[4,0x3000,1,0,0,0]),
                   (104,232,[4,0x3000,2,0xffffffff,0,0]),(104,232,[5,0x3000,1,0xffffffff,0,0])]
        for tid,call,args in mutations:
            bad=copy.deepcopy(tasks);bad[tid]["syscall"]=(call,tuple(args),bad[tid]["syscall"][2])
            self.refusal(o.parked,bad,pid,w,fd,"socket:[9]","pipe:[22]")
        for bad in ({**fd,0:"pipe:[99]"}, {**fd,4:"anon_inode:[eventfd]"}, {**fd,5:"socket:[10]"}):
            self.refusal(o.parked,tasks,pid,w,bad,"socket:[9]","pipe:[22]")
        mismatched=copy.deepcopy(park);mismatched["ids"][102]+=1
        self.refusal(o.parked_receipt,park,mismatched,w)
        a={"parked":park,"fd":fd,"pipe":(1,22)}
        self.assertTrue(o.same_quiet(a,a))
        for modify in ("parked","fd","pipe"):
            b=copy.deepcopy(a)
            if modify=="parked":b["parked"]["ids"][102]+=1
            if modify=="fd":b["fd"][3]="socket:[33]"
            if modify=="pipe":b["pipe"]=(1,99)
            self.refusal(o.same_quiet,a,b)

    def test_swap_watchers_and_private_identities(self):
        tasks,fd,pid,w=self.cohort()
        a=o.parked(tasks,pid,w,fd,"socket:[9]","pipe:[22]")
        tasks[102]["syscall"],tasks[104]["syscall"]=tasks[104]["syscall"],tasks[102]["syscall"]
        b=o.parked(tasks,pid,w,fd,"socket:[9]","pipe:[22]")
        self.refusal(o.parked_receipt,a,b,w)  # unstable roles inside a bracket
        self.assertTrue(o.same_quiet({"parked":a,"fd":fd,"pipe":(1,22)},
                                     {"parked":b,"fd":fd,"pipe":(1,22)}))  # legitimate workload reassignment

    def test_owned_fifo_and_syscall_shapes(self):
        fifo=SimpleNamespace(st_mode=stat.S_IFIFO,st_dev=1,st_ino=8)
        self.assertEqual(o.pipe_identity(fifo,fifo),(1,8))
        for other in (SimpleNamespace(st_mode=stat.S_IFREG,st_dev=1,st_ino=8),
                      SimpleNamespace(st_mode=stat.S_IFIFO,st_dev=2,st_ino=8),
                      SimpleNamespace(st_mode=stat.S_IFIFO,st_dev=1,st_ino=9)):
            self.refusal(o.pipe_identity,fifo,other)
        self.assertIsNone(o.syscall("running"))
        self.assertEqual(o.syscall("202 0x4000 0x80 0x1 0x0 0x0 0x0 0x9000 0x1000")[0],202)
        for bad in ("202 0x1","202 0x1 0x2 0x3 0x4 0x5 0x6 0x10000000000000000 0x1",
                    "unknown", "202 1 0x2 0x3 0x4 0x5 0x6 0x7 0x8"):
            self.refusal(o.syscall,bad)

    def test_no_huge_or_low_bits(self):
        fields={"KernelPageSize":"4 kB","MMUPageSize":"4 kB",
            "THPeligible":"0","VmFlags":"rd wr mr mw me ac sd",**{k:"0 kB" for k in o.HUGE}}
        row={"class":"anonymous-private-writable","inode":0,"major":0,"minor":0,"fields":fields}
        self.assertTrue(o.huge_safe(row))
        for field,value in (("KernelPageSize","2048 kB"),("MMUPageSize","2048 kB"),("AnonHugePages","2048 kB"),
                            ("Private_Hugetlb","2048 kB"),("THPeligible","1"),("VmFlags","rd wr ht"),
                            ("VmFlags","rd wr hg"),("VmFlags","rd wr sh")):
            bad=copy.deepcopy(row);bad["fields"][field]=value
            self.assertFalse(o.huge_safe(bad))
        self.assertEqual(o.page_flags((1<<63)|(1<<56)|0x1234),(1<<63)|(1<<56))
        self.refusal(o.page_flags,(1<<63)|(1<<62))
        present=1<<63; exclusive=1<<56
        a={2:(0,)*17,3:(present|exclusive,)*17}
        b={2:(present,)*17,3:(present|exclusive,)*17}
        full=o.page_summary(a,b,2);m.replay_pages(full,2)
        self.assertEqual(full["offsets"][0]["transitions"]["absent-to-present"],1)
        self.assertEqual(full["offsets"][0]["after_exclusive_hint"],1)
        partial=o.page_summary(a,{2:b[2]},2);m.replay_pages(partial,2)
        self.assertEqual(partial["status"],"partial-descriptive-only")
        self.assertEqual(o.page_summary(a,{},2)["status"],"unavailable")
        bad=copy.deepcopy(full);bad["offsets"][0]["transitions"]["absent-to-present"]+=1
        self.refusal(m.replay_pages,bad,2)
        bad=copy.deepcopy(full);bad["offsets"][0]["after_exclusive_hint"]=3
        self.refusal(m.replay_pages,bad,2)

    def test_tcp_and_closed_loop(self):
        zero={name:0 for name in o.TCP_FIELDS}
        self.assertEqual(o.tcp_delta(zero,zero),zero)
        self.refusal(o.tcp_delta,{**zero,"RetransSegs":1},zero)
        source={"elapsed_ns":100,"connections":1,"latency_ns":[30,40],"errors":[]}
        projected=m.phase_shape(source,1,2,16,0,110)
        self.assertTrue(projected["wire_complete"])
        for bad in ({**source,"errors":["private"]},{**source,"connections":0},{**source,"latency_ns":[1]}):
            self.assertFalse(m.phase_shape(bad,1,2,16,0,110)["wire_complete"])
        for bad in ({**source,"heartbeat_ns":1},{**source,"latency_ns":[False,40]},{**source,"elapsed_ns":111}):
            self.refusal(m.phase_shape,bad,1,2,16,0,110)
        good={**projected,"timed_out":False,"post_client_observation_failure":None,"stderr_bytes":0,
              "tcp_before":zero,"tcp_after":zero,"tcp_delta":zero,"child_cpu_ns":100}
        self.assertEqual(m.validate_client(good,1,2,16)["requests"],2)
        for bad in ({**good,"timed_out":True},{**good,"stderr_bytes":1},{**good,"post_client_observation_failure":"OSError"},
                    {**good,"tcp_after":{**zero,"RetransSegs":1},"tcp_delta":{**zero,"RetransSegs":1}}):
            self.refusal(m.validate_client,bad,1,2,16)

    def test_retained_phase_and_activity_projection(self):
        workers=4
        maps={kind:{"mappings":0,**{k:0 for k in o.MAP_METRICS}} for kind in o.CLASSES}
        maps["anonymous-private-writable"]={"mappings":1,**{k:8*4096 for k in o.MAP_METRICS}}
        base={"phase":"P2","offset_ns":100,"observation_complete":True,
              "scope":"process RSS/PSS; excludes kernel and other processes",
              "status_bytes":{k:0 for k in o.MEM},"rollup_bytes":{k:0 for k in o.ROLL},
              "threads":workers+2,"duration_ns":100,
              "fd_types":{"listener":1,"other-socket":2,"pipe":2,"eventpoll":1,"eventfd":1,"other":1},
              "fd_observation":{"vanished_during_active_snapshot":1,"stable_required":False},
              "mappings":maps,"stack_pointer_containing_vmas":{"coverage":{"threads":workers+2,"matched":2,
               "missing_or_active":3,"outside":1},"unique_mappings":1,"overlaps_mapping_classes":True,
               "metrics":{k:4096 for k in o.MAP_METRICS}}}
        m.validate_phase(base,"P2",workers)
        changes=(("mappings","extra",{}),("fd_types","other-socket",-1),("fd_types","eventpoll",True),
                 ("fd_observation","vanished_during_active_snapshot",-1),("fd_observation","stable_required",True),
                 ("stack_pointer_containing_vmas","unique_mappings",2),
                 ("stack_pointer_containing_vmas","overlaps_mapping_classes",False))
        for group,key,value in changes:
            bad=copy.deepcopy(base);bad[group][key]=value
            self.refusal(m.validate_phase,bad,"P2",workers)
        bad=copy.deepcopy(base);bad["stack_pointer_containing_vmas"]["coverage"]["outside"]+=1
        self.refusal(m.validate_phase,bad,"P2",workers)
        bad=copy.deepcopy(base);bad["stack_pointer_containing_vmas"]["metrics"]["Rss"]=9*4096
        self.refusal(m.validate_phase,bad,"P2",workers)
        activity={"workers":workers,"worker_positive_tick_count":2,"worker_total_tick_delta":3,
                  "all_thread_context_switch_delta":10,"coarse_tick_coverage_not_execution_proof":True}
        m.validate_activity(activity,workers)
        for key,value in (("workers",3),("worker_positive_tick_count",5),("worker_total_tick_delta",1),
                          ("all_thread_context_switch_delta",-1),("coarse_tick_coverage_not_execution_proof",False),
                          ("worker_positive_tick_count",True)):
            self.refusal(m.validate_activity,{**activity,key:value},workers)

    def test_retained_page_phase_cross_coverage(self):
        def phase(anchors,flags,stable=True,status=None):
            return {"map_identity_stable_in_bracket":stable,"optional_page_phase":{
                "status":status or ("full" if flags==4 else "partial-or-unavailable"),
                "candidate_anchors":anchors,"stable_flags":flags,"expected_workers":4,
                "no_addresses_or_low_bits_retained":True}}
        a=phase(4,3);b=phase(3,2)
        flags={1:(0,)*17,2:(0,)*17};p=o.page_summary(flags,flags,4)
        m.validate_page_cross(a,b,p,4)
        for bad in (phase(4,2),phase(3,4),phase(3,2,False),phase(3,2,status="full"),
                    phase(3,2,status="optional-page-read-or-eligibility-refused")):
            self.refusal(m.validate_page_cross,a,bad,p,4)
        self.refusal(m.validate_page_cross,a,phase(3,1),p,4)
        self.refusal(m.validate_page_cross,phase(4,4),phase(4,4),{**p,"coverage":4},4)
        empty=o.page_summary({}, {},4)
        m.validate_page_cross(a,phase(0,0,False,"optional-mapping-bracket-changed"),empty,4)

    def test_bounded_reaped_stdout_pipe_drain(self):
        for payload,close_writer,expected in ((b"",True,"eof"),(b"x",True,"eof"),
                                               (b"x"*128,True,"eof"),(b"x"*129,True,"overflow"),
                                               (b"x"*130,True,"overflow"),(b"x",False,"deadline"),
                                               (b"",False,"deadline")):
            reader,writer=os.pipe()
            try:
                if payload:os.write(writer,payload)
                if close_writer:
                    os.close(writer);writer=None
                with os.fdopen(reader,"rb",buffering=0) as stream:
                    reader=None
                    result=m.bounded_stdout_drain(stream,time.monotonic_ns()+1_000_000_000)
                self.assertEqual(result["stdout_drain_status"],expected)
                self.assertEqual(result["stdout_eof"],expected=="eof")
                self.assertEqual(result["stdout_tail_bytes"],min(len(payload),129))
                self.assertEqual(result["stdout_tail_sha256"],m.sha(payload[:129]))
            finally:
                if reader is not None:os.close(reader)
                if writer is not None:os.close(writer)

    def test_whole_core_group(self):
        topology={"0":{"physical_package_id":"0","core_id":"0","thread_siblings_list":"0,1"},
                  "1":{"physical_package_id":"0","core_id":"0","thread_siblings_list":"0,1"},
                  "2":{"physical_package_id":"0","core_id":"1","thread_siblings_list":"2,3"},
                  "3":{"physical_package_id":"0","core_id":"1","thread_siblings_list":"2,3"}}
        self.assertTrue(host.complete_whole_cores(topology,{"server":[0,1],"client":[2,3]}))
        self.assertFalse(host.complete_whole_cores(topology,{"server":[0,2],"client":[1,3]}))

if __name__=="__main__":
    unittest.main()
