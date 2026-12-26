"""Hosted-only exact reversible source projection controls."""
import sys
import subprocess
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import dual_image as dual
import exchange_proof as ep


class ExactDualImage(unittest.TestCase):
    def test_exact_reversible_projection_and_rosters(self):
        manifest=dual.load()
        for row in manifest["changed_file_roster"]:
            path=row["path"]
            p=dual.source_bytes("canonical",path,manifest)
            i=dual.source_bytes("witness",path,manifest)
            steps=dual.groups(manifest,path)
            self.assertEqual(dual.forward(i,steps,True),p)
            self.assertEqual(dual.inverse(p,steps),i)
        self.assertEqual(len(dual.roster("canonical")),317)
        self.assertEqual(len(dual.roster("witness")),320)
        self.assertEqual(len(manifest["canonical_mutants"]),22)

    def test_repeated_and_deleted_projection_offsets(self):
        i=b"xyabcxyabc!"
        step={"path":"x","old":"abc","new":"","count":2,"offsets_bytes":[2,7]}
        p=dual.forward(i,[step],True)
        self.assertEqual(p,b"xyxy!")
        self.assertEqual(dual.inverse(p,[step]),i)
        for bad in ({**step,"count":1}, {**step,"offsets_bytes":[2,8]},
                    {**step,"old":""}, {**step,"new":"abc"}):
            with self.assertRaises(ValueError):
                dual.forward(i,[bad],True)
        step={"path":"x","old":"abc","new":"Z","count":2,"offsets_bytes":[2,7]}
        p=dual.forward(i,[step],True)
        self.assertEqual(p,b"xyZxyZ!")
        self.assertEqual(dual.inverse(p,[step]),i)
        with self.assertRaises(ValueError):
            dual.inverse(b"xyQxyZ!",[step])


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
            receipt, _, lock = dual.generated_state(root,root.name, directories, status)
            self.assertIsNone(lock)
            self.assertEqual(set(receipt["aliases"]), set(aliases))
            for bad in (status + b"?? stranger\0", status + b" M tracked\0",
                        status + b"?? bazel-bin\0", status[:-1]):
                with self.assertRaises(ValueError):
                    dual.generated_state(root,root.name, directories, bad)
            (root / "bazel-bin").unlink()
            (root / "bazel-bin").symlink_to(logs)
            with self.assertRaises(ValueError):
                dual.generated_state(root,root.name, directories, status)
            (root / "bazel-bin").unlink()
            (root / "bazel-bin").symlink_to(bin_dir)
            lock_path = root / "MODULE.bazel.lock"
            lock_status = status + b"?? MODULE.bazel.lock\0"
            lock_path.write_bytes(b'{"lockFileVersion":27}\n')
            with self.assertRaises(ValueError):
                dual.generated_state(root,root.name, directories, lock_status)
            lock_path.unlink()
            lock_path.symlink_to(top / "absent")
            with self.assertRaises(ValueError):
                dual.generated_state(root,root.name, directories, lock_status)
            lock_path.unlink()
            lock_path.write_bytes(b'{"lockFileVersion":28}\n')
            receipt, _, lock = dual.generated_state(root,root.name,directories,lock_status,base)
            self.assertEqual(lock,b'{"lockFileVersion":28}\n')
            self.assertEqual(dual.replay_generated(receipt,root.name),receipt)
            with self.assertRaises((ValueError,FileNotFoundError)):
                dual.generated_state(root,root.name,directories,lock_status,logs)
            with self.assertRaises(ValueError):
                dual.replay_generated({**receipt,"only_exact_generated_paths":False},root.name)
            with self.assertRaises(ValueError):
                dual.replay_generated(receipt,"another-name")
            self.assertTrue(bin_dir.is_dir() and logs.is_dir())

    def test_exact_exchange_log_association(self):
        console=b"==================== Test output for //tests:exchange_loopback_test:\nexited with 0\n"+b"="*80+b"\n"
        marker=b"-----------------------------------------------------------------------------\n"
        test_log=b"Test output header\n"+marker+b"exited with 0\n"
        self.assertTrue(ep.test_log_association(console,test_log)["exact_console_body"])
        for bad in (test_log.replace(b"exited with 0",b"exited with 1"),
                    test_log+marker, test_log[:-1], b"unrelated\nexited with 0\n"):
            with self.assertRaises(ValueError):
                ep.test_log_association(console,bad)


if __name__=="__main__":
    unittest.main()
