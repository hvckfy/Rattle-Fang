"""Finite source controls for bounded direct process evidence; hosted only."""
import copy
from pathlib import Path
import tempfile
import unittest
import driver as d
import check


class PairTests(unittest.TestCase):
    def sample(self,count=50,depth=0,case="literal"):
        lines=[]
        for n,k,c,layout,mode,rep in check.expected_rows(count):
            if (k,c)!=(depth,case): continue
            status,ident=check.CASES[c]
            if ident is None: ident=1
            ops,warm=check.budget(n,c,mode)
            value={"winner":ident,"body-limits":64 if c=="reader" else 0,
                   "dispatch":status*65536+(ident if status==200 else 0),"entry-run":200*65536+ident,
                   "route-policy":int(layout=="mounted"),"log-label":1}[mode]
            lines.append(f"ROUTER_SAMPLE {n} {k} {c} {layout} {mode} {rep} {ops} {warm} 100 {ops*value}")
        return lines

    def raw(self,lines):
        return ("\n".join(lines)+"\n").encode()

    def test_exact_direct_timing_roster(self):
        lines=self.sample()
        result=d.sample_rows(self.raw(lines),50,0,"literal")
        self.assertEqual(len(result),len(lines))
        for bad in (lines[1:],lines+[lines[-1]],lines[:1]+[lines[2],lines[1]]+lines[3:],
                    [lines[0].rsplit(" ",1)[0]+" 0"]+lines[1:],
                    [lines[0].replace(" 100 "," 0 ")]+lines[1:]):
            with self.assertRaises((ValueError,AssertionError)):d.sample_rows(self.raw(bad),50,0,"literal")
        arms={name:result for name in d.ARMS}
        summary=d.compare_cell(arms,50,0,"literal")
        self.assertEqual(summary["flat:winner"]["descriptive_percent_medians"]["indexed_base"],0.0)

    def test_wire_cross_arm_raw_identity(self):
        lines=[]
        for n in check.COUNTS:
            for c,(status,ident) in check.CASES.items():
                request=b"GET /x?q=x HTTP/1.1\r\nHost:x\r\n\r\n"
                response=f"HTTP/1.1 {status} status\r\n\r\n".encode()
                for layout in ("flat","mounted"):
                    lines.append(f"RADIX_WIRE {n} {c} {layout} {ident if ident is not None else 1} {request.hex()} {response.hex()}")
        self.assertEqual(len(d.wire_rows(self.raw(lines))),112)
        for bad in (lines[:-1],lines+[lines[0]],[lines[0].rsplit(" ",1)[0]+" zb"]+lines[1:],
                    [lines[0].replace(" 1 "," 7 ")]+lines[1:]):
            with self.assertRaises((ValueError,AssertionError)):d.wire_rows(self.raw(bad))

    def test_exclusive_setup_marker_progression(self):
        registered=b"RADIX_SETUP_REGISTERED 50 flat build 100\n"
        release=b"RADIX_SETUP_REGISTERED_RELEASE 50 flat build\n"
        done=b"RADIX_SETUP_DONE 50 flat build 200\n"
        done_release=b"RADIX_SETUP_DONE_RELEASE 50 flat build\n"
        self.assertIsNone(d.setup_phase(b"",{}))
        self.assertIsNone(d.setup_phase(registered[:-1],{}))
        self.assertEqual(d.setup_phase(registered,{}),("registered",registered[:-1].decode()))
        for late in (registered+release,registered+release[:1],registered+release+done,registered+b"\n"):
            with self.assertRaises(ValueError):d.setup_phase(late,{})
        earlier={"registered":{"marker":registered[:-1].decode()}}
        self.assertIsNone(d.setup_phase(registered,earlier))
        self.assertIsNone(d.setup_phase(registered+release[:-1],earlier))
        self.assertIsNone(d.setup_phase(registered+release,earlier))
        self.assertIsNone(d.setup_phase(registered+release+done[:-1],earlier))
        self.assertEqual(d.setup_phase(registered+release+done,earlier),("done",done[:-1].decode()))
        for late in (registered+release+done+done_release,registered+release+done+done_release[:1],
                     registered+done,registered+b"x",done):
            with self.assertRaises(ValueError):d.setup_phase(late,earlier)

    def test_physical_setup_receipt(self):
        lines=["RADIX_SETUP_REGISTERED 50 flat build 100","RADIX_SETUP_REGISTERED_RELEASE 50 flat build",
               "RADIX_SETUP_DONE 50 flat build 200","RADIX_SETUP_DONE_RELEASE 50 flat build"]
        live={"pid":42,"start_ticks":1000,"executable_device":22,"executable_inode":1234,"affinity":[0]}
        prefixes=[self.raw(lines[:1]),self.raw(lines[:3])]
        def prefix(raw):
            return {"bytes":len(raw),"sha256":check.sha(raw)}
        work={"setup_memory":{
              "registered":{"phase":"registered","marker":lines[0],"rss_kib":4000,"hwm_kib":4010,"affinity":[0],
                            "process_identity":copy.deepcopy(live),"observation_begin_ns":100,"observation_end_ns":200,
                            "stdout_before":prefix(prefixes[0]),"stdout_after":prefix(prefixes[0])},
              "done":{"phase":"done","marker":lines[2],"rss_kib":4050,"hwm_kib":4060,"affinity":[0],
                      "process_identity":copy.deepcopy(live),"observation_begin_ns":300,"observation_end_ns":400,
                      "stdout_before":prefix(prefixes[1]),"stdout_after":prefix(prefixes[1])}},
              "wall_ns":500,"max_rss_kib":4100}
        host={"selected":0}
        self.assertEqual(d.setup_receipt(self.raw(lines),work,50,"flat","build",host)["build_ns"],200)
        for kind in ("missing","wrong-marker","wrong-affinity","rss-peak","peak-reset","late-registered",
                     "marker-advanced","late-done","wrong-phase","overlap","changed-live-pid","changed-inode","changed-start"):
            bad=copy.deepcopy(work)
            if kind=="missing":bad["setup_memory"].pop("done")
            elif kind=="wrong-marker":bad["setup_memory"]["done"]["marker"]="wrong"
            elif kind=="wrong-affinity":bad["setup_memory"]["done"]["affinity"]=[1]
            elif kind=="rss-peak":bad["setup_memory"]["done"]["rss_kib"]=4200
            elif kind=="peak-reset":
                bad["setup_memory"]["done"]["rss_kib"]=3900
                bad["setup_memory"]["done"]["hwm_kib"]=3990
            elif kind=="late-registered":
                bad["setup_memory"]["registered"]["stdout_before"]=prefix(self.raw(lines[:2]))
                bad["setup_memory"]["registered"]["stdout_after"]=prefix(self.raw(lines[:2]))
            elif kind=="marker-advanced":
                bad["setup_memory"]["registered"]["stdout_after"]=prefix(prefixes[0]+b"R")
            elif kind=="late-done":
                bad["setup_memory"]["done"]["stdout_after"]=prefix(self.raw(lines))
            elif kind=="wrong-phase":bad["setup_memory"]["done"]["phase"]="registered"
            elif kind=="overlap":bad["setup_memory"]["done"]["observation_begin_ns"]=199
            elif kind=="changed-live-pid":bad["setup_memory"]["done"]["process_identity"]["pid"]=43
            elif kind=="changed-inode":bad["setup_memory"]["done"]["process_identity"]["executable_inode"]=1235
            else:bad["setup_memory"]["done"]["process_identity"]["start_ticks"]=1001
            with self.assertRaises(ValueError):d.setup_receipt(self.raw(lines),bad,50,"flat","build",host)
        for bad in (lines[:1]+lines[2:],lines[:3],lines[:1]+["RADIX_SETUP_REGISTERED_RELEASE 200 flat build"]+lines[2:]):
            with self.assertRaises(ValueError):d.setup_receipt(self.raw(bad),work,50,"flat","build",host)

    def test_exact_wall_cap_and_budget(self):
        # Even if wait4 notices an already completed child first, an
        # exceeded physical observed elapsed cap must be rejected.
        receipt={"limit_s":d.RUN_LIMIT,"poll_allowance_s":d.POLL_ALLOWANCE,
                 "wall_ns":(d.RUN_LIMIT+d.POLL_ALLOWANCE)*1_000_000_000}
        self.assertTrue(d.bounded_wall(receipt,d.RUN_LIMIT))
        for bad in (dict(receipt,wall_ns=receipt["wall_ns"]+1),
                    dict(receipt,limit_s=d.SETUP_LIMIT),dict(receipt,poll_allowance_s=2),
                    dict(receipt,wall_ns=0)):
            self.assertFalse(d.bounded_wall(bad,d.RUN_LIMIT))
        plan=d.schedule()
        valid=d.budget_values(1,2,plan)
        self.assertEqual(valid["scheduled_processes"],206)
        self.assertEqual(valid["maximum_remaining_seconds"],
                         sum(d.LIMITS[row["kind"]]+d.POLL_ALLOWANCE for row in plan)+d.RESERVE)
        with self.assertRaises(ValueError):d.budget_values(1,1+d.JOB_LIMIT*1_000_000_000,plan)

    def test_retained_process_replay_rejects_elapsed_over_cap(self):
        # Exercise the actual retained-replay entry, not only its predicate.
        # All other retained identities are valid and unchanged in each canary.
        raw=b"qualified stdout\n"
        test="synthetic exact test"
        arm="base-1"
        flags={"FANG_ROUTER_COUNT":"50"}
        binary={"bytes":123,"sha256":"a"*64}
        armdata={"base":{"names":{test:42},"binary":binary}}
        host={"selected":0}
        with tempfile.TemporaryDirectory() as tmp:
            log=Path(tmp)
            (log/"stdout.log").write_bytes(raw)
            (log/"stderr.log").write_bytes(b"")
            receipt_file=log/"receipt.json"
            for limit in d.LIMITS.values():
                receipt={"arm":arm,"test_id":42,"flags":flags,"binary":binary,"cpu":0,
                         "exact_exec_observed":True,"exit":50,"timeout":False,
                         "stderr_bytes":0,"stdout_sha256":check.sha(raw),"max_rss_kib":4000,
                         "limit_s":limit,"poll_allowance_s":d.POLL_ALLOWANCE,
                         "wall_ns":(limit+d.POLL_ALLOWANCE)*1_000_000_000}
                receipt_file.write_bytes(check.json_bytes(receipt))
                self.assertEqual(d.verify_process(log,armdata,arm,test,flags,host,limit),(receipt,raw))
                for bad in (dict(receipt,wall_ns=receipt["wall_ns"]+1),
                            dict(receipt,limit_s=limit+1),
                            dict(receipt,poll_allowance_s=d.POLL_ALLOWANCE+1),
                            dict(receipt,wall_ns=0)):
                    receipt_file.write_bytes(check.json_bytes(bad))
                    with self.assertRaises(ValueError):
                        d.verify_process(log,armdata,arm,test,flags,host,limit)

    def test_fixed_complete_schedule(self):
        rows=d.schedule()
        self.assertEqual(len(rows),206)
        self.assertEqual([x["kind"] for x in rows[:2]],["wire","wire"])
        self.assertEqual(len({(r["kind"],r["key"],r["arm"]) for r in rows}),len(rows))
        for c in d.CELLS:
            selected=[x for x in rows if x["kind"]=="measure" and x["key"]==d.cell_name(c)]
            self.assertEqual({x["arm"] for x in selected},set(d.ARMS))
            self.assertEqual(len(selected),4)
            self.assertEqual({x["flags"]["FANG_ROUTER_DEPTH"] for x in selected},{str(c[1])})


if __name__=="__main__":
    unittest.main()
