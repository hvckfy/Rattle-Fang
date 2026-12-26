"""Finite hosted-only controls for the exact initial research recipe."""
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
        for cell in measure.CELLS:
            request,response=measure.payload(cell)
            self.assertEqual(len(request),cell[2])
            self.assertTrue(response)
        cell=measure.CELLS[0]
        rows=[{"server_exit":0,"count":32768,"measured":{"eligible":True,"rps":8000,
              "server_cpu_ticks":500}} for _ in range(6)]
        rate,count=measure.choose(cell,rows)
        self.assertEqual(rate,4000)
        self.assertGreaterEqual(count/rate,4)
        self.assertEqual(count%16,0)
        rows[0]["measured"]["eligible"]=False
        with self.assertRaises(ValueError): measure.choose(cell,rows)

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
