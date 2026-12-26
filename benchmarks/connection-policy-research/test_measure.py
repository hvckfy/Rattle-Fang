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
            for closing in (False,True):
                request,response=measure.expected_wire(cell,45678,closing)
                self.assertTrue(request.endswith(b"\r\n\r\n"))
                self.assertTrue(response.endswith(b'{"message":"Hello, World!"}' if cell[1]=="json" else b"Hello, World!"))
                self.assertEqual(b"Connection: close\r\n" in response,closing)
                if cell[2] in ("conn32early","conn32late","conn32double"):
                    self.assertEqual(len(request.split(b"\r\n")[1:-2]),32)
        with self.assertRaises(ValueError): measure.expected_wire(measure.CELLS[0],9999,False)
        with self.assertRaises(ValueError): measure.expected_wire(("bad","plaintext","unknown"),45678,False)
        cell=measure.CELLS[0]
        rows=[{"server_exit":0,"count":32768,"measured":{"eligible":True,"rps":8000,
              "server_cpu_ticks":500}} for _ in range(6)]
        rate,count=measure.choose(cell,rows)
        self.assertEqual(rate,4000)
        self.assertGreaterEqual(count/rate,4)
        self.assertEqual(count%16,0)
        rows[0]["measured"]["eligible"]=False
        with self.assertRaises(ValueError): measure.choose(cell,rows)

    def test_raw_metrics_fail_closed(self):
        count=1024
        rate=10000
        connects=measure.run.rated_connections(measure.CLIENTS,count//measure.CLIENTS,measure.BATCH)
        raw={"elapsed_ns":102400000,"connections":connects,"latency_ns":[1000000]*count,"errors":[],
             "blocked_ns":[0]*count,"late_ns":[10000]*count,
             "dial_ns":[50000]*(connects-measure.CLIENTS)+[0]*(count-connects+measure.CLIENTS),
             "cpu_ns":50000000,"heartbeat_ns":100000,"heartbeat_expirations":1024}
        self.assertTrue(measure.raw_metrics(raw,0,rate,count)["load"]["rate_met"])
        for bad in ({**raw,"latency_ns":[1000000]*(count-1)},
                    {**raw,"connections":connects+1},{**raw,"cpu_ns":0},
                    {**raw,"late_ns":[-1]*count},{**raw,"dial_ns":[0]*count},
                    {**raw,"blocked_ns":[1000001]*count},{**raw,"heartbeat_expirations":0},
                    {**raw,"errors":["synthetic failure"]}):
            with self.assertRaises((ValueError,TypeError)):
                measure.raw_metrics(bad,0,rate,count)
        with self.assertRaises(ValueError): measure.raw_metrics(raw,1,rate,count)

    def test_exact_native_generated_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            top = Path(temp)
            root = top / "native"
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
            aliases = {"bazel-native": execution, "bazel-out": out,
                       "bazel-bin": bin_dir, "bazel-testlogs": logs}
            for name, target in aliases.items():
                (root / name).symlink_to(target)
            status = b"".join(b"?? " + name.encode() + b"\0" for name in aliases)
            receipt, _, lock = ng.native_generated(root,directories,status)
            self.assertIsNone(lock)
            self.assertEqual(set(receipt["aliases"]), set(aliases))
            for bad in (status + b"?? stranger\0", status + b" M tracked\0",
                        status + b"?? bazel-bin\0", status[:-1]):
                with self.assertRaises(ValueError):
                    ng.native_generated(root,directories,bad)
            (root / "bazel-bin").unlink()
            (root / "bazel-bin").symlink_to(logs)
            with self.assertRaises(ValueError):
                ng.native_generated(root,directories,status)
            (root / "bazel-bin").unlink()
            (root / "bazel-bin").symlink_to(bin_dir)
            lock_path = root / "MODULE.bazel.lock"
            lock_status = status + b"?? MODULE.bazel.lock\0"
            lock_path.write_bytes(b'{"lockFileVersion":27}\n')
            with self.assertRaises(ValueError):
                ng.native_generated(root,directories,lock_status)
            lock_path.unlink()
            lock_path.symlink_to(top / "absent")
            with self.assertRaises(ValueError):
                ng.native_generated(root,directories,lock_status)
            lock_path.unlink()
            lock_path.write_bytes(b'{"lockFileVersion":28}\n')
            generated=ng.native_generated(root,directories,lock_status)
            receipt,_,lock=generated
            self.assertEqual(lock,b'{"lockFileVersion":28}\n')
            artifact=top/"evidence";artifact.mkdir()
            retired=ng.retire_native_generated(root,artifact,generated)
            self.assertTrue(retired["clean_tracked_untracked_and_ignored"])
            self.assertEqual((artifact/"candidate-generated-module-lock.json").read_bytes(),lock)
            self.assertFalse(any((root/name).exists() or (root/name).is_symlink() for name in aliases))
            self.assertTrue(bin_dir.is_dir() and logs.is_dir())


    def test_quota_root_and_nonroot(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            self.assertEqual(measure.effective_quota(root,"/",4)[0],4)
            nested=root/"one";nested.mkdir()
            (nested/"cpu.max").write_text("400000 100000\n")
            self.assertEqual(measure.effective_quota(root,"/one",4)[0],4)
            (nested/"cpu.max").write_text("100000 100000\n")
            with self.assertRaises(ValueError): measure.effective_quota(root,"/one",4)
            (nested/"cpu.max").unlink()
            with self.assertRaises(ValueError): measure.effective_quota(root,"/one",4)

if __name__=="__main__":
    unittest.main()
