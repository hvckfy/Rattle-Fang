"""Finite hosted-only controls for the exact lower-rate controls recipe."""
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
        self.assertIn(measure.GROUP,("short","ordinary"))
        self.assertEqual(set(measure.GROUPS),{"short","ordinary"})
        short,short_plan,_,_=measure.GROUPS["short"]
        ordinary,ordinary_plan,_,_=measure.GROUPS["ordinary"]
        self.assertEqual(short_plan,{"empty":(4096,196608),"one":(4096,196608),"two":(4096,196608)})
        self.assertEqual(ordinary_plan,{"ordinary-json":(4096,262144),"ordinary-plaintext":(4096,262144)})
        self.assertEqual(measure.exact_plan("short"),(5760.0,23592960))
        self.assertEqual(measure.exact_plan("ordinary"),(5120.0,20971520))
        self.assertEqual([measure.payload(cell)[0] for cell in short],[b'""',b'"x"',b'"xx"'])
        self.assertEqual([measure.payload(cell)[1] for cell in short],[b"ok"]*3)
        self.assertEqual([measure.payload(cell)[0] for cell in ordinary],[b"",b""])
        self.assertEqual([measure.payload(cell)[1] for cell in ordinary],
                         [b'{"message":"Hello, World!"}',b"Hello, World!"])
        self.assertEqual(measure.MIN_TICKS,200)
        for group,label,bad in (("short","empty",(4096,196624)),("short","one",(4097,196608)),
                               ("ordinary","ordinary-json",(4096,262145)),
                               ("ordinary","ordinary-plaintext",(4096,262128))):
            plan=measure.GROUPS[group][1]
            original=plan[label]
            try:
                plan[label]=bad
                with self.assertRaises(ValueError): measure.exact_plan(group)
            finally:
                plan[label]=original
        with self.assertRaises(ValueError): measure.exact_plan("unknown")
    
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
