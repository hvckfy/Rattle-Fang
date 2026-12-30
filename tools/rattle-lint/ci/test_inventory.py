#!/usr/bin/env python3
"""CI fixtures for the object-snapshot inventory, not semantic lint tests."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("rattle_inventory", Path(__file__).with_name("inventory.py"))
inventory_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory_module)
OID = b"0123456789" * 4

def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()

class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Fixture")
        git(self.repo, "config", "user.email", "fixture@localhost.invalid")

    def commit(self):
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        return git(self.repo, "rev-parse", "HEAD")

    def test_selected_paths_use_only_supplied_reviewed_exemptions(self):
        (self.repo / "generated.rt").write_text("fn not_supported_here() {}\n")
        (self.repo / "bad.rs").write_text("fn BadName() {}\n")
        (self.repo / "other.rs").write_text("fn OtherBad() {}\n")
        sha = self.commit()
        selected = {"generated.rt", "bad.rs", "deleted.rs"}
        approved = b"generated.rt\tRL000\t-\ttracked generated fixture\n"
        report = inventory_module.inventory(self.repo, sha, TOOL, TOOL_SHA,
                                            selected_paths=selected, reviewed_config=approved)
        self.assertEqual(set(report["files"]), {"generated.rt", "bad.rs"})
        self.assertEqual(report["files"]["generated.rt"]["coverage"], "excluded")
        self.assertEqual(report["files"]["bad.rs"]["findings"][0]["symbol"], "BadName")
        self.assertEqual(report["finding_counts"], {"RL001": 1})
        empty = inventory_module.inventory(self.repo, sha, TOOL, TOOL_SHA,
                                           selected_paths={"deleted.rs"}, reviewed_config=b"")
        self.assertEqual(empty["tracked_files"], 0)

    def test_command_output_bound(self):
        code, data = inventory_module.bounded_command([sys.executable, "-c", "print(123)"], None, 4, 5)
        self.assertEqual((code, data), (0, b"123\n"))
        with self.assertRaisesRegex(ValueError, "bound"):
            inventory_module.bounded_command([sys.executable, "-c", "print(123)"], None, 3, 5)

    def write_fixture(self, contents):
        for path, data in contents.items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return inventory_module.tracked_sources(self.repo, self.commit())

    def read_git(self, files):
        argv = ["git", "-C", str(self.repo), "cat-file", "--batch"]
        return dict(inventory_module.read_blobs(argv, files, 30))

    def read_fake(self, reply, *, tail="", seconds=30):
        code = f"import sys, time; sys.stdin.buffer.readline(); sys.stdout.buffer.write({reply!r}); sys.stdout.flush(); {tail}"
        return dict(inventory_module.read_blobs([sys.executable, "-I", "-c", code],
                                                {"a.rs": OID.decode()}, seconds))

    def test_snapshot_is_exact_with_one_process(self):
        contents = {"empty.rs": b"", "sub/deep/a.rt": b"same\n", "sub/b.rt": b"same\n",
                    "bytes.rs": bytes(range(256)) + b"\r\n\n", "open.rs": b"no final newline",
                    "header.rs": OID + b" blob 4\nabc\n", "large.rs": b"0123456789abcde\n" * 20000}
        files = self.write_fixture(contents)
        self.assertEqual(files["sub/deep/a.rt"], files["sub/b.rt"])
        subset = {p: files[p] for p in ("open.rs", "sub/b.rt")}
        for selected in (files, subset, {}):
            with tempfile.TemporaryDirectory() as work:
                dest = Path(work)
                with mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as launch:
                    total = inventory_module.write_snapshot(self.repo, selected, dest)
                self.assertEqual(launch.call_count, 1)
                written = {p.relative_to(dest).as_posix(): p.read_bytes()
                           for p in dest.rglob("*") if p.is_file()}
                self.assertEqual(written, {p: contents[p] for p in selected})
                self.assertEqual(total, sum(map(len, written.values())))

    def test_requests_and_replies_larger_than_a_pipe(self):
        oid = self.write_fixture({"a.rs": b"x" * 1024})["a.rs"]
        blobs = self.read_git({f"{n}.rs": oid for n in range(4000)})
        self.assertEqual(list(blobs), [f"{n}.rs" for n in range(4000)])
        self.assertEqual(set(map(bytes, blobs.values())), {b"x" * 1024})

    def test_blob_size_limits_are_inclusive(self):
        files = self.write_fixture({"a.rs": b"1234", "b.rs": b"5678"})
        for name, limit, accepted in [("MAX_FILE", 4, True), ("MAX_FILE", 3, False),
                                      ("MAX_TOTAL", 8, True), ("MAX_TOTAL", 7, False)]:
            with self.subTest(name=name, limit=limit), mock.patch.object(inventory_module, name, limit):
                if accepted:
                    self.assertEqual(self.read_git(files), {"a.rs": b"1234", "b.rs": b"5678"})
                else:
                    with self.assertRaisesRegex(ValueError, "size limit"):
                        self.read_git(files)
        # The header alone is enough to refuse: this process never sends a body.
        with self.assertRaisesRegex(ValueError, "size limit"):
            self.read_fake(OID + b" blob 1048577\n", tail="time.sleep(60)")

    def test_missing_and_nonblob_objects(self):
        self.write_fixture({"a.rs": b"fn fine() {}\n"})
        for oid in ("0" * 40, git(self.repo, "rev-parse", "HEAD^{tree}")):
            with self.assertRaisesRegex(ValueError, "missing or malformed"):
                self.read_git({"a.rs": oid})

    def test_malformed_and_truncated_replies(self):
        good = OID + b" blob 4\nabcd\n"
        self.assertEqual(self.read_fake(good), {"a.rs": b"abcd"})
        for reply, message in [
            (b"", "truncated"), (OID + b" blob 4", "truncated"), (good[:-1], "truncated"),
            (OID + b" blob 4\nab", "truncated"),
            (OID + b" missing\n", "malformed"), (OID + b" tree 4\nabcd\n", "malformed"),
            (b"f" * 40 + b" blob 4\nabcd\n", "malformed"), (OID + b" blob 04\nabcd\n", "malformed"),
            (OID + b" blob -4\nabcd\n", "malformed"), (OID + b" blob 4 \nabcd\n", "malformed"),
            (b"x" * 4096, "malformed"),
            (OID + b" blob 3\nabcd\n", "size changed"), (good[:-1] + b"e", "size changed"),
            # The extra byte arrives with this reply or after it.
            (good + b"x", "size changed|unexpected data"),
        ]:
            with self.subTest(reply=reply[:64]), self.assertRaisesRegex(ValueError, message):
                self.read_fake(reply)
        with self.assertRaisesRegex(ValueError, "did not complete"):
            self.read_fake(good, tail="sys.exit(1)")
        with self.assertRaisesRegex(ValueError, "deadline"):
            self.read_fake(OID, tail="time.sleep(60)", seconds=0.5)

    def test_exact_native_source(self):
        (self.repo / "good.rs").write_text("fn good_name() {}\n")
        (self.repo / "bad.rt").write_text("#![dialect(Rust)]\nfn BadName() {}\n")
        (self.repo / "plain.rt").write_text("trait Unhandled {}\n")
        (self.repo / "headers.rt").write_text("fn good() {}\n")
        (self.repo / "note.md").write_text("not source\n")
        sha = self.commit()
        (self.repo / "bad.rt").write_text("fn not_the_blob() {}\n")
        report = inventory_module.inventory(self.repo, sha, TOOL, TOOL_SHA)
        self.assertEqual(report["source_sha"], sha)
        self.assertEqual(report["tool_sha"], TOOL_SHA)
        self.assertEqual(report["tracked_files"], 4)
        self.assertEqual(report["coverage"], {"supported-subset": 2, "declaration-headers-only": 1, "unsupported": 1})
        self.assertEqual(report["finding_counts"], {"RL001": 1})
        group = report["subsystems"]["(root)"]
        self.assertEqual(group["definite_findings"], {"RL001": {"error": 1}})
        self.assertEqual(group["coverage_diagnostics"], {"RL090": {"warning": 1}})
        self.assertEqual(group["suppressions"], {})
        self.assertEqual(group["files"], 4)
        self.assertEqual(inventory_module.subsystem("packages/demo/src/a.rt"), "packages/demo")
        self.assertEqual(inventory_module.subsystem("tools/lint/cli/a.rt"), "tools/lint")
        self.assertEqual(inventory_module.subsystem("src/protocol/a.rt"), "src")
        rec = report["files"]["bad.rt"]
        self.assertEqual((rec["findings"][0]["symbol"], rec["findings"][0]["line"]), ("BadName", 2))
        self.assertEqual(rec["blob"], git(self.repo, "rev-parse", sha + ":bad.rt"))
        self.assertEqual(report["files"]["plain.rt"]["findings"][0]["rule"], "RL090")

    def test_nonregular_source_rejected_without_following(self):
        os.symlink("/dev/null", self.repo / "not-source.rs")
        with self.assertRaisesRegex(ValueError, "nonregular"):
            inventory_module.tracked_sources(self.repo, self.commit())

    def test_unrepresentable_file_name_is_not_silently_ignored(self):
        (self.repo / "has space.rs").write_text("fn fine() {}\n")
        with self.assertRaisesRegex(ValueError, "unrepresentable"):
            inventory_module.tracked_sources(self.repo, self.commit())

    def test_option_like_file_name_is_not_a_cli_argument(self):
        (self.repo / "--config.rs").write_text("fn fine() {}\n")
        with self.assertRaisesRegex(ValueError, "unrepresentable"):
            inventory_module.tracked_sources(self.repo, self.commit())

    def test_revision_and_incomplete_output(self):
        (self.repo / "a.rs").write_text("fn fine() {}\n")
        sha = self.commit()
        for revision in ["HEAD", sha[:7], sha.upper()]:
            with self.assertRaises(ValueError):
                inventory_module.tracked_sources(self.repo, revision)
        for out in ["", "a.rs: coverage=invalid", "unexpected"]:
            with self.assertRaises(ValueError):
                inventory_module.parse_output(out, {"a.rs": sha}, 0)

if __name__ == "__main__":
    TOOL = Path(sys.argv.pop(1)).resolve(strict=True)
    TOOL_SHA = sys.argv.pop(1)
    unittest.main()
