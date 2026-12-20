"""Exercise CI path classification against exact commits in a Git fixture."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CLASSIFIER = Path(__file__).with_name("classify-ci-changes.py").resolve()
LOADER = CLASSIFIER.with_name("run-ci-classifier.sh")
CHECKS = ("exchange", "consumer", "baseline", "release")


class ClassifierTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "job-output"
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.write("src/old.rt")
        self.common = self.commit()

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args],
            cwd=self.repo,
            text=True,
        ).strip()

    def write(self, path, text="fixture\n"):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "Fixture")
        return self.git("rev-parse", "HEAD")

    def run_classifier(self, base, head, *, use_base=False):
        self.output.unlink(missing_ok=True)
        command = ["bash", LOADER] if use_base else [sys.executable, "-I", CLASSIFIER]
        return subprocess.run(
            [*command, base, head],
            cwd=self.repo,
            env={**os.environ, "GITHUB_OUTPUT": str(self.output), "RUNNER_TEMP": str(self.root)},
            capture_output=True,
            text=True,
        )

    def assert_outputs(self, base, head, *enabled, use_base=False):
        result = self.run_classifier(base, head, use_base=use_base)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = "".join(f"{name}={'true' if name in enabled else 'false'}\n" for name in CHECKS)
        self.assertEqual(self.output.read_text(encoding="utf-8"), expected)

    def test_path_policy(self):
        for paths, enabled in [
            (("PLAN.md", "notes.MDX", "docs/guide.md", ".github/workflows/docs.yml",
              "docs/notes\nexample.md",
              "scripts/check-docs.py", "scripts/test-check-docs.py"), ()),
            (("README.md",), ("exchange", "consumer", "release")),
            (("src/new.rt", "README.md"), ("exchange", "consumer", "release")),
            (("BUILD.bazel", "MODULE.bazel", ".bazelversion"), ("exchange", "consumer", "release")),
            (("tests/consumer/BUILD.bazel",), ("consumer", "release")),
            (("tests/consumer/new.rt",), ("consumer", "release")),
            (("tests/BUILD.bazel", "tests/exchange.rt"), ("exchange", "release")),
            (("build/new rule\nname.bzl",), ("exchange", "consumer", "release")),
            (("docs/build.bzl",), ("exchange", "consumer", "release")),
            ((".github/workflows/rattle-baseline.yml",), ("baseline",)),
            ((".github/workflows/release.yml",), ("release",)),
            (("scripts/package-source.sh",), ("release",)),
            (("LICENSE",), ("release",)),
            ((".gitattributes",), ("exchange", "consumer", "release")),
            (("docs/.gitattributes",), ("exchange", "consumer", "release")),
            ((".github/workflows/rattle-baseline.yml", "tests/consumer/new.rt", "docs/guide.md"),
             ("consumer", "baseline", "release")),
        ]:
            with self.subTest(paths=paths):
                self.git("checkout", "-q", "--detach", self.common)
                for path in paths:
                    self.write(path)
                self.assert_outputs(self.common, self.commit(), *enabled)

    def test_uses_merge_base_and_exact_head(self):
        self.write("src/base-only.rt")
        base = self.commit()
        self.git("checkout", "-q", "--detach", self.common)
        self.write("docs/only.md")
        head = self.commit()
        self.write("src/later.rt")
        self.commit()
        self.assert_outputs(base, head)

    def test_cross_category_rename(self):
        (self.repo / "docs").mkdir()
        self.git("mv", "src/old.rt", "docs/old.md")
        self.assert_outputs(self.common, self.commit(), "exchange", "consumer", "release")

    def test_no_changes(self):
        self.assert_outputs(self.common, self.common)

    def test_invalid_or_unavailable_commit_writes_no_outputs(self):
        for sha in ("HEAD", "0" * 40):
            with self.subTest(sha=sha):
                result = self.run_classifier(self.common, sha)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.output.exists())

    def test_base_policy_ignores_classifier_replacement_on_head(self):
        path = "scripts/classify-ci-changes.py"
        self.write(path, CLASSIFIER.read_text(encoding="utf-8"))
        base = self.commit()
        forged = "".join(f"{name}=false\n" for name in CHECKS)
        self.write(
            path,
            "import os\nfrom pathlib import Path\n"
            f"Path(os.environ['GITHUB_OUTPUT']).write_text({forged!r})\n",
        )
        self.assert_outputs(base, self.commit(), "exchange", "consumer", "release", use_base=True)

    def test_unavailable_or_invalid_base_policy_emits_no_decisions(self):
        partial = "exchange=false\n"
        duplicate = "exchange=false\nconsumer=false\nbaseline=false\nexchange=false\n"
        for decisions, status in [(None, 0), (partial, 0), (duplicate, 0), (partial, 1)]:
            with self.subTest(decisions=decisions, status=status):
                self.git("checkout", "-q", "--detach", self.common)
                base = self.common
                if decisions is not None:
                    self.write(
                        "scripts/classify-ci-changes.py",
                        "import os\nfrom pathlib import Path\n"
                        f"Path(os.environ['GITHUB_OUTPUT']).write_text({decisions!r})\n"
                        f"raise SystemExit({status})\n",
                    )
                    base = self.commit()
                result = self.run_classifier(base, base, use_base=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
