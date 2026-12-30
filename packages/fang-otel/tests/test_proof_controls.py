"""Finite controls for the hosted checker, never a substitute for native proof."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest


def module(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    if spec is None or spec.loader is None:
        raise AssertionError("checker unavailable")
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


proof = module("check_proof_actions")
mutants = module("check_cap_proofs")
privacy = module("check_privacy")
BIN = "bazel-out/k8-fastbuild/bin/"
RATTLE = "rattle+"
PROTO = "fang_protobuf+"
EXT = BIN + "external/"
STD = sorted(proof.STD_CONTRACTS)
LIB, TEST = proof.LIB, proof.TEST
FOOTER = "ERROR: Build did NOT complete successfully\n"
DIAG = ("error: " + chr(96) + "cap-add_within" + chr(96)
        + " has goals that its tactic doesn't prove\n  --> src/cap.rt:41:1\n")


class HelperControls(unittest.TestCase):
    # Full graph positive and negative controls now operate on actual
    # hosted aquery copies, not on a synthetic success graph.
    def test_exact_selector_syntax(self):
        self.assertEqual(proof.one(["--output", "a"], "--output"), "a")
        for words in ([], ["--output"], ["--output=a"], ["--output", "--bad"],
                      ["--output", "a", "--output", "a"], ["--output", "a", "--output=b"]):
            with self.subTest(words=words), self.assertRaises(AssertionError):
                proof.one(words, "--output")
        with self.assertRaises(AssertionError):
            proof.index([{"id": 1}, {"id": 1}])

    def test_exact_action_environment(self):
        valid = {"environmentVariables": [{"key": name, "value": val} for name, val in proof.MALLOC_ENV.items()]}
        proof.require_environment(valid, proof.MALLOC_ENV, "exact environment")
        proof.require_environment({}, {}, "exact environment")
        for bad in (
                {}, {"environmentVariables": "bad"},
                {"environmentVariables": [{"key": "TOKEN", "value": "synthetic-marker"}]},
                {"environmentVariables": [{"key": "GLIBC_TUNABLES", "value": "wrong"}]},
                {"environmentVariables": [{"key": "GLIBC_TUNABLES", "value": 2}]},
                {"environmentVariables": [{"key": "GLIBC_TUNABLES", "value": proof.MALLOC_ENV["GLIBC_TUNABLES"], "extra": 1}]},
                {"environmentVariables": valid["environmentVariables"] * 2},
                {"environmentVariables": valid["environmentVariables"] + [{"key": "TOKEN", "value": "synthetic-marker"}]}):
            with self.assertRaisesRegex(AssertionError, "exact environment"):
                proof.require_environment(bad, proof.MALLOC_ENV, "exact environment")
        with self.assertRaisesRegex(AssertionError, "exact environment"):
            proof.require_environment(valid, {}, "exact environment")

    def test_exact_shared_typing_output_and_theorem(self):
        own, theorem = BIN + "fang_otel.typing", BIN + "fang_otel.theorem"
        decoy = BIN + "fang_otel.tests.theorem"
        words = ["rattle", "typing", "--output", own, "--contracts", BIN + "core.contracts", theorem]
        # Pinned _prover_action supplies --output; prove_crate appends
        # only the final untyped theorem after the contract selectors.
        proof.require_shared_typing_words(words, own, theorem)
        for bad in (
                ["rattle", "typing", "--output", decoy, "--contracts", BIN + "core.contracts", theorem],
                words[:-1] + [own, theorem],
                words + [theorem],
                words[:-1] + [decoy, theorem],
                words[:-1] + [decoy],
                words + ["decoy"],
                words[:-1] + ["--decoy", theorem],
                words[:2] + ["--output", own] + words[2:]):
            with self.assertRaises(AssertionError):
                proof.require_shared_typing_words(bad, own, theorem)

    def test_static_graph_failure_forwarder(self):
        marker = "finite-unselected-diagnostic-not-a-secret"
        clean = proof.safe_failure("check", AssertionError(marker))
        self.assertEqual(clean, "TRACE_GRAPH_FAILURE stage=check kind=assertion source_line=0")
        self.assertNotIn(marker, clean)
        self.assertEqual(privacy.safe_graph_diagnostic(clean.encode() + b"\n"), clean)
        unknown = "TRACE_GRAPH_FAILURE stage=unknown kind=unexpected source_line=0"
        for bad in (b"unrelated raw compiler diagnostic " + marker.encode(),
                    clean.encode() + b"\n" + marker.encode(),
                    clean.encode() + b"\n" + clean.encode(),
                    b"TRACE_GRAPH_FAILURE stage=anything kind=assertion source_line=1",
                    b"TRACE_GRAPH_FAILURE stage=check kind=assertion source_line=99999"):
            self.assertEqual(privacy.safe_graph_diagnostic(bad), unknown)
        with self.assertRaises(AssertionError):
            privacy.safe_graph_diagnostic(clean.encode() + b"\n" + privacy.CANARIES[0])
        try:
            proof.require_shared_typing_words([], BIN + "fang_otel.typing", BIN + "fang_otel.theorem")
        except AssertionError as error:
            location = proof.safe_failure("check", error)
            self.assertRegex(location, r"^TRACE_GRAPH_FAILURE stage=check kind=assertion source_line=[1-9][0-9]{0,3}$")
            self.assertNotIn(str(error), location)
        else:
            self.fail("malformed typing selection was accepted")

    def test_exact_parameter_expansion(self):
        good = {"arguments": ["rattle", "@one"], "paramFiles": [
            {"execPath": "one", "arguments": ["theorem", "@two"]},
            {"execPath": "two", "arguments": ["--output", "a"]}]}
        self.assertEqual(proof.expanded_args(good), ["rattle", "theorem", "--output", "a"])
        for bad in ({"arguments": ["@one"]},
                    {"arguments": ["@one"], "paramFiles": [{"execPath": "one", "arguments": ["@one"]}]},
                    {"arguments": ["rattle"], "paramFiles": [{"execPath": "one", "arguments": []}]}):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                proof.expanded_args(bad)

    def test_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "example.verdict.axioms"
            proof.check_ledger(root)
            path.touch()
            proof.check_ledger(root)
            path.write_bytes(b"Unexpected\n")
            with self.assertRaises(AssertionError):
                proof.check_ledger(root)
            path.unlink()
            path.symlink_to(root / "absent")
            with self.assertRaises(AssertionError):
                proof.check_ledger(root)

    def test_configured_native_publication_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            configured = root / "bazel-out/k8-fastbuild/bin"
            configured.mkdir(parents=True)
            alias = root / "bazel-bin"
            alias.symlink_to(configured, target_is_directory=True)
            verdict = configured / "example.verdict"
            binary = configured / "example"
            verdict.write_bytes(b"\x7fELF synthetic executable")
            binary.write_bytes(b"\x7fELF synthetic executable")
            binary.chmod(0o700)
            args = (alias, root, "example", "bazel-out/k8-fastbuild/bin/example.verdict",
                    "bazel-out/k8-fastbuild/bin/example")
            self.assertEqual(len(proof.materialized_digest(*args)), 64)
            binary.write_bytes(b"altered")
            with self.assertRaisesRegex(AssertionError, "differs byte-for-byte"):
                proof.materialized_digest(*args)
            binary.unlink()
            binary.symlink_to(verdict)
            with self.assertRaisesRegex(AssertionError, "missing or detached"):
                proof.materialized_digest(*args)
            binary.unlink()
            binary.write_bytes(b"\x7fELF synthetic executable")
            binary.chmod(0o700)
            alias.unlink()
            wrong = root / "wrong"
            wrong.mkdir()
            alias.symlink_to(wrong, target_is_directory=True)
            with self.assertRaisesRegex(AssertionError, "actual configured artifact directory"):
                proof.materialized_digest(*args)
            with self.assertRaisesRegex(AssertionError, "unexpected configured native artifact path"):
                proof.materialized_digest(alias, root, "example", "bazel-out/k8-fastbuild/bin/decoy.verdict",
                                          "bazel-out/k8-fastbuild/bin/example")

    def test_plain_only_io_publication_exact_empty_and_wrong_role_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            configured = root / "bazel-out/k8-fastbuild/bin"
            configured.mkdir(parents=True)
            alias = root / "bazel-bin"
            alias.symlink_to(configured, target_is_directory=True)
            io = proof.IO_HARNESS
            verdict, binary = configured / (io + ".verdict"), configured / io
            args = (alias, root, io, BIN + io + ".verdict", BIN + io)
            verdict.touch()
            binary.touch()
            self.assertEqual(proof.materialized_digest(*args, plain_only=True),
                             hashlib.sha256(b"").hexdigest())
            verdict.unlink()
            with self.assertRaisesRegex(AssertionError, "missing or detached"):
                proof.materialized_digest(*args, plain_only=True)
            verdict.symlink_to(binary)
            with self.assertRaisesRegex(AssertionError, "linked"):
                proof.materialized_digest(*args, plain_only=True)
            verdict.unlink()
            verdict.touch()
            with self.assertRaisesRegex(AssertionError, "missing nonempty"):
                proof.materialized_digest(*args)
            for program in (proof.PLAIN_HARNESS, "example"):
                (configured / (program + ".verdict")).touch()
                (configured / program).touch()
                wrong = (alias, root, program, BIN + program + ".verdict", BIN + program)
                with self.assertRaisesRegex(AssertionError, "unexpected empty native role"):
                    proof.materialized_digest(*wrong, plain_only=True)
                with self.assertRaisesRegex(AssertionError, "missing nonempty"):
                    proof.materialized_digest(*wrong)
            binary.unlink()
            with self.assertRaisesRegex(AssertionError, "missing or detached"):
                proof.materialized_digest(*args, plain_only=True)
            binary.symlink_to(verdict)
            with self.assertRaisesRegex(AssertionError, "linked"):
                proof.materialized_digest(*args, plain_only=True)
            binary.unlink()
            binary.mkdir()
            with self.assertRaisesRegex(AssertionError, "missing or detached"):
                proof.materialized_digest(*args, plain_only=True)
            binary.rmdir()
            binary.write_bytes(b"\x7fELF decoy")
            with self.assertRaisesRegex(AssertionError, "plain-only IO harness"):
                proof.materialized_digest(*args, plain_only=True)
            verdict.write_bytes(binary.read_bytes())
            with self.assertRaisesRegex(AssertionError, "plain-only IO harness"):
                proof.materialized_digest(*args, plain_only=True)
            # Restore the legitimate exact empty pair independently.
            verdict.write_bytes(b"")
            binary.write_bytes(b"")
            self.assertEqual(proof.materialized_digest(*args, plain_only=True),
                             hashlib.sha256(b"").hexdigest())

    def test_native_publication_rejects_nonelf_or_nonexecutable_equal_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            configured = root / "bazel-out/k8-fastbuild/bin"
            configured.mkdir(parents=True)
            alias = root / "bazel-bin"
            alias.symlink_to(configured, target_is_directory=True)
            verdict, binary = configured / "example.verdict", configured / "example"
            args = (alias, root, "example", BIN + "example.verdict", BIN + "example")
            for path in (verdict, binary):
                path.write_bytes(b"nonelf synthetic")
            binary.chmod(0o700)
            with self.assertRaisesRegex(AssertionError, "not ELF"):
                proof.materialized_digest(*args)
            for path in (verdict, binary):
                path.write_bytes(b"\x7fELF synthetic")
            binary.chmod(0o600)
            with self.assertRaisesRegex(AssertionError, "not executable"):
                proof.materialized_digest(*args)
            binary.chmod(0o700)
            self.assertEqual(proof.materialized_digest(*args),
                             hashlib.sha256(b"\x7fELF synthetic").hexdigest())

    def test_exact_generated_plain_inventory(self):
        self.assertEqual(proof.PLAIN_TEST_GROUPS, mutants.NATIVE_GROUPS)
        names = sorted(proof.PLAIN_TEST_GROUPS)
        rows = [f"{i:016x} {name}" for i, name in enumerate(names, 1)]
        raw = ("\n".join(rows) + "\n").encode("ascii")
        entries = proof.exact_test_list(raw)
        self.assertEqual({name for _, name in entries}, proof.PLAIN_TEST_GROUPS)
        self.assertEqual(set(proof.exact_test_list(("\n".join(reversed(rows)) + "\n").encode("ascii"))),
                         set(entries))
        variants = (raw[:-1], raw.replace(b"\n", b"\r\n"), raw.replace(b"\n", b"\v", 1),
                    raw.replace(b"0000000000000001", b"0000000000000002", 1),
                    raw.replace(names[0].encode(), names[1].encode(), 1),
                    raw.replace(names[0].encode(), b"fang_otel::tests::other", 1),
                    raw.replace(b"0000000000000001", b"g000000000000001", 1),
                    raw.replace(b"\n", b" ignored\n", 1),
                    raw.replace(b"\n", b" panics 41\n", 1),
                    raw + b"0000000000000005 fang_otel::tests::extra\n",
                    ("\n".join(rows[1:]) + "\n").encode("ascii"),
                    raw.replace(b"0", b"\xff", 1))
        for bad in variants:
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                proof.exact_test_list(bad)

    def test_plain_replay_status_and_privacy_controls(self):
        proof.require_plain_outcome(50, b"", b"", privacy.scan)
        for status, stdout, stderr in ((52, b"", b""), (0, b"", b""), (51, b"", b""),
                                       (132, b"", b""), (50, b"unexpected", b""),
                                       (50, b"", b"unexpected"), (50, privacy.CANARIES[0], b"")):
            with self.subTest(status=status), self.assertRaises(AssertionError):
                proof.require_plain_outcome(status, stdout, stderr, privacy.scan)

    def test_exact_native_count(self):
        logs = ["ok " + name for name in sorted(mutants.NATIVE_GROUPS)]
        valid = "\n".join(["===== Test output for //:codec_test:", *logs, "4 passed, 0 failed", "======",
                           "INFO: Build completed successfully, 1 total action",
                           "//:codec_test PASSED in 0.1s", "Executed 1 out of 1 test: 1 test passes."]) + "\n"
        self.assertEqual(mutants.require_native_success(CompletedProcess([], 0, valid), "finite"), sorted(mutants.NATIVE_GROUPS))
        for status, output in ((1, valid), (0, valid.replace(logs[-1] + "\n", "").replace("4 passed", "3 passed")),
                (0, valid + logs[0] + "\n"), (0, valid.replace("4 passed", "3 passed")),
                (0, valid.replace(logs[0], "ok fang_otel::tests::decoy")),
                (0, valid.replace("0 failed", "1 failed")), (0, valid + "FAILED decoy\n")):
            with self.subTest(status=status, output=output), self.assertRaises(AssertionError):
                mutants.require_native_success(CompletedProcess([], status, output), "finite")
        alternate = valid.replace("INFO: Build completed successfully, 1 total action\n", "") + "INFO: Build completed successfully, 1 total action\n"
        self.assertEqual(mutants.require_native_success(CompletedProcess([], 0, alternate), "finite"), sorted(mutants.NATIVE_GROUPS))
        for line in ("[8 / 9] error: stray", "[8 / 9] FATAL: unrelated", "[8 / 9] found 2 errors",
                     "[8 / 9] ignored unrelated::test", "INFO: fatal: parser escape"):
            with self.subTest(line=line), self.assertRaises(AssertionError):
                mutants.require_native_success(CompletedProcess([], 0, valid.replace("===== Test output", line + "\n===== Test output")), "finite")


def failed_action(owner, diagnostic=DIAG, footer="found 1 error\n"):
    return (f"ERROR: /tmp/BUILD.bazel:8:1: Checking the theorem of {owner} failed: "
            f"(Exit 1): rattle failed: error executing RattleTheorem command "
            f"(from _library rule target {owner})\n" + diagnostic + footer)


class LogControls(unittest.TestCase):
    def test_per_owner_sums_and_terminal_footer(self):
        p = failed_action("//:fang_otel")
        t = failed_action("//:fang_otel.tests")
        valid = p + t + FOOTER
        for log in (valid, t + p + FOOTER):
            self.assertEqual(mutants.check_named_failure(CompletedProcess([], 1, log),
                             "finite_control"), {"//:fang_otel": 1, "//:fang_otel.tests": 1})
        invalid = (
            (valid, 0), (valid, 2), (valid, 137),
            (p + FOOTER, 1), (t + FOOTER, 1),
            (p + p + t + FOOTER, 1),
            (DIAG + p + t + FOOTER, 1),
            ("found 1 error\n" + valid, 1),
            (valid.replace(FOOTER, "[8 / 9] error: stray\n" + FOOTER), 1),
            (valid.replace(FOOTER, "[8 / 9] found 1 error\n" + FOOTER), 1),
            (valid.replace(FOOTER, "[8 / 9] FATAL: unrelated\n" + FOOTER), 1),
            (p + t + FOOTER + "error: unexpected\n", 1),
            (p + t + FOOTER + "INFO: trailing output\n", 1),
            (p + t + FOOTER + DIAG, 1),
            (p + t + FOOTER + "ERROR: unexpected\n", 1),
            (p + t + FOOTER + FOOTER, 1), (p + t, 1),
            (p + t.replace("RattleTheorem", "RattleBodies") + FOOTER, 1),
            (p + t.replace("(Exit 1)", "(Exit 2)") + FOOTER, 1),
            (p + t.replace(DIAG, "error: syntax failure\n") + FOOTER, 1),
            (p + t.replace("src/cap.rt", "src/wrong.rt") + FOOTER, 1),
            (p + t.replace("found 1 error\n", "found 2 errors\n") + FOOTER, 1),
            (p + failed_action("//:fang_otel.tests", DIAG * 2, "found 2 errors\n") + FOOTER, 1),
            (p + failed_action("//:fang_otel.tests", "found 1 error\n" + DIAG, "") + FOOTER, 1),
            (p + t + "FATAL: unexpected\n" + FOOTER, 1),
            (p + t + "thread compiler panicked at fixture\n" + FOOTER, 1),
            (p + t + "  error: unexpected\n" + FOOTER, 1),
            (p + t + "Error: unexpected\n" + FOOTER, 1),
            (p + t + "Found 1 error\n" + FOOTER, 1),
            (p + t + "  found 1 error\n" + FOOTER, 1),
            (p + t + "found 1 error EXTRA\n" + FOOTER, 1),
            (p + t.replace("found 1 error\n", "") + FOOTER, 1),
            (p + t + "thread compiler panicked during compilation\n" + FOOTER, 1),
            (p + t + "INFO: compiler panicked unexpectedly\n" + FOOTER, 1),
            (p + t + "ERROR unrelated action\n" + FOOTER, 1),
        )
        for log, code in invalid:
            with self.subTest(log=log, code=code), self.assertRaises(AssertionError):
                mutants.check_named_failure(CompletedProcess([], code, log), "finite_control")


if __name__ == "__main__":
    unittest.main()
