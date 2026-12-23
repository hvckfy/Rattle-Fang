#!/usr/bin/env python3
"""Read-only orchestration/flag fixtures; no GitHub credentials or candidate execution."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("lint_review", Path(__file__).with_name("trusted_lint.py"))
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()


class ScopeTests(unittest.TestCase):
    def test_workflow_identity_matched_before_network_or_git(self):
        env = {"GITHUB_REPOSITORY": "hvckfy/Rattle-Fang", "GITHUB_REF": "refs/heads/master",
               "GITHUB_SHA": "a" * 40, "GITHUB_WORKFLOW_SHA": "b" * 40,
               "GITHUB_WORKFLOW_REF": "hvckfy/Rattle-Fang/" + review.WORKFLOW + "@refs/heads/master"}
        with self.assertRaisesRegex(ValueError, "workflow identity"):
            review.verified_review(None, env, fetch=False)
        env["GITHUB_WORKFLOW_SHA"] = env["GITHUB_SHA"]
        env["GITHUB_WORKFLOW_REF"] = "hvckfy/Rattle-Fang/" + review.WORKFLOW + "@refs/heads/other"
        with self.assertRaisesRegex(ValueError, "workflow identity"):
            review.verified_review(None, env, fetch=False)

    def test_docs_only_skips_native_but_workflow_or_config_is_full(self):
        self.assertFalse(review.scope(["README.md"])["needs_native"])
        for path in (review.CONFIG, review.WORKFLOW, "tools/rattle-lint/src/lib.rt"):
            data = review.scope([path])
            self.assertTrue(data["needs_native"])
            self.assertEqual(data["full_review_inputs"], [path])
        data = review.scope(["packages/a/main.rt", ".github/workflows/test.yml", "a.c", "BUILD.bazel"])
        self.assertTrue(data["needs_native"])
        self.assertFalse(data["full_review_inputs"])
        self.assertEqual(data["starlark"], ["BUILD.bazel"])
        self.assertEqual(data["native_boundary_files"], ["a.c"])
        self.assertEqual(data["ci_or_review_policy"], [".github/workflows/test.yml"])

    def test_actual_git_objects_not_worktree(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            git(repo, "init", "-q")
            git(repo, "config", "user.name", "Fixture")
            git(repo, "config", "user.email", "fixture@localhost.invalid")
            (repo / "a.rt").write_text("fn good() {}\n")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "base")
            base = git(repo, "rev-parse", "HEAD")
            (repo / "a.rt").rename(repo / "b.rt")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "move")
            head = git(repo, "rev-parse", "HEAD")
            (repo / "b.rt").write_text("not tracked")
            self.assertEqual(review.changed_paths(repo, base, head), ["a.rt", "b.rt"])
            self.assertIsNone(review.regular_blob(repo, head, "a.rt", 100))
            self.assertEqual(review.regular_blob(repo, head, "b.rt", 100), b"fn good() {}\n")
            with self.assertRaisesRegex(ValueError, "size bound"):
                review.regular_blob(repo, head, "b.rt", 4)
            os.symlink("b.rt", repo / "unsafe.rt")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "symlink")
            with self.assertRaisesRegex(ValueError, "nonregular"):
                review.regular_blob(repo, git(repo, "rev-parse", "HEAD"), "unsafe.rt", 100)


class ProofPolicyTests(unittest.TestCase):
    def test_literal_broadening_and_disabled_proof(self):
        base = b'rattle_binary(name="a", axioms=["old"], unproved=[], fallback=False, proves_on_build=True)'
        head = b'rattle_binary(name="a", axioms=["old","new"], unproved=["work"], fallback=True, proves_on_build=False)'
        notes = review.policy.compare_literals("BUILD", base, head)
        self.assertFalse(notes["outside_literal_subset"])
        fields = {e["field"]: e["classification"] for e in notes["changes"]}
        self.assertEqual(fields, {"axioms": "new-literal-trust-entries", "unproved": "new-literal-trust-entries",
                                  "fallback": "literal-fallback-enabled", "proves_on_build": "literal-proof-check-disabled"})

    def test_dynamic_macro_and_removed_settings_never_inferred(self):
        base = b'rattle_library(name="a", proved=True)'
        head = b'rattle_library(name="a", proved=policy())\nif condition:\n    macro()'
        notes = review.policy.compare_literals("defs.bzl", base, head)
        self.assertTrue(notes["outside_literal_subset"])
        self.assertEqual(notes["changes"][0]["classification"], "dynamic-expression-review")
        removed = review.policy.compare_literals("BUILD", base, b"")
        self.assertEqual(removed["changes"][0]["classification"], "literal-policy-change")
        self.assertTrue(review.policy.literal_rules(b"not valid )")[1])
        self.assertEqual(review.policy.literal_rules(b'x="' + b'a'*131072 + b'"'), ({}, True))


if __name__ == "__main__":
    unittest.main()
