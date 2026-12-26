"""Finite hosted-only controls for the exact targeted confirmation recipe."""
import tempfile
from pathlib import Path
import subprocess
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import measure
import native_gate as ng

class Tests(unittest.TestCase):
    def test_payloads_and_budget(self):
        self.assertEqual(measure.PLAN,{"ascii-64k":(2048,32768),"noop-64k":(2048,131072)})
        self.assertEqual(measure.exact_plan(),(3200.0,6553600))
        data=[]
        for cell in measure.CELLS:
            request,response=measure.payload(cell)
            self.assertEqual(len(request),65536)
            self.assertEqual(response,b"ok")
            data.append(request)
        self.assertEqual(data[0],data[1])
        self.assertEqual([x[1] for x in measure.CELLS],["validate-text","noop-body"])
        self.assertEqual(measure.MIN_TICKS,200)
        for label,bad in (("ascii-64k",(2048,49152)),("noop-64k",(2049,131072)),
                          ("noop-64k",(2048,131073)),("noop-64k",(2048,262144))):
            original=measure.PLAN[label]
            try:
                measure.PLAN[label]=bad
                with self.assertRaises(ValueError): measure.exact_plan()
            finally:
                measure.PLAN[label]=original

    def test_complete_both_image_qualification_and_no_posthoc_selection(self):
        cell=measure.CELLS[0]
        rate,count=measure.PLAN[cell[0]]
        order=measure.qualification_order()
        self.assertEqual(len(order),8)
        self.assertEqual(set(order),{(rep,arm) for rep in (1,2) for arm in measure.ARMS})
        rows=[{"rep":rep,"arm":arm,"part":"qualification","cell":cell[0],
               "count":count,"offered_rate":rate,"server_exit":0,
               "measured":{"eligible":True}} for rep,arm in order]
        self.assertTrue(measure.qualification_pass(rows,cell))
        for bad in (rows[:-1],rows+[rows[-1]],[rows[1],rows[0],*rows[2:]],
                    [{**rows[0],"count":count+16},*rows[1:]],
                    [{**rows[0],"offered_rate":rate+1},*rows[1:]]):
            with self.assertRaises(ValueError): measure.qualification_pass(bad,cell)
        rows[0]["measured"]["eligible"]=False
        self.assertFalse(measure.qualification_pass(rows,cell))
        match=[{"rep":rep,"arm":arm,"server_exit":0,"measured":{"eligible":False}}
               for rep,arm in measure.matched_order()]
        self.assertEqual(len(match),32)
        self.assertEqual(measure.analyze(match),{"status":"nonclean-no-paired-inference","samples":32})
        self.assertEqual(measure.analyze([match[1],match[0],*match[2:]])["status"],"incomplete")

    def test_only_paced_warmup_exempt_from_cpu_tick_floor(self):
        load={"client_limits":[]}
        delta={"RetransSegs":0}
        self.assertEqual(measure.phase_flags(load,199,delta,"measured"),["cpu-below-resolution"])
        self.assertEqual(measure.phase_flags(load,200,delta,"measured"),[])
        self.assertEqual(measure.phase_flags(load,1,delta,"warmup"),[])
        self.assertEqual(measure.phase_flags({"client_limits":["client-cpu"]},1,{"RetransSegs":1},"warmup"),
                         ["client-cpu","tcp-noise"])
        with self.assertRaises(ValueError): measure.phase_flags(load,1,delta,"other")

    def test_exact_isolated_network_shape(self):
        initial,private="net:[12]","net:[34]"
        links=[{"ifname":"lo","flags":["LOOPBACK","UP","LOWER_UP"]}]
        creds=(1001,1001,1001,1001)
        caps={k:"0000000000000000" for k in ("CapPrm","CapEff","CapAmb")}
        args=(initial,private,private,links,[],[],1001,1001,creds,caps)
        self.assertEqual(measure.validate_network(*args),
                         {"network_namespace":private,"init_network_namespace":initial,
                          "loopback_only":True,"network_namespace_name":"fang-564-64k-v11",
                          "runner_uid":1001,"runner_gid":1001,"no_permitted_effective_ambient_caps":True})
        # Same as init, detached from named netns, malformed namespace,
        # missing/extra/nonloopback/down/malformed link, nonlocal routes,
        # root/wrong process identity and any effective/permitted/ambient cap.
        for index,value in (
            (0,private),(1,"net:[56]"),(2,initial),(2,"net:[0]"),(2,"net:[34] extra"),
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
            with self.assertRaises(ValueError,msg=str(index)): measure.validate_network(*bad)

    def test_exact_native_generated_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            top = Path(temp)
            root = top / "active-positive-head"
            root.mkdir()
            subprocess.run(["git", "init", "--quiet", str(root)], check=True)
            base = top / "output-base"
            execution = base / "execroot" / "_main"
            out = execution / "bazel-out"
            bin_dir = out / "k8-fastbuild" / "bin"
            logs = out / "k8-fastbuild" / "testlogs"
            bin_dir.mkdir(parents=True)
            logs.mkdir()
            directories = {"workspace": root, "output_base": base, "execution_root": execution,
                           "output_path": out, "bazel-bin": bin_dir, "bazel-testlogs": logs}
            aliases = {"bazel-active-positive-head": execution, "bazel-out": out,
                       "bazel-bin": bin_dir, "bazel-testlogs": logs}
            for name, target in aliases.items():
                (root / name).symlink_to(target)
            status = b"".join(b"?? " + name.encode() + b"\0" for name in aliases)
            receipt, _, lock = ng.generated_state(root,root.name, directories, status)
            self.assertIsNone(lock)
            self.assertEqual(set(receipt["aliases"]), set(aliases))
            for bad in (status + b"?? stranger\0", status + b" M tracked\0",
                        status + b"?? bazel-bin\0", status[:-1]):
                with self.assertRaises(ValueError):
                    ng.generated_state(root,root.name, directories, bad)
            (root / "bazel-bin").unlink()
            (root / "bazel-bin").symlink_to(logs)
            with self.assertRaises(ValueError):
                ng.generated_state(root,root.name, directories, status)
            (root / "bazel-bin").unlink()
            (root / "bazel-bin").symlink_to(bin_dir)
            lock_path = root / "MODULE.bazel.lock"
            lock_status = status + b"?? MODULE.bazel.lock\0"
            lock_path.write_bytes(b'{"lockFileVersion":27}\n')
            with self.assertRaises(ValueError):
                ng.generated_state(root,root.name, directories, lock_status)
            lock_path.unlink()
            lock_path.symlink_to(top / "absent")
            with self.assertRaises(ValueError):
                ng.generated_state(root,root.name, directories, lock_status)
            lock_path.unlink()
            lock_path.write_bytes(b'{"lockFileVersion":28}\n')
            receipt, _, lock = ng.generated_state(root,root.name,directories,lock_status,base)
            self.assertEqual(lock,b'{"lockFileVersion":28}\n')
            self.assertEqual(ng.replay_generated(receipt,root.name),receipt)
            with self.assertRaises((ValueError,FileNotFoundError)):
                ng.generated_state(root,root.name,directories,lock_status,logs)
            with self.assertRaises(ValueError):
                ng.replay_generated({**receipt,"only_exact_generated_paths":False},root.name)
            with self.assertRaises(ValueError):
                ng.replay_generated(receipt,"another-name")
            self.assertTrue(bin_dir.is_dir() and logs.is_dir())


    def test_quota_root_and_nonroot(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            self.assertEqual(measure.effective_quota(root,"/",4)[0],4)
            nested=root/"one";nested.mkdir()
            (nested/"cpu.max").write_text("400000 100000\n")
            self.assertEqual(measure.effective_quota(root,"/one",4)[0],4)
            (nested/"cpu.max").write_text("100000 100000\n")
            with self.assertRaisesRegex(ValueError, "^invalid effective CPU quota$"):
                measure.effective_quota(root,"/one",4)
            (nested/"cpu.max").unlink()
            with self.assertRaises(ValueError): measure.effective_quota(root,"/one",4)

if __name__=="__main__":
    unittest.main()
