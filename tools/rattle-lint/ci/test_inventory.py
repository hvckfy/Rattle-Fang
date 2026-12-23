#!/usr/bin/env python3
"""CI fixtures for the object-snapshot inventory, not semantic lint tests."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("rattle_inventory", Path(__file__).with_name("inventory.py"))
inventory_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory_module)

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
