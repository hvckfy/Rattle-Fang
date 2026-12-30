"""Finite controls for `check_stream_graph.py` and for how `check_stream_frame_proofs.py` reads a run.

Without arguments: what a refused build and a test run print, each accepted as
it is and refused with one thing altered. With an action graph: the same for
the graph, which hosted CI makes. Every refusal must have its own reason.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import lzma
import multiprocessing
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import types
import unittest
import unittest.mock


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate, guard, graphs = load("check_stream_frame_proofs"), load("check_stream_graph"), load("test_proof_graph")

LINE = 71
CONTRACT = "`stream-frame-plain` has goals that its tactic doesn't prove"
FAILED = ("ERROR: /tmp/work/BUILD.bazel:3:15: Checking the theorem of {0} failed: (Exit 1): rattle failed: error executing "
          "RattleTheorem command (from _library rule target {0}) bazel-out/bin/rattle theorem ... (remaining 9 arguments "
          "skipped)\n\n" + gate.HINT + "\n")
# An unrelated failure in the clothes of a line that belongs there.
FATAL = ("[8 / 9] fatal: unexpected failure", "  INFO: fatal: unexpected failure", "INFO: 2 processes: fatal", "INFO: 2 processes: 2 fatal: unexpected.",
         "INFO: From fatal: x:", "[8 / 9] Checking fatal: unexpected failure", "Loading: fatal", "Analyzing: fatal",
         "antt: memory is short, so some of the 12 jobs wait at times: fatal")
# What Bazel does print there, of which saved runs show only some.
HARMLESS = ("[0 / 4] [Prepa] BazelWorkspaceStatusAction stable-status.txt", "[1,234 / 1,300] checking cached actions", "[2 / 5] 2 actions, 1 running",
            "[5 / 6] 0 / 1 tests; Testing //:protocol_test; 30s processwrapper-sandbox", "[8 / 9] 0 / 1 tests; [Prepa] RattlePublish protocol_test_harness",
            "[2 / 5] Checking the theorem of //:fang; 12s disk-cache, processwrapper-sandbox ... (2 actions, 1 running)",
            "INFO: Analyzed 2 targets (3 packages loaded, 1 target and 2 aspects configured).", "INFO: Invocation ID: " + "0" * 36)
# The same as a note of a diagnostic.
TROUBLE = ("fatal: unexpected failure", "ERROR: x", "error: x", "error x", "ERROR x", "error[E0001]: unexpected failure", "internal compiler error", "compiler error: x",
           "java.lang.OutOfMemoryError: Java heap space", "Aborting.", "Aborted", "TIMEOUT", "Killed", "SEGFAULT", "FAILED: build did not complete", "rattle: x",
           "The hypotheses hold, and the goal fails, where it asks for an error", "the goal fails", "It did not look into `x`, and then aborted")
# Lines that no run without trouble prints, wherever Bazel's own lines stand.
STRANGE = ("java.lang.OutOfMemoryError: Java heap space", "rattle: cannot read src/lib.rt", "Aborting.", "TIMEOUT", "WARNING: build timed out",
           "rattle: assertion violated", "[1 / 2] SIGSEGV", "[1 / 2] fatal: unexpected failure", "INFO: something else", "WARNING: x")
PROGRESS = "[8 / 9] Checking the theorem of //:fang.tests; 53s disk-cache, processwrapper-sandbox\n"


# Places that no compiler prints: lines and columns count from one, in plain digits.
NOWHERE = (f":{LINE}:0", f":{LINE}:-1", f":{LINE}:01", f":0{LINE}:1", f":-{LINE}:1", f":{LINE}:", f":{LINE}:\u0661", ":\u0667\u0661:1")

# The sources that the diagnostics below quote.
UNPROVED = "list a lemma about the terms that it did not look into — `grind` found no proof."
SOURCES = {
    gate.FRAME: "\n" * (LINE - 1) + "fn plain(text: &[u8]) -> usize\nlet a = 1;\nfn piece()\n",
    gate.WRITER: "\n" * (LINE - 1) + "fn bytes()\n",
    gate.THEOREMS[0]: "pub first : Set\nfirst = refl\n\npub second : Set\nsecond = refl\n",
    gate.ANSWERS: "pub stream-frame-plain-answer : Set\nstream-frame-plain-answer = refl\n\npub other-answer : Set\nother-answer = refl\n",
}
read = SOURCES.__getitem__


def diagnostic(message=CONTRACT, path=gate.FRAME, line=LINE, shown=None, note="     goal returns\n"):
    shown = SOURCES[path].splitlines()[line - 1] if shown is None else shown
    return f"error: {message}\n  --> {path}:{line}:1\n   |\n{line} | {shown}\n   | ^\n{note}\n"


def refused(production=None, tests=None, end=gate.END + "\n", footers=("found 1 error\n",) * 2):
    """What a refused build prints, with the output of either action replaced."""
    return ("INFO: Analyzed target //:fang (0 packages loaded, 0 targets configured).\n" + PROGRESS
            + FAILED.format("//:fang") + (diagnostic() if production is None else production) + footers[0] + PROGRESS
            + FAILED.format("//:fang.tests") + (diagnostic() if tests is None else tests) + footers[1]
            + "INFO: Found 1 target...\nTarget //:fang failed to build\nINFO: Elapsed time: 161.794s, Critical Path: 160.10s\n" + end)


def run(text, code=1):
    return types.SimpleNamespace(stdout=text, returncode=code)


class Lines(unittest.TestCase):
    def test_which_lines_are_ordinary(self):
        for line in HARMLESS:
            with self.subTest(line=line):
                self.assertEqual(gate.unusual([line]), [])
        for line in (*FATAL, *STRANGE):
            with self.subTest(line=line):
                self.assertEqual(gate.unusual([line]), [line])


class Refusals(unittest.TestCase):
    TEXT, LEMMA = SOURCES[gate.FRAME], UNPROVED

    def contract(self, text, code=1):
        gate.require_contract(run(text, code), "control", "plain", read)

    def lemmas(self, output, names=("first",), footer="found 1 error\n"):
        gate.require_lemmas(run(refused(output, output, footers=(footer, footer))), names, read)

    def test_the_contract_of_the_changed_function_in_both_actions(self):
        self.contract(refused())
        self.contract(refused(end=gate.END))

    def test_a_declaration_is_shown_at_its_first_character_with_one_mark(self):
        """The compiler shows the function whose contract it refuses. A step of a lemma has its own place and as many marks as it is long."""
        def shown(column, mark, text="fn plain(text: &[u8]) -> usize", path=gate.FRAME, message=CONTRACT):
            return f"error: {message}\n  --> {path}:{LINE if path == gate.FRAME else 2}:{column}\n   |\n{LINE if path == gate.FRAME else 2} | {text}\n   |{mark}\n     goal returns\n\n"

        for indent, declared in (("", "fn plain(text: &[u8]) -> usize"), ("    ", "pub(super) fn plain(self) -> bool")):
            line, first = indent + declared, len(indent) + 1
            source = {gate.FRAME: "\n" * (LINE - 1) + line + "\n"}.__getitem__

            def judge(column, mark):
                one = shown(column, mark, line)
                gate.require_contract(run(refused(one, one)), "control", "plain", source)

            judge(first, " " * first + "^")
            for column, mark in ((first + 1, " " * first + "^"), (first + 1, " " * (first + 1) + "^"), (first + 3, " " * (first + 3) + "^"), (len(line), " " * len(line) + "^"), (99, " " * 99 + "^"),
                                 (first, " " * (first + 1) + "^"), (first, " " * (first - 1) + "^"), (first, " " * first + "^^"), (first, " " * first + "^" * len(declared)), (first, " " * first + "^ ^"),
                                 (first, " " * first + "^ "), (first, "\t^"), (first, " " * first), *(((first - 1, " " * (first - 1) + "^"),) if indent else ())):
                with self.subTest(indent=len(indent), column=column, mark=mark), self.assertRaisesRegex(AssertionError, "without its place"):
                    judge(column, mark)
        for column, mark in ((9, " " * 9 + "^^^^"), (1, " ^^^^^"), (1, " ^")):
            self.lemmas(shown(column, mark, "first = refl", gate.THEOREMS[0], self.LEMMA))

    def test_an_altered_refusal(self):
        one = diagnostic()
        block = FAILED.format("//:fang") + one + "found 1 error\n"
        for reason, text, code in (
                ("exit code 0", refused(), 0), ("exit code 37", refused(), 37),
                ("repeated", refused().replace(FAILED.format("//:fang.tests"), FAILED.format("//:fang")), 1),
                ("both production", refused().replace(FAILED.format("//:fang.tests") + one + "found 1 error\n", ""), 1),
                ("both production", refused().replace(block, ""), 1),
                ("repeated", refused().replace(PROGRESS + block, PROGRESS + block + block), 1),
                ("unattributed", refused().replace("(Exit 1)", "(Exit 2)", 1), 1),
                ("unattributed", refused().replace("(Exit 1)", "(Killed)", 1), 1),
                ("unattributed", refused().replace("Checking the theorem of", "Checking the contracts of"), 1),
                ("with 2 at a place", refused(production=one + one), 1),
                ("with 2 at a place", refused(production=one + one, footers=("found 2 errors\n", "found 1 error\n")), 1),
                ("with 1 at a place", refused(footers=("found 2 errors\n", "found 1 error\n")), 1),
                ("with 0 at a place", refused(production=""), 1),
                ("without its place", refused(production=one + "error: no place\n", footers=("found 2 errors\n", "found 1 error\n")), 1),
                ("without its place", refused(production=diagnostic(shown="fatal: unexpected failure")), 1),
                ("without its place", refused(production=diagnostic(shown="fn plain(text: &[u8]) -> usize;")), 1),
                ("without its place", refused(production=one.replace(f"{LINE} | ", f"{LINE + 1} | ")), 1),
                ("without its place", refused(production=one.replace("   | ^\n", "")), 1),
                ("without its place", refused(production=one.replace(f":{LINE}:1", ":999:1")), 1),
                ("without its place", refused(production=one.replace(gate.FRAME, "src/none.rt")), 1),
                *(("without its place", refused(production=one.replace(f":{LINE}:1", place)), 1) for place in NOWHERE),
                # Line 0 is not the last line of the file, whatever it shows.
                ("without its place", refused(production=diagnostic(line=0)), 1), ("without its place", refused(production=diagnostic(line=-1)), 1),
                *(("unexpected output", refused(production=text), 1) for line in (*FATAL, *STRANGE, f"{LINE + 1} | let a = 1;", "   | ^") for text in (
                    line + "\n" + one, one + line + "\n", one.rstrip("\n") + "\n" + line + "\n\n")),
                *(("unexpected output", refused(production=diagnostic(note="     goal returns\n" + line + "\n")), 1) for line in (
                    "     INFO: fatal: unexpected failure", "note without a margin", *("     " + line.strip() for line in (*FATAL, *TROUBLE)))),
                ("unexpected output", refused(footers=("", "found 1 error\n")), 1),
                ("repeated: found", refused(footers=("found 1 error\nfound 1 error\n", "found 1 error\n")), 1),
                ("repeated: error", refused(footers=("found 1 error\n" + one, "found 1 error\n")), 1),
                ("unexpected output", refused(production=one + "thread 'main' panicked at src/check.rs:1:1:\n"), 1),
                ("unexpected output", refused(production=one + "     thread 'main' panicked at src/check.rs:1:1:\n"), 1),
                *(("unexpected output", refused(production=one + line + "\n"), 1) for line in (
                    "  error: a second one", "  fatal runtime error: stack overflow", "     thread 'main' overflowed its stack",
                    "rattle: internal compiler error")),
                *(("unattributed", refused().replace("INFO: Found", line + "\nINFO: Found"), 1) for line in (
                    "INFO: fatal: unexpected failure", "INFO: From Linking: a crash", "INFO: one action failed", "rattle dumped core", *STRANGE, *FATAL,
                    "  error: x", "rattle: internal compiler error", "rattle: compiler crashed", "  thread 'main' overflowed")),
                *(("nothing after", refused(end=gate.END + "\n" + line + "\n"), 1) for line in (
                    "  error: x", "rattle: compiler crashed", "INFO: fatal: unexpected failure", *STRANGE)),
                ("unattributed", refused().replace("INFO: Found", "FATAL: bazel crashed\nINFO: Found"), 1),
                ("unattributed", refused().replace("INFO: Found", "ERROR: another action failed\nINFO: Found"), 1),
                ("no end", refused(end=""), 1),
                ("nothing after", refused(end=gate.END + "\n" + gate.END + "\n"), 1),
                ("must reject", refused(production=diagnostic(line=LINE + 1)), 1),
                ("must reject", refused(production=diagnostic(path=gate.WRITER)), 1),
                ("must reject", refused(tests=diagnostic(CONTRACT.replace("plain", "piece"))), 1),
                ("must reject", refused(tests=diagnostic("expected type `A`, but this has type `B`")), 1),
                ("must reject", refused(tests=one + diagnostic(line=9), footers=("found 1 error\n", "found 2 errors\n")), 1)):
            with self.subTest(reason=reason, text=text[-300:]), self.assertRaisesRegex(AssertionError, reason):
                self.contract(text, code)

    def test_the_quick_trial(self):
        """The trial's own output: Bazel starts it, it refuses the code, counts its errors, and ends with exit code 1."""
        head = "INFO: Found 1 target...\nINFO: 9 processes: 6 internal, 3 processwrapper-sandbox.\nINFO: Build completed successfully, 9 total actions\n"
        start, one, count = gate.STARTED + "\n", diagnostic(), "found 1 error\n"
        contracts = [gate.contract_of("plain", read)]
        good = head + start + one + count

        def trial(text, code=1, contracts=contracts):
            gate.require_refused(run(text, code), contracts, "plain", read)

        trial(good)
        trial(good + "\n")
        other = diagnostic(CONTRACT.replace("plain", "piece"), line=LINE + 2)
        two = one + other
        trial(head + start + two + "found 2 errors\n", contracts=[*contracts, gate.contract_of("piece", read)])
        cases = [("exit code 0", good, 0), ("exit code 37", good, 37), ("exit code -11", good, -11), ("exit code 101", good, 101),
                 ("started 0", head + one + count, 1), ("started 2", head + start + start + one + count, 1),
                 ("no end", head + start + one, 1), ("no end", head + start, 1), ("with 0 at a place", head + start + count, 1),
                 ("with 1 at a place", head + start + one + "found 2 errors\n", 1), ("with 2 at a place", head + start + one + one + "found 2 errors\n", 1),
                 ("without its place", head + start + one + "error: no place\n" + "found 2 errors\n", 1), ("more follows", good + count, 1),
                 ("more follows", good + one, 1), ("exactly the contracts", head + start + two + "found 2 errors\n", 1),
                 ("exactly the contracts", head + start + other + count, 1),
                 # The contract refuses at the line that declares the function, and at no other line of the file.
                 *(("exactly the contracts", head + start + diagnostic(line=line) + count, 1) for line in (1, LINE - 1, LINE + 1, LINE + 2)),
                 ("exactly the contracts", head + start + diagnostic(path=gate.WRITER) + count, 1),
                 *(("without its place", head + start + one.replace(f":{LINE}:1", place) + count, 1) for place in NOWHERE)]
        for trouble in ("INFO: fatal: unexpected failure", "fatal: unexpected failure", "thread 'main' panicked at src/check.rs:1:1:",
                        "rattle: internal compiler error", "Segmentation fault (core dumped)", "ERROR: another action failed"):
            cases += [("trouble before", head + trouble + "\n" + start + one + count, 1), ("more follows", good + trouble + "\n", 1),
                      ("unexpected output", head + start + trouble + "\n" + one + count, 1), ("unexpected output", head + start + one + trouble + "\n" + count, 1)]
        cases += [("trouble before", head + trouble + "\n" + start + one + count, 1) for trouble in (*STRANGE, *FATAL)]
        cases += [("unexpected output", head + start + text + count, 1) for trouble in (*STRANGE, *FATAL)
                  for text in (trouble + "\n" + one, one + trouble + "\n")]
        # The step of an answer that was written for the contract refuses it only as a step that isn't proved.
        trial(head + start + diagnostic(UNPROVED, gate.ANSWERS, 2) + count)
        cases += [("exactly the contracts", head + start + diagnostic(message, gate.ANSWERS, line) + count, 1) for message, line in (
            ("expected an expression, found `:`", 2), ("nothing named `stream-frame-plain-answer` is in scope", 2),
            ("module `Rattle.fang.proofs.Lib`: has errors", 2), (CONTRACT, 2), (UNPROVED, 5))]
        for reason, text, code in cases:
            with self.subTest(reason=reason, text=text[-300:]), self.assertRaisesRegex(AssertionError, reason):
                trial(text, code)
        with self.assertRaisesRegex(AssertionError, "exactly the contracts"):
            trial(good, contracts=[*contracts, gate.contract_of("piece", read)])

    def test_the_quick_trial_that_accepts(self):
        """Exit code 0 alone shows nothing: the trial must have run, and said that it accepts these helpers."""
        head = "INFO: Found 1 target...\nINFO: 9 processes: 6 internal, 3 processwrapper-sandbox.\nINFO: Build completed successfully, 9 total actions\n"
        start, accepted = gate.STARTED + "\n", gate.ACCEPTED + "\n"
        good = head + start + accepted

        def trial(text, code=0):
            gate.require_accepted(run(text, code), "the control")

        memory = "antt: memory is short, so some of the 12 jobs wait at times: 900 MiB are left to take. Under `ulimit -v` or `ulimit -d` each job's stack counts as 1 GiB\n"
        for text in (good, good.rstrip("\n"), good + "\n", head + start + memory + accepted):
            trial(text)
        cases = [("exit code 1", good, 1), ("exit code -11", good, -11), ("started 0", "", 0), ("started 0", head, 0), ("started 0", head + accepted, 0),
                 ("started 2", head + start * 2 + accepted, 0), ("it prints \\[\\]", head + start, 0), ("it prints", good + accepted, 0),
                 ("trouble before", head + accepted + start, 0), ("trouble before", accepted + good, 0),
                 ("it prints", good.replace("stream-frame", "stream"), 0), ("it prints", good.replace(", given --only stream-frame", ""), 0),
                 ("it prints", good.replace("passes", "fails"), 0), ("it prints", head + start + diagnostic() + "found 1 error\n", 0)]
        for trouble in (*STRANGE, *FATAL, *TROUBLE, "thread 'main' panicked at src/check.rs:1:1:", "warning: x"):
            cases += [("it prints", head + start + trouble + "\n" + accepted, 0), ("it prints", good + trouble + "\n", 0), ("it prints", head + start + trouble + "\n", 0),
                      ("it prints", good.replace("verdict.", "verdict. " + trouble), 0)]
        cases += [("trouble before", head + trouble + "\n" + start + accepted, 0) for trouble in (*STRANGE, *FATAL)]
        for reason, text, code in cases:
            with self.subTest(reason=reason, text=text[-300:]), self.assertRaisesRegex(AssertionError, reason):
                trial(text, code)

    def test_exactly_the_named_lemmas(self):
        proof = gate.THEOREMS[0]
        first, second = diagnostic(self.LEMMA, proof, 2), diagnostic(self.LEMMA, proof, 5)
        self.lemmas(first)
        self.lemmas(first + second, ("first", "second"), "found 2 errors\n")
        for output, names, footer in (
                (second, ("first",), "found 1 error\n"), (first + second, ("first",), "found 2 errors\n"),
                (first, ("first", "second"), "found 1 error\n"),
                (first + diagnostic(), ("first",), "found 2 errors\n"),
                (diagnostic("nothing is named `spend`", proof, 2), ("first",), "found 1 error\n")):
            with self.subTest(output=output), self.assertRaisesRegex(AssertionError, "must reject"):
                self.lemmas(output, names, footer)

    def test_the_place_of_a_function(self):
        self.assertEqual(gate.declared_at("plain", self.TEXT), LINE)
        for text in ("", self.TEXT * 2):
            with self.assertRaisesRegex(AssertionError, "one function"):
                gate.declared_at("plain", text)


class Tests(unittest.TestCase):
    NAMES = ("fang::a", "fang::stream::b", "fang::stream_tests::c")

    BUILD = "INFO: Analyzed target //:protocol_test (0 packages loaded, 0 targets configured).\n[71 / 72] Testing //:protocol_test; 7s\n"
    TOLD = "FAIL: //:protocol_test (Exit 1) (see /home/x/testlogs/protocol_test/test.log)\n"
    # The statement of each test that panics, in a source of their own, and what its process prints.
    SITES = {name: gate.Panic(name, "src/a.rt", f"assert_eq!({name[-1]}, wire)") for name in NAMES}
    SOURCE = {"src/a.rt": "".join(f"fn {name[-1]}() {{\n    {{ assert_eq!({name[-1]}, wire); }}\n}}\n" for name in NAMES)}.__getitem__
    PANICS = {name: f"panicked at src/a.rt:{3 * at + 2}:7:\nassertion `left == right` failed\n  left: [1, 20]\n right: []\n"
                    "timeout: the monitored command dumped core\n" for at, name in enumerate(NAMES)}
    TAIL = ("INFO: Found 1 test target...\nTarget //:protocol_test up-to-date:\n  bazel-bin/protocol_test.sh\n"
            "INFO: Elapsed time: 5.1s, Critical Path: 4.0s\nINFO: 12 processes: 7 action cache hit, 6 internal, 11 processwrapper-sandbox.\n")
    PASSED = "INFO: Build completed successfully, 12 total actions\n//:protocol_test      PASSED in 5.3s\n\nExecuted 1 out of 1 test: 1 test passes.\n"
    COUNTS = "INFO: 12 processes: 7 action cache hit, 6 internal, 11 processwrapper-sandbox.\n"
    FAILED = ("INFO: Build completed, 1 test FAILED, 12 total actions\n//:protocol_test      FAILED in 5.3s\n"
              "  /home/x/testlogs/protocol_test/test.log\n\nExecuted 1 out of 1 test: 1 fails locally.\n")
    BIG = ("There were tests whose specified size is too big. Use the --test_verbose_timeout_warnings command line option to see "
           "which ones these are.\n")

    def report(self, failing=(), names=NAMES, passed=None, count=None, reason="panicked"):
        """What a whole run prints."""
        lines = "".join(f"{self.PANICS[name]}FAILED  {name}: {reason}\n" if name in failing else f"ok      {name}\n" for name in names)
        return (self.BUILD + (self.TOLD if failing else "") + "INFO: From Testing //:protocol_test:\n"
                "==================== Test output for //:protocol_test:\n" + lines
                + f"{len(names) - len(failing) if passed is None else passed} passed, {len(failing) if count is None else count} failed\n"
                + "=" * 80 + "\n" + self.TAIL + (self.FAILED if failing else self.PASSED) + self.BIG + "\n")

    def failed(self, text, code, tests, wanted):
        gate.require_failed_tests(run(text, code), "control", [self.SITES[test] for test in tests], wanted, self.SOURCE)

    def other_order(self, text):
        """The same with the target's result before both of Bazel's counts, as in the hosted job 159901949792."""
        head, counts, rest = text.partition(self.COUNTS)
        built, line, rest = rest.partition("\n")
        self.assertTrue(counts and line and built.startswith("INFO: Build completed") and rest.endswith(self.BIG + "\n"))
        return head + rest.removesuffix("\n") + counts + built + "\n"

    def test_both_orders_of_the_summary(self):
        wanted, one = frozenset(self.NAMES), self.NAMES[1]
        good, bad = self.report(), self.report([one])
        for text in (self.other_order(good), self.other_order(good).replace(self.BIG, ""), self.other_order(good) + "\n"):
            gate.require_passed_tests(run(text, 0), "control", wanted)
        self.failed(self.other_order(bad), 3, (one,), wanted)
        built = "INFO: Build completed successfully, 12 total actions\n"
        for text in (self.other_order(good), good):
            for changed in (text + "INFO: Done\n", text + self.COUNTS, text + built, text.replace(self.COUNTS, ""), text.replace(built, ""),
                            text.replace(self.COUNTS, "").replace(built, built + self.COUNTS), text.replace(self.COUNTS, self.COUNTS * 2),
                            text.replace(built, "INFO: x\n" + built), text.replace(self.BIG, "").replace(built, built + self.BIG + self.BIG),
                            text.replace(self.BIG, self.BIG.replace("too big", "too small")), text.replace(self.BIG, self.BIG * 2),
                            text.replace(self.BIG, "WARNING: x\n"), text.replace("Executed 1", built + "Executed 1"),
                            text.replace(built, built.replace("successfully", "")), text.replace(built, "INFO: Build completed, 1 test FAILED, 12 total actions\n")):
                self.assertNotEqual(changed, text)
                with self.subTest(changed=changed[-700:]), self.assertRaisesRegex(AssertionError, "more than Bazel's summary"):
                    gate.require_passed_tests(run(changed, 0), "control", wanted)

    def test_the_panic_of_the_expected_statement(self):
        """A test that must fail prints the panic of its own statement, whole, and nothing else."""
        wanted, one, other = frozenset(self.NAMES), self.NAMES[1], self.NAMES[2]
        text, panic = self.report([one]), self.PANICS[one]
        self.failed(text, 3, (one,), wanted)
        values = "  left: [1, 20]\n right: []\n"
        for changed in (self.PANICS[other], panic.replace(":5:7:", ":6:7:"), panic.replace(":5:7:", ":5:8:"), panic.replace("src/a.rt", "src/b.rt"),
                        panic.replace("left == right", "left != right"), panic.replace("failed\n", "failed: fatal: unexpected failure\n"),
                        *(panic.replace(values, new) for new in (
                            "", values * 2, " right: []\n  left: [1, 20]\n", "  left: [1, 20]\n", values.replace("[1, 20]", "fatal: unexpected failure"),
                            values.replace("[]", "fatal: unexpected failure"), values.replace("[1, 20]", "[1, 20] fatal"), values.replace("[1, 20]", "[1, 2000]"),
                            values.replace("[1, 20]", '"fatal: unexpected failure"'), values.replace("[1, 20]", "1"), values + "one line more\n",
                            *(line + "\n" + values for line in (*FATAL, *STRANGE)), *(values + line + "\n" for line in (*FATAL, *STRANGE)))),
                        "panicked at src/a.rt:5:7:\nassertion failed: fatal: unexpected failure\ntimeout: the monitored command dumped core\n"):
            self.assertNotEqual(changed, panic)
            with self.subTest(changed=changed), self.assertRaisesRegex(AssertionError, "must fail at"):
                self.failed(text.replace(panic, changed), 3, (one,), wanted)
        # The other two kinds of statement say what the source says.
        source = {"src/a.rt": 'fn a() { assert!(f(b"x").is_err()); }\nfn b() { panic!("it ran"); }\n'}.__getitem__
        for statement, printed in (('assert!(f(b"x").is_err())', 'panicked at src/a.rt:1:10:\nassertion failed: f(b"x").is_err()\n' + gate.ENDED),
                                   ('panic!("it ran")', "panicked at src/a.rt:2:10:\nit ran\n" + gate.ENDED)):
            pattern = gate.printed(gate.Panic("a", "src/a.rt", statement), source)
            self.assertTrue(pattern.fullmatch(printed))
            for changed in (printed.replace(":10:", ":11:"), printed.replace("\n" + gate.ENDED, ": fatal\n" + gate.ENDED), printed.replace("i", "I"), printed + "\nfatal"):
                self.assertFalse(pattern.fullmatch(changed))
        for statement in ("assert!(gone)", "fn "):
            with self.assertRaisesRegex(AssertionError, "this statement once"):
                gate.printed(gate.Panic("a", "src/a.rt", statement), source)

    def test_the_bytes_of_the_two_sides(self):
        """Each side is a list of bytes as the compiler prints them, and the two differ."""
        wanted, one = frozenset(self.NAMES), self.NAMES[1]
        text, panic, values = self.report([one]), self.PANICS[one], "  left: [1, 20]\n right: []\n"

        def sides(left, right):
            self.assertEqual(panic.count(values), 1)
            self.failed(text.replace(panic, panic.replace(values, f"  left: {left}\n right: {right}\n")), 3, (one,), wanted)

        every = ", ".join(map(str, range(256)))
        for left, right in (("[]", "[0]"), (f"[{every}]", "[]"), ("[]", f"[{every}]"), ("[1, 2]", "[1, 20]"), ("[1, 20]", "[1, 2]"), ("[1]", "[1, 1]"), ("[1, 1]", "[1]")):
            with self.subTest(left=left, right=right):
                sides(left, right)
        wrong = [f"[{item}]" for item in (256, 260, 299, 300, 999, 1000, "00", "01", "007", "020", "-1", "+1", "1.0", "0x1", " 1", "1 ", "", "1,", "1,2", "1,  2", ", 1", "\u0661", "a")
                 if item != ""] + ["1", "", "[", "[1", "1]", "[[1]]"]
        cases = [pair for item in wrong for pair in ((item, "[7]"), ("[7]", item), (item.replace("[", "[7, "), "[7]"))]
        cases += [(same, same) for same in ("[]", "[0]", "[1, 20]", f"[{every}]")]
        for left, right in cases:
            with self.subTest(left=left[:80], right=right[:80]), self.assertRaisesRegex(AssertionError, "must fail at"):
                sides(left, right)

    def test_the_statements_that_the_writers_mistakes_reach(self):
        texts = lambda path: (guard.ROOT / path).read_text(encoding="utf-8")
        for name, panics, _, _ in gate.RUNTIME:
            for panic in panics:
                with self.subTest(name=name, test=panic.test):
                    gate.printed(panic, texts)

    def test_the_whole_inventory(self):
        wanted, one, two = frozenset(self.NAMES), self.NAMES[1], self.NAMES[2]
        good, bad = self.report(), self.report([one])
        gate.require_passed_tests(run(good, 0), "control", wanted)
        self.failed(bad, 3, (one,), wanted)
        self.failed(self.report([one, two]), 3, (one, two), wanted)
        gate.require_passed_tests(run(good.replace(self.BIG, ""), 0), "control", wanted)
        for reason, text, code in (
                ("missing \\['fang::stream_tests::c'\\]", self.report(names=self.NAMES[:2]), 0),
                ("unknown \\['fang::d'\\]", self.report(names=(*self.NAMES, "fang::d")), 0),
                ("1 repeated", self.report(names=(*self.NAMES, one)), 0),
                ("do not fit", self.report(passed=2), 0), ("do not fit", self.report(count=1), 0), ("do not fit", good, 3),
                ("do not fit", bad, 0), ("must pass every", bad, 3), ("do not fit", good, 37), ("do not fit", bad, 1), ("do not fit", bad, 37),
                ("no single", good * 2, 0), ("no single", good.replace("3 passed, 0 failed\n", ""), 0),
                ("no single", "ERROR: Build failed\n", 1), ("no single", "", 0)):
            with self.subTest(reason=reason), self.assertRaisesRegex(AssertionError, reason):
                gate.require_passed_tests(run(text, code), "control", wanted)
        for failing in ((), self.NAMES[:1], self.NAMES[:2]):
            with self.subTest(failing=failing), self.assertRaisesRegex(AssertionError, "must fail"):
                self.failed(self.report(failing), 3 if failing else 0, (one,), wanted)
        # A test's row has its name alone, or how it failed, which must be the panic above it.
        panic = self.PANICS[one]
        for text, code in ((self.report([one], reason="returned an error"), 3), (self.report([one], reason="panicked: x"), 3),
                           (good.replace("ok      fang::a\n", "ok      fang::a: fatal: unexpected failure\n"), 0),
                           (good.replace("ok      fang::a\n", "ok      fang::a fatal\n"), 0), (good.replace("ok      fang::a\n", "ok fang::a\n"), 0),
                           (bad.replace(panic, panic.replace("timeout: the monitored command dumped core\n", "")), 3),
                           (bad.replace("failed\n  left", "failed\ntimeout: the monitored command dumped core\n  left"), 3)):
            with self.subTest(text=text), self.assertRaisesRegex(AssertionError, "belongs to no test"):
                self.failed(text, code, (one,) if code else (), wanted)

    def test_words_outside_their_place(self):
        """The same results and the same exit code, with something moved out of its place or put beside it."""
        wanted, one = frozenset(self.NAMES), self.NAMES[1]
        for failing, code, end in (((), 0, self.PASSED), ((one,), 3, self.FAILED)):
            text = self.report(failing)
            count = f"{3 - len(failing)} passed, {len(failing)} failed\n"
            line = "=" * 80 + "\n"
            head = "==================== Test output for //:protocol_test:\n"

            def refuse(reason, changed):
                self.assertNotEqual(changed, text)
                with self.subTest(failing=failing, reason=reason, changed=changed[-900:]), self.assertRaisesRegex(AssertionError, reason):
                    self.failed(changed, code, failing, wanted)

            refuse("does not end with its count", text.replace(count, "").replace(line, line + count))
            refuse("does not end with its count", text.replace(count, "").replace(self.TAIL, self.TAIL + count))
            refuse("does not end with its count", text.replace(count, "").replace(head, count + head))
            refuse("belongs to no test", text.replace(count, count + count))
            refuse("belongs to no test", text.replace(head, head + count))
            refuse("belongs to no test", text.replace(count, count + "ok      fang::a\n"))
            refuse("belongs to no test", text.replace(count, count + "fatal: unexpected failure\n"))
            refuse("did not run each", text.replace("ok      fang::a\n", "").replace(line, line + "ok      fang::a\n"))
            refuse("more than Bazel's summary", text.replace(line, line + "ok      fang::a\n"))
            refuse("more than Bazel's summary", text.replace(line, line + count))
            for trouble in ("INFO: fatal: unexpected failure", "FATAL: bazel crashed", "ERROR: Build failed", "error: x", "  error: x",
                            "thread 'main' panicked at src/check.rs:1:1:", "rattle: internal compiler error", "Segmentation fault",
                            "INFO: From Linking: killed", self.TOLD.strip().replace("Exit 1", "Exit 2"), "rattle dumped core", *STRANGE, *FATAL):
                refuse("trouble before the report", text.replace(self.BUILD, self.BUILD + trouble + "\n"))
                refuse("trouble before the report", trouble + "\n" + text)
                refuse("belongs to no test", text.replace(head, head + trouble + "\n"))
                for place in (self.TAIL, end, self.BIG):
                    refuse("more than Bazel's summary", text.replace(place, trouble + "\n" + place))
                    refuse("more than Bazel's summary", text.replace(place, place + trouble + "\n"))
            for changed in (text.replace(end, self.PASSED if failing else self.FAILED), text.replace("//:protocol_test      ", "//:other      "),
                            text.replace("Executed 1 out of 1", "Executed 1 out of 2"), text.replace("INFO: Elapsed", "INFO: Lapsed"),
                            text.replace("Found 1 test", "Found 2 test"), text + "INFO: Done\n", text.replace(end, end * 2), text.replace(end, "")):
                refuse("more than Bazel's summary", changed)
        text, panic = self.report([one]), self.PANICS[one]

        def refuse(reason, changed, code=3):
            self.assertNotEqual(changed, text)
            with self.subTest(reason=reason, changed=changed[-900:]), self.assertRaisesRegex(AssertionError, reason):
                self.failed(changed, code, (one,), wanted)

        refuse("trouble before the report", text.replace(self.TOLD, ""))
        refuse("trouble before the report", text.replace(self.TOLD, self.TOLD * 2))
        for changed in ("", panic * 2, panic + "one line more\n", panic + "ok      fang::a\n", "one line before\n" + panic):
            refuse("belongs to no test", text.replace(panic, changed))
        refuse("does not end with its count", text.replace("2 passed, 1 failed\n", panic + "2 passed, 1 failed\n"))
        with self.assertRaisesRegex(AssertionError, "trouble before the report"):
            gate.require_passed_tests(run(self.TOLD + self.report(), 0), "control", wanted)

    def test_the_declared_tests(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "src")
            (source / "stream").mkdir(parents=True)
            (source / "lib.rt").write_text("#[test]\nfn a() {}\nfn helper() {}\nmod inner {\n    #[test]\n    #[cfg(unix)]\n"
                                           "    fn b() {}\n}\n#[test]\nfn c() {}\n")
            (source / "stream" / "frame.rt").write_text("#[test]\nfn d() {}\n")
            self.assertEqual(gate.declared_tests(Path(folder)),
                             {"fang::a", "fang::inner::b", "fang::c", "fang::stream::frame::d"})
            (source / "lib.rt").write_text("#[test]\nfn a() {}\n#[test]\nfn a() {}\n")
            with self.assertRaisesRegex(AssertionError, "two of one name"):
                gate.declared_tests(Path(folder))


class Published(unittest.TestCase):
    """The programs on disk against the verdicts that the graph's record ties them to."""
    FOLDER = "bazel-out/k8-fastbuild/bin"

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.root = Path(held.name)
        self.rows = [{"test": test, "program": f"{self.FOLDER}/{name}", "verdict": f"{self.FOLDER}/{name}.verdict", "id": 2 * at + 1, "verdict_id": 2 * at + 2}
                     for test, (names, _, _) in guard.TESTS.items() for at, name in enumerate(names)]
        self.bytes = b"\x7fELF" + bytes(range(256)) * 9000  # More than two of the blocks that are read at a time.
        for row in self.rows:
            for name in (row["verdict"], row["program"]):
                (self.root / name).parent.mkdir(parents=True, exist_ok=True)
                (self.root / name).write_bytes(self.bytes)
                (self.root / name).chmod(0o555)
        (self.root / "bazel-bin").symlink_to(self.root / self.FOLDER)
        self.verdict, self.program = (self.root / self.rows[0][name] for name in ("verdict", "program"))

    def compare(self, rows=None, tests=tuple(guard.TESTS)):
        return gate.require_published(self.root, self.rows if rows is None else rows, tests)

    def write(self, path, content, mode=0o555):
        path.unlink()
        path.write_bytes(content)
        path.chmod(mode)

    def refused(self, reason, **given):
        with self.assertRaisesRegex(AssertionError, reason):
            self.compare(**given)

    def test_equal_bytes(self):
        digest = hashlib.sha256(self.bytes).hexdigest()
        self.assertEqual(self.compare(), [row | {"bytes": len(self.bytes), "sha256": digest} for row in self.rows])
        self.assertEqual([row["program"] for row in self.compare(tests=["//:protocol_test"])], [row["program"] for row in self.rows[:2]])
        guard.shared.scrubbed(self.compare())
        # A cache may leave the verdict without the right to run it: only the program is run.
        self.write(self.verdict, self.bytes, 0o444)
        self.compare()

    def test_other_bytes(self):
        for at in (0, len(self.bytes) // 2, len(self.bytes) - 1):
            changed = bytearray(self.bytes)
            changed[at] ^= 1
            for content in (bytes(changed), self.bytes[:at], self.bytes + b"\0"):
                for path in (self.program, self.verdict):
                    self.write(path, content)
                    with self.subTest(at=at, path=path.name, size=len(content)):
                        self.refused("differs from its verdict")
                    self.write(path, self.bytes)
        self.compare()

    def test_only_the_program_for_tests_with_input_or_output_may_be_empty(self):
        self.assertEqual([row["program"].rpartition("/")[2] for row in self.rows], ["protocol_test_harness", "protocol_test_io_harness", "exchange_loopback"])
        for at, row in enumerate(self.rows):
            for name in ("verdict", "program"):
                self.write(self.root / row[name], b"")
            with self.subTest(program=row["program"]):
                if at == 1:
                    self.assertEqual({key: self.compare()[1][key] for key in ("bytes", "sha256")}, {"bytes": 0, "sha256": hashlib.sha256(b"").hexdigest()})
                    # Empty on one side only is still a difference.
                    self.write(self.root / row["program"], b"x")
                    self.refused("differs from its verdict")
                else:
                    self.refused("is empty: " + row["program"].rpartition("/")[2])
            for name in ("verdict", "program"):
                self.write(self.root / row[name], self.bytes)

    def test_what_is_not_a_file_of_its_own(self):
        for path, what in ((self.program, "the published program"), (self.verdict, "the verdict")):
            path.unlink()
            self.refused(f"{what} is missing or a link")
            other = self.verdict if path == self.program else self.program
            path.symlink_to(other)
            self.refused(f"{what} is missing or a link")
            path.unlink()
            path.mkdir()
            self.refused(f"{what} is not a file")
            path.rmdir()
            os.mkfifo(path)
            self.refused(f"{what} is not a file")
            self.write(path, self.bytes)
        self.write(self.program, self.bytes, 0o444)
        self.refused("can't be run")

    def test_a_file_that_changes_while_it_is_read(self):
        stats = []

        def changing(descriptor, true=os.fstat):
            found = true(descriptor)
            stats.append(found)
            return found if len(stats) < 5 else os.stat_result((*found[:6], found.st_size + 1, *found[7:]))

        with unittest.mock.patch.object(gate.os, "fstat", changing):
            self.refused("changed while it was read")

    def test_another_record_or_folder(self):
        first, second, third = self.rows
        self.refused("exactly the programs", rows=self.rows[:2])
        self.refused("exactly the programs", rows=[*self.rows, first])
        self.refused("exactly the programs", rows=[first, second | {"program": f"{self.FOLDER}/other"}, third])
        self.refused("exactly the programs", rows=[first, second, third | {"test": "//:protocol_test"}])
        self.refused("exactly the programs", rows=[first, second, third | {"program": "bazel-out/k8-opt/bin/tests/exchange_loopback"}])
        self.refused("exactly the programs", rows=[], tests=["//:protocol_test"])
        self.refused("to its own verdict", rows=[first | {"verdict": second["verdict"]}, second, third])
        self.refused("to its own verdict", rows=[first | {"verdict": first["program"]}, second, third])
        self.refused("to its own verdict", rows=[first | {"verdict_id": first["id"]}, second, third])
        (self.root / "bazel-bin").unlink()
        (self.root / "bazel-bin").symlink_to(self.root)
        self.refused("another folder")

    @staticmethod
    def worktree():
        """The files of this folder, taken for those of its commit, so that these controls also run before a commit."""
        paths = [path for name in (*gate.INPUTS, gate.WORKFLOW) for path in (guard.ROOT / name, *(guard.ROOT / name).rglob("*")) if path.is_file() and path.suffix != ".pyc"]
        return {path.relative_to(guard.ROOT).as_posix(): path.read_bytes() for path in paths}

    @staticmethod
    def snapshot(folder):
        """The files of a run's own folder."""
        for name in gate.INPUTS:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            if (guard.ROOT / name).is_dir():
                shutil.copytree(guard.ROOT / name, folder / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copyfile(guard.ROOT / name, folder / name)

    def kept(self, part="helpers"):
        """What the runs of one job leave, with a stand-in for the graph and for the check of it."""
        folder, runs, made = self.root / "kept", self.root / "runs", self.root / f"made-{part}"
        shutil.rmtree(folder, ignore_errors=True)
        if made.exists():
            shutil.copytree(made, folder)
            return folder
        same = gate.changed((guard.ROOT / gate.FRAME).read_text(encoding="utf-8"), *gate.EQUIVALENT)
        for name in gate.KEPT_RUNS[part]:
            rows = self.rows if name == gate.CHECKOUT else self.rows[:2]
            shutil.rmtree(runs, ignore_errors=True)
            self.snapshot(runs)
            if name == gate.SAME:
                (runs / gate.FRAME).write_text(same, encoding="utf-8")
            for row in rows:
                for path in (row["verdict"], row["program"]):
                    (runs / path).parent.mkdir(parents=True, exist_ok=True)
                    (runs / path).write_bytes(b"" if "_io_" in path else self.bytes + (b"same" if name == gate.SAME else b""))
                    (runs / path).chmod(0o555)
            with self.stand_in():
                gate.keep_run(folder, name, json.dumps({"published": self.rows, "of": name}), [gate.compared(row, runs) for row in rows], runs)
        shutil.copytree(folder, made)
        return folder

    COMPILER = {"files": 3, "sha256": "c" * 64}

    @contextlib.contextmanager
    def stand_in(self, compiler=COMPILER):
        """Take a list of published programs for a graph, and this folder for its commit. The controls with a real graph try the real one."""
        with unittest.mock.patch.object(gate.guard, "reduced", lambda graph, code, kept=False: (json.dumps(graph, separators=(",", ":"), sort_keys=True), graph)), \
                unittest.mock.patch.multiple(gate, committed=self.worktree, toolchain=lambda graph: compiler):
            yield

    def replay(self, folder, compiler=COMPILER):
        found = io.StringIO()
        with contextlib.redirect_stdout(found), self.stand_in(compiler):
            gate.replay(folder)
        return found.getvalue()

    def test_what_a_run_leaves_is_accepted_again(self):
        for part, names in gate.KEPT_RUNS.items():
            folder = self.kept(part)
            self.assertEqual([line.partition(": its graph is accepted again")[0] for line in self.replay(folder).splitlines() if "its graph" in line], list(names))
            # Where the compiler's repository isn't at hand, the digest of its files is taken as recorded.
            self.replay(folder, None)
            for other in ({"files": 3, "sha256": "d" * 64}, {"files": 4, "sha256": "c" * 64}):
                with self.assertRaisesRegex(AssertionError, "the compiler's repository at hand is not the one that .* was built with"):
                    self.replay(folder, other)
            # A checkout that no longer has the files of its commit replays nothing, though the runs are the ones it was built from.
            for name in ("tests/exchange.rt", "BUILD.bazel", gate.FRAME):
                now = self.worktree()
                with self.stand_in(), unittest.mock.patch.object(gate, "committed", lambda: now | {name: now[name] + b"#"}), \
                        self.assertRaisesRegex(AssertionError, re.escape(f"the run is not made from the files of the commit: ['{name}'], 0 more")):
                    gate.replay(folder)
            # A second run of the same name may not take the place of the first.
            with self.assertRaises(FileExistsError), self.stand_in():
                gate.keep_run(folder, names[-1], json.dumps({"published": self.rows}), self.rows[:2], self.root / "runs")
            # A download does not keep the right to run a file.
            for path in folder.rglob("*"):
                if path.is_file():
                    path.chmod(0o444)
            self.replay(folder)

    def test_whatever_is_changed_in_what_a_run_left_is_refused(self):
        name, base, same = "restored-original-helpers", self.FOLDER, "equivalent-helper"

        def files(run, content, *names):
            def change(folder):
                for one in names:
                    self.write(folder / run / base / one, content)
            return change

        def record(edit):
            def change(folder):
                path = folder / name / "record.json"
                found = json.loads(path.read_text())
                edit(found)
                path.write_text(gate.written(found))
            return change

        def graph(edit, sealed):
            """Another graph, whose digest the record may have too."""
            def change(folder):
                path = folder / name / "graph.json.xz"
                found = json.loads(lzma.decompress(path.read_bytes()))
                edit(found)
                text = json.dumps(found, separators=(",", ":"), sort_keys=True).encode()
                path.write_bytes(lzma.compress(text))
                if sealed:
                    record(lambda held: held.update(graph_sha256=hashlib.sha256(text).hexdigest()))(folder)
            return change

        def everywhere(run, content):
            """Both files of the program and the record, all changed alike."""
            def change(folder):
                files(run, content, "protocol_test_harness", "protocol_test_harness.verdict")(folder)
                path = folder / run / "record.json"
                found = json.loads(path.read_text())
                found["programs"][0].update(bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
                path.write_text(gate.written(found))
            return change

        def behind(file, content):
            def change(folder):
                (folder / name / file).write_bytes((folder / name / file).read_bytes() + content)
            return change

        def instead(run):
            """Another run of the job in the place of this one."""
            def change(folder):
                shutil.rmtree(folder / name)
                shutil.copytree(folder / run, folder / name)
            return change

        def outside(file):
            """The same content, from a place outside of what was kept."""
            def change(folder):
                (folder / name / file).rename(folder.parent / f"elsewhere-{file}")
                (folder / name / file).symlink_to(folder.parent / f"elsewhere-{file}")
            return change

        def linked(folder):
            shutil.rmtree(folder / name)
            (folder / name).symlink_to(same)

        def spelled(text):
            """The same graph in another spelling, with the digest of it in the record."""
            def change(folder):
                path = folder / name / "graph.json.xz"
                content = text(lzma.decompress(path.read_bytes()).decode()).encode()
                path.write_bytes(lzma.compress(content))
                record(lambda held: held.update(graph_sha256=hashlib.sha256(content).hexdigest()))(folder)
            return change
        both = ("protocol_test_harness", "protocol_test_harness.verdict")
        for change, reason in (
                (files(name, b"x", both[0]), "differs from its verdict"), (files(name, b"x", both[1]), "differs from its verdict"), (files(name, b"x", *both), "does not follow from the files"),
                (files(name, b"", *both), "is empty"), (everywhere(name, b"other"), "the same sources gave different programs"), (everywhere(same, self.bytes), "so it was not built"),
                (lambda folder: (folder / name / base / both[0]).unlink(), "keeps other files"), (lambda folder: (folder / name / "more").write_text("x"), "keeps other files"),
                (lambda folder: (folder / name / "link").symlink_to("record.json"), "a link stands"), (lambda folder: shutil.rmtree(folder / name), "not the kept runs of one job"),
                (lambda folder: (folder / "original-writer").mkdir(), "not the kept runs of one job"),
                (lambda folder: ((folder / name / base / both[1]).unlink(), (folder / name / base / both[1]).symlink_to(both[0])), "a link stands"),
                (record(lambda found: found.update(head="0" * 40)), "does not follow from the files"), (record(lambda found: found.update(more=1)), "does not follow from the files"),
                (record(lambda found: found["programs"][0].update(sha256="0" * 64)), "does not follow from the files"), (record(lambda found: found["programs"].pop()), "does not follow from the files"),
                # One run is no other, although two of the same sources have the same programs.
                (instead(same), "does not follow from the files"), (record(lambda found: found.update(run=same)), "does not follow from the files"), (linked, "a link"),
                *((outside(file), "a link stands") for file in ("record.json", "graph.json.xz")),
                (lambda folder: (folder / name / "record.json").write_bytes((folder / name / "record.json").read_bytes().replace(b"\n", b"\r\n")), "does not follow from the files"),
                (lambda folder: (folder / name / "graph.json.xz").write_bytes((folder / name / "graph.json.xz").read_bytes()[:-8]), "graph"),
                (record(lambda found: found.update(sources_sha256="0" * 64)), "does not follow from the files"),
                (record(lambda found: found.update(printed_graph_sha256="x")), "which graph Bazel printed"), (record(lambda found: found.pop("printed_graph_sha256")), "which graph Bazel printed"),
                (record(lambda found: found.update(printed_graph_sha256="0" * 64 + "/x")), "which graph Bazel printed"),
                *((record(edit), "which files of the compiler's repository") for edit in (
                    lambda found: found.pop("toolchain"), lambda found: found.update(toolchain=None), lambda found: found["toolchain"].update(more=1), lambda found: found["toolchain"].update(files="3"),
                    lambda found: found["toolchain"].update(files=True), lambda found: found["toolchain"].update(sha256="s3cr3t"), lambda found: found["toolchain"].update(sha256=3))),
                # Nothing may stand beside what is checked: behind an archive, in an empty folder, or in another spelling.
                (behind("graph.json.xz", b"x"), "something behind"), (behind("graph.json.xz", lzma.compress(b"x")), "something behind"), (behind("record.json", b" "), "does not follow from the files"),
                (lambda folder: (folder / name / "record.json").write_text((folder / name / "record.json").read_text().replace('"head"', '"head": "x",\n "head"', 1)), "does not follow from the files"),
                (lambda folder: (folder / name / "record.json").write_text(re.sub(r'"id": (\d+)', r'"id": \1.0', (folder / name / "record.json").read_text())), "does not follow from the files"),
                (spelled(lambda text: text + " "), "written in another way"), (spelled(lambda text: text.replace('"published"', '"published":0,"published"', 1)), "written in another way"),
                (lambda folder: (folder / name / "empty").mkdir(), "keeps other files"), (lambda folder: (folder / name / "folder").symlink_to(folder), "a link stands"),
                (graph(lambda found: found.update(of="x"), False), "does not follow from the files"),
                (graph(lambda found: found["published"][0].update(id=99), True), "does not follow from the files"),
                (graph(lambda found: found["published"].pop(0), True), "exactly the programs")):
            folder = self.kept()
            change(folder)
            with self.subTest(reason=reason), self.assertRaisesRegex(AssertionError, reason) as caught:
                self.replay(folder)
            self.assertNotRegex(str(caught.exception), "s3cr3t|empty$")
        # Without the repository only the other runs show that one of them had another compiler.
        folder = self.kept()
        record(lambda found: found["toolchain"].update(files=4))(folder)
        with self.assertRaisesRegex(AssertionError, "had other files of the compiler's repository"):
            self.replay(folder, None)
        # Nor can the runs vouch for each other with something that is no count and no digest, the same in each of them.
        for wrong in (dict(files=0), dict(files=-1), dict(files=True), dict(files=3.0), dict(files="3"), dict(files=None), dict(sha256=int("1" * 64)), dict(sha256="C" * 64), dict(sha256="c" * 63), dict(sha256="c" * 65),
                      dict(sha256="c" * 64 + "\n"), dict(sha256=["c" * 64]), dict(sha256=None)):
            folder = self.kept()
            for path in folder.glob("*/record.json"):
                found = json.loads(path.read_text())
                found["toolchain"].update(wrong)
                path.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n")
            for compiler in (None, {"files": 3, "sha256": "c" * 64}):
                with self.subTest(wrong=wrong, at_hand=compiler is not None), self.assertRaisesRegex(AssertionError, "which files of the compiler's repository"):
                    self.replay(folder, compiler)
        for path in ("s3cr3t", "s3cr3t/more"):
            folder = self.kept()
            (folder / Path(path).parts[0] if "/" not in path else folder / name / path).mkdir(parents=True)
            with self.subTest(path=path), self.assertRaisesRegex(AssertionError, "1 others|2 are more") as caught:
                self.replay(folder)
            self.assertNotIn("s3cr3t", str(caught.exception))

    def test_a_replay_checks_the_graph_itself(self):
        """The stand-in of the other tests has no part in this: what is kept there is no graph that the guard accepts."""
        folder = self.kept()
        with unittest.mock.patch.object(gate, "committed", self.worktree), self.assertRaisesRegex(AssertionError, "not built as the pinned Bazel builds one: KeyError"):
            gate.replay(folder)

    def test_only_the_graph_of_a_run_is_kept_for_it(self):
        with self.stand_in():
            for rows, change in ((self.rows[:2], {"id": 99}), (self.rows[:2], {"verdict_id": 99}), (self.rows[:1], {})):
                rows = [rows[0] | change, *rows[1:]]
                with self.subTest(change=change), self.assertRaisesRegex(AssertionError, "is not the one that its programs were compared by"):
                    gate.keep_run(self.root / "kept", "original writer", json.dumps({"published": self.rows}), rows, guard.ROOT)
            # Nor is anything kept of a run that was made from other files.
            self.snapshot(self.root / "runs")
            (self.root / "runs/tests/exchange.rt").write_text("fn main() {}\n")
            with self.assertRaisesRegex(AssertionError, "not made from the files of the commit"):
                gate.keep_run(self.root / "kept", "original writer", json.dumps({"published": self.rows}), self.rows[:2], self.root / "runs")
        # A graph that the checker does not take is not kept either.
        with self.assertRaisesRegex(AssertionError, "not built as the pinned Bazel builds one"):
            gate.keep_run(self.root / "kept", "original writer", '{"not": "the graph"}', self.rows[:2], guard.ROOT)
        self.assertFalse((self.root / "kept").exists())

    def test_what_the_tests_ran_is_kept_with_its_own_graph(self):
        """The step after each accepted run: the graph that Bazel then prints is judged, and stays when there is a place for it."""
        printed = json.dumps({"published": self.rows})
        self.snapshot(self.root)
        with contextlib.redirect_stdout(io.StringIO()), self.stand_in(), unittest.mock.patch.object(gate.guard, "check", lambda graph, code: graph), \
                unittest.mock.patch.object(gate, "bazel", lambda *_, **__: types.SimpleNamespace(returncode=0, stdout=printed)), unittest.mock.patch.object(gate.guard, "sources_of", lambda root: []):
            gate.require_proved_programs(self.root, "original writer")
            self.assertFalse((self.root / "kept").exists())
            gate.require_proved_programs(self.root, "original writer", self.root / "kept")
        record = json.loads((self.root / "kept/original-writer/record.json").read_text())
        self.assertEqual((record["run"], record["printed_graph_sha256"], [row["program"] for row in record["programs"]]),
                         ("original-writer", hashlib.sha256(printed.encode()).hexdigest(), [row["program"] for row in self.rows[:2]]))
        self.assertEqual((self.root / "kept/original-writer" / self.rows[0]["verdict"]).read_bytes(), self.bytes)

    def test_the_sources_of_a_run(self):
        """A run and a replay have exactly the files of the commit. Only the equivalent helper may stand in for the original one."""
        folder, files = self.root / "sources", self.worktree()
        self.snapshot(folder)
        with unittest.mock.patch.object(gate, "committed", lambda: dict(files)):
            whole = gate.sources_digest(guard.ROOT)
            self.assertEqual((whole, gate.sources_digest(folder)), (gate.digest_of(files),) * 2)

            def refused(reason, **given):
                with self.assertRaisesRegex(AssertionError, "not made from the files of the commit: " + reason) as caught:
                    gate.sources_digest(folder, **given)
                self.assertNotIn("s3cr3t", str(caught.exception))

            for name in (gate.FRAME, "src/lib.rt", "specs/Lib.antt", "proofs/Lib.antt", "tests/exchange.rt", "tests/BUILD.bazel", "tests/check_proof_graph.py", "BUILD.bazel", "MODULE.bazel", ".bazelversion"):
                path, own = folder / name, re.escape(f"['{name}']")
                with self.subTest(name=name):
                    path.write_bytes(files[name] + b" ")
                    refused(own + ", 0 more")
                    path.rename(path.with_name("s3cr3t"))
                    refused(own + (", 0 more" if "/" not in name else ", 1 more"))
                    path.with_name("s3cr3t").unlink()
                    refused(own + ", 0 more")
                    path.symlink_to(guard.ROOT / name)
                    refused(own + ", 0 more")
                    path.unlink()
                    path.write_bytes(files[name])
                self.assertEqual(gate.sources_digest(folder), whole)
            (folder / "tools").mkdir()
            for name in gate.UNKNOWN:
                (folder / name).write_text("")
                refused(re.escape(f"['{name}'], 0 more"))
                (folder / name).unlink()
            for name in ("src/s3cr3t.rt", "tests/s3cr3t.py", "tests/s3cr3t.pyc"):
                (folder / name).write_text("")
                refused(r"\[\], 1 more")
                (folder / name).unlink()
            (folder / "src/s3cr3t").symlink_to(guard.ROOT / "src")
            refused(r"\[\], 1 more")
            (folder / "src/s3cr3t").unlink()
            (folder / "tests/__pycache__").mkdir()
            (folder / "tests/__pycache__/x.pyc").write_text("")
            self.assertEqual(gate.sources_digest(folder), whole)
            # The equivalent helper is another run, and neither passes for the other.
            refused(re.escape(f"['{gate.FRAME}']"), equivalent=True)
            with contextlib.redirect_stdout(io.StringIO()):
                gate.change(folder, *gate.EQUIVALENT)
            refused(re.escape(f"['{gate.FRAME}']"))
            self.assertNotEqual(gate.sources_digest(folder, equivalent=True), whole)
            (folder / gate.FRAME).write_bytes((folder / gate.FRAME).read_bytes() + b" ")
            refused(re.escape(f"['{gate.FRAME}']"), equivalent=True)
        # The checkout has its workflow too, and each file and name counts in the digest.
        with unittest.mock.patch.object(gate, "committed", lambda: files | {gate.WORKFLOW: b"other"}), self.assertRaisesRegex(AssertionError, re.escape(f"['{gate.WORKFLOW}']")):
            gate.sources_digest(guard.ROOT)
        for name in files:
            self.assertNotEqual(gate.digest_of(files | {name: files[name] + b" "}), whole)
            self.assertNotEqual(gate.digest_of({key + " " * (key == name): value for key, value in files.items()}), whole)

    def test_the_files_of_the_commit(self):
        """They come from the commit, whatever the folder has by now."""
        folder = self.root / "repository"
        self.snapshot(folder)
        (folder / gate.WORKFLOW).parent.mkdir(parents=True)
        shutil.copyfile(guard.ROOT / gate.WORKFLOW, folder / gate.WORKFLOW)

        def git(*words):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *words], cwd=folder, check=True, stdout=subprocess.DEVNULL)
        git("init", "-q")
        git("add", "-A")
        git("commit", "-q", "-m", "x")
        with unittest.mock.patch.object(gate, "ROOT", folder):
            self.assertEqual(gate.committed(), self.worktree())
            gate.sources_digest(folder)
            for name in ("tests/exchange.rt", gate.WORKFLOW):
                content = (folder / name).read_bytes()
                (folder / name).write_bytes(content + b"#")
                self.assertEqual(gate.committed(), self.worktree())
                with self.assertRaisesRegex(AssertionError, re.escape(f"['{name}'], 0 more")):
                    gate.sources_digest(folder)
                (folder / name).write_bytes(content)
            (folder / "src/link.rt").symlink_to("lib.rt")
            git("add", "-A")
            git("commit", "-q", "-m", "y")
            with self.assertRaisesRegex(AssertionError, "something else than files"):
                gate.committed()

    def test_the_files_of_the_compiler(self):
        folder, made = self.root / "repository/rattle", guard.DIRECTORY.split("/")
        parts = [*made, *guard.RATTLE.split("/"), "rattle", *guard.RATTLE.split("/"), "build", "rattle", "bazel", "run_tests.sh", "src"]
        parents = [0, 1, 2, 3, 4, 5, 0, 7, 8, 9, 8, 11, 0]
        graph = json.dumps({"targets": [], "actions": [], "pathFragments": [{"id": at + 1, "label": part, "parentId": above} for at, (part, above) in enumerate(zip(parts, parents))],
                            "artifacts": [{"id": at, "pathFragmentId": at} for at in (6, 10, 12, 13)]})
        sources = ("BUILD.bazel", "MODULE.bazel", "antt/lib/a.antt", "bazel/run_tests.sh", "library/std/src/lib.rt", "logic/b/c.antt")
        for name in (*sources, "build/rattle", "build/log", "s3cr3t"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(name)
        with unittest.mock.patch.dict(os.environ, {"RATTLE_WORKSPACE": str(folder)}):
            found = gate.toolchain(graph)
            # All sources, whether the graph names them or not, and of what is built only what it names.
            lines = "".join(f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n" for name in sorted((*sources, "build/rattle")))
            self.assertEqual(found, {"files": 7, "sha256": hashlib.sha256(lines.encode()).hexdigest()})
            for name in (*sources, "build/rattle"):
                (folder / name).write_text("other")
                self.assertNotEqual(gate.toolchain(graph), found)
                (folder / name).write_text(name)
            (folder / "library/std/src/more.rt").write_text("")
            self.assertEqual(gate.toolchain(graph)["files"], 8)
            (folder / "library/std/src/more.rt").unlink()
            for name in ("build/rattle", "bazel/run_tests.sh", "MODULE.bazel"):
                (folder / name).unlink()
                with self.assertRaisesRegex(AssertionError, "lacks files of this build: 1$"):
                    gate.toolchain(graph)
                (folder / name).write_text(name)
            self.assertEqual(gate.toolchain(graph), found)
            for name in ("a\nb", "a\rb", "a\tb", "a\x1bb", "a\x7fb", "a\u2028b", f"a\n{'0' * 64}  b"):
                strange = folder / "library/std" / name
                strange.write_text("s3cr3t")
                with self.subTest(name=name), self.assertRaisesRegex(AssertionError, "another control character: 1$"):
                    gate.toolchain(graph)
                strange.unlink()
            # The real repository has folders of its proof library as links to others that no list names.
            # They are beside the module, in the same repository, and have links of their own.
            beside = folder.parent / "antt"
            (beside / "port").mkdir(parents=True)
            (beside / "third_party").mkdir()
            (beside / "third_party/q.antt").write_text("one")
            (beside / "port/p.antt").write_text("one")
            (beside / "port/q.antt").symlink_to("../third_party/q.antt")
            (folder / "antt/port").symlink_to("../../antt/port")
            linked = gate.toolchain(graph)
            self.assertEqual(linked["files"], 9)
            for name in ("port/p.antt", "third_party/q.antt"):
                (beside / name).write_text("two")
                self.assertNotEqual(gate.toolchain(graph), linked)
                (beside / name).write_text("one")
            self.assertEqual(gate.toolchain(graph), linked)
            (folder / "antt/port").unlink()
            (folder / "library/std/again").symlink_to("..")
            with self.assertRaisesRegex(AssertionError, "a link to one that it is in"):
                gate.toolchain(graph)
            (folder / "library/std/again").unlink()
            self.assertEqual(gate.toolchain(graph), found)
            # A link may lead to another place in the repository, and nowhere else. What it leads to there is neither read nor named.
            outside = self.root / "rattle-s3cr3t"
            (outside / "more").mkdir(parents=True)
            (outside / "file.rt").write_text("s3cr3t")
            (outside / "more/file.rt").write_text("s3cr3t")
            opened = []
            (folder.parent / "skills").mkdir()
            (folder.parent / "skills/file.rt").write_text("s3cr3t")
            (folder.parent / "antt-s3cr3t").mkdir()
            (beside / "port/out.antt").symlink_to(outside / "file.rt")
            for name, target in (("antt/port", "../../antt/port"), ("antt/out", "../../skills"), ("antt/out", "../../antt-s3cr3t"), ("antt/out", "../.."), ("library/std/out.rt", outside / "file.rt"), ("library/std/out.rt", "../../../../rattle-s3cr3t/file.rt"), ("antt/out", outside), ("antt/out", "../../../rattle-s3cr3t/more"), ("logic/none", "s3cr3t"),
                                 ("logic/none", outside / "s3cr3t"), ("logic/none", "none"), ("build/rattle", outside / "file.rt"), ("bazel/run_tests.sh", outside / "file.rt"), ("MODULE.bazel", outside / "file.rt")):
                content = (folder / name).read_text() if (folder / name).is_file() else None
                if content is not None:
                    (folder / name).unlink()
                (folder / name).symlink_to(target)
                with self.subTest(name=name, target=target), unittest.mock.patch.object(gate, "open", lambda path, mode: opened.append(Path(path)) or open(path, mode), create=True), \
                        self.assertRaisesRegex(AssertionError, "leads nowhere" if "none" in name else "leads out of it$") as caught:
                    gate.toolchain(graph)
                self.assertNotIn("s3cr3t", str(caught.exception))
                (folder / name).unlink()
                if content is not None:
                    (folder / name).write_text(content)
            (beside / "port/out.antt").unlink()
            self.assertFalse([path for path in opened if not path.is_relative_to(folder.resolve())])
            self.assertEqual(gate.toolchain(graph), found)
            # The repository itself may be behind a link.
            (self.root / "behind").symlink_to(folder)
            with unittest.mock.patch.dict(os.environ, {"RATTLE_WORKSPACE": str(self.root / "behind")}):
                self.assertEqual(gate.toolchain(graph), found)
            # The graph is not trusted for its paths either.
            for wrong in ("..", ".", "", "run_tests.sh/../../../rattle-s3cr3t/file.rt", "../../rattle-s3cr3t/file.rt", "/run_tests.sh", "./run_tests.sh", "run_tests.sh/", "run_tests.sh\n"):
                self.assertEqual(graph.count('"run_tests.sh"'), 1)
                with self.subTest(wrong=wrong), self.assertRaisesRegex(AssertionError, "that are not plain: 1$") as caught:
                    gate.toolchain(graph.replace('"run_tests.sh"', json.dumps(wrong)))
            del os.environ["RATTLE_WORKSPACE"]
            self.assertIsNone(gate.toolchain(graph))

    def test_a_replay_knows_every_file_of_the_compiler_that_the_build_read(self):
        """The kept graph leaves steps out. What only those read must be among the sources that count anyway."""
        with self.stand_in(), unittest.mock.patch.object(gate, "toolchain", lambda text: {"files": len(text), "sha256": "c" * 64}), \
                unittest.mock.patch.object(gate.guard, "sources_of", lambda root: []), unittest.mock.patch.object(gate, "sources_digest", lambda *_, **__: "d" * 64), \
                self.assertRaisesRegex(AssertionError, "that a replay would not know"):
            gate.keep_run(self.root / "kept", "checkout", json.dumps({"published": self.rows}, indent=1), self.rows, self.root)

    def test_no_run_is_accepted_without_its_graph(self):
        with unittest.mock.patch.object(gate, "bazel", lambda *_, **__: types.SimpleNamespace(returncode=1, stdout=json.dumps({"published": self.rows}), stderr="broken")), self.stand_in(), \
                self.assertRaisesRegex(AssertionError, "no action graph for original writer: broken"):
            gate.require_proved_programs(self.root, "original writer")

    def test_the_command(self):
        """What each option does, and which of them do not go together."""
        calls, held = [], self.root / "held"
        (self.root / "graph").write_text("{}")
        (self.root / "record").write_text(json.dumps({"published": self.rows}))
        published = ["--published", str(self.root / "record")]
        with unittest.mock.patch.multiple(gate, main=lambda *given: calls.append(("main", *given)), replay=lambda *given: calls.append(("replay", *given)),
                                          keep_run=lambda *given: calls.append(("keep", *given)), require_published=lambda *given: ["rows"]), contextlib.redirect_stderr(io.StringIO()):
            gate.command(["--replay", str(held)])
            gate.command(["--part", "writer", "--keep", str(held)])
            gate.command([])
            gate.command([*published, "--keep", str(held), "--graph", str(self.root / "graph")])
            for wrong in (["--keep", str(held)], ["--part", "helpers", "--keep", str(held)], [*published, "--keep", str(held)], [*published, "--graph", "x"], ["--graph", "x"],
                          ["--replay", str(held), "--part", "writer"], ["--replay", str(held), "--keep", str(held)], ["--replay", str(held), *published]):
                with self.subTest(wrong), self.assertRaises(SystemExit):
                    gate.command(wrong)
            (held / gate.CHECKOUT).mkdir(parents=True)
            gate.command(["--part", "helpers", "--keep", str(held)])
            gate.command([*published, "--record", str(self.root / "written")])
        self.assertEqual(json.loads((self.root / "written").read_text()), ["rows"])
        self.assertEqual(calls, [("replay", held), ("main", "writer", held), ("main", None, None), ("keep", held, gate.CHECKOUT, "{}", ["rows"], gate.ROOT), ("main", "helpers", held)])

    def test_the_files_that_a_cache_must_leave(self):
        """The pattern that Bazel gets names each verdict and program that is compared, and nothing else."""
        pattern = gate.DOWNLOAD.partition("=")[2]
        self.assertIn(f"keep='{gate.DOWNLOAD}'\n", (guard.ROOT / ".github/workflows/stream-frame.yml").read_text(encoding="utf-8"))
        self.assertTrue(all(re.search(pattern, row[name]) for row in self.rows for name in ("verdict", "program")))
        for path in (f"{self.FOLDER}/protocol_test_harness.theorem", f"{self.FOLDER}/protocol_test_harness.verdict.cache", f"{self.FOLDER}/x/protocol_test_harness",
                     f"{self.FOLDER}/tests/protocol_test_harness", f"{self.FOLDER}/protocol_test_harnessXverdict", f"x/{self.FOLDER}/protocol_test_harness"):
            self.assertFalse(re.search(pattern, path), path)


class Writer(unittest.TestCase):
    def setUp(self):
        self.code = guard.sources_of(guard.ROOT)
        self.texts = {path: (guard.ROOT / path).read_text(encoding="utf-8") for path in self.code}

    def test_only_the_listed_uses_of_the_latch_are_accepted(self):
        guard.check_writer(self.texts.get, self.code)
        writer, helpers, tests, wire = guard.WRITER, guard.HELPERS, guard.HELPER_TESTS, "src/stream_tests.rt"
        flush = "    pub fn flush(&mut self) -> Result<(), RequestError> { "
        ending = "    match writer.latch.ending(is_head, produced) {"
        changes = [(writer, "self.latch.close();", new) for new in (
            "self.latch.shut = true;", "self.latch.shut=true;", "self . latch . shut = true;", "self.latch.r#shut = true;",
            "Latch::close(&mut self.latch);", "let latch = &mut self.latch; latch.close();", "self.latch.reset();", 'let _u = "//"; self.latch.shut = true;',
            "/* a /* b */ */ self.latch.shut = true;")]
        changes += [(writer, flush, flush + new) for new in (
            "self.latch = Latch::open(); ", "self.latch\n            = Latch::open(); ", "if self.latch.shut { return Err(CLOSED); } ",
            "std::mem::swap(&mut self.latch, &mut Latch::open()); ", "let old = std::mem::replace(&mut self.latch, Latch::open()); ",
            "let StreamWriter { latch, .. } = self; ", "let StreamWriter { latch: Latch { shut }, .. } = self; ", "let made = Latch::open(); ",
            "let of = |writer: &StreamWriter| writer.latch.shut; ", "unsafe { std::ptr::write_bytes(self, 0, 1); } ")]
        changes += [(writer, ending, new + ending) for new in ("    writer.latch = Latch::open();\n", "    let latch = writer.latch;\n", "    let kept = &writer.latch;\n")]
        changes += [
            (writer, "latch: Latch::open()", "latch: Latch { shut: false }"), (writer, "latch: Latch::open()", "latch: Latch{shut:false}"),
            (writer, "    shut: bool,\n", "    pub(crate) shut: bool,\n"), (writer, "    shut: bool,\n", "    shut: bool,\n    other: bool,\n"),
            (writer, "struct Latch {", "pub(crate) struct Latch {"), (writer, "struct Latch {", "#[derive(Clone)]\nstruct Latch {"),
            (writer, "    latch: Latch,\n", "    pub latch: Latch,\n"), (writer, "    latch: Latch,\n", "    pub(crate) latch: Latch,\n"),
            (writer, "mod frame;", "macro_rules! open { ($w:ident) => { $w } }\nmod frame;"), (writer, "mod frame;", "type Flag = Latch;\nmod frame;"),
            (writer, "impl<'a> StreamWriter<'a> {", "impl Latch { fn reopen(&mut self) { self.shut = false; } }\nimpl<'a> StreamWriter<'a> {"),
            (writer, "impl<'a> StreamWriter<'a> {", "impl Clone for Latch { fn clone(&self) -> Latch { Latch::open() } }\nimpl<'a> StreamWriter<'a> {"),
            (helpers, "impl Latch {", "impl Latch {\n    fn reopen(&mut self) { self.shut = false; }\n"),
            (helpers, "impl Latch {", "pub(super) fn reopen(latch: &mut Latch) { latch.shut = false; }\nimpl Latch {"),
            (helpers, "impl Latch {", "impl Latch {\n    #[total]\n    pub(super) fn reopen(&mut self) { self.shut = false; }\n"),
            (helpers, "        ensures { self.new ≡ specs.stream_frame.latched }\n", ""), (helpers, "    pub(super) fn close", "    pub fn close"),
            (helpers, "        self.shut = true;\n    }\n", "        self.shut = true;\n    }\n    fn reopen(&mut self) { self.shut = false; }\n"),
            (helpers, "        self.shut = true;\n    }\n", "        *self = Latch { shut: false };\n    }\n"),
            (helpers, "        self.shut = true;\n    }\n", "        *self = Latch::open();\n    }\n"),
            (tests, "let mut latch = Latch::open();", "let mut latch = Latch { shut: false };"),
            (tests, "let mut latch = Latch::open();", "let mut latch = Latch::open(); latch.shut = true;"),
            (wire, "#[test]", "fn open(latch: &mut Latch) { latch.shut = false; }\n#[test]"),
            ("src/lib.rt", "#[test]", "fn open() -> Latch { Latch { shut: false } }\n#[test]")]
        for path, old, new in changes:
            self.assertIn(old, self.texts[path], "the control has lost its place")
            with self.subTest(path=path, new=new), self.assertRaisesRegex(AssertionError, "latch"):
                guard.check_writer((self.texts | {path: self.texts[path].replace(old, new, 1)}).get, self.code)
        helpers = self.texts[helpers]
        for path in ("src/stream/more.rt", "src/stream_more.rt"):
            with self.subTest(path=path), self.assertRaisesRegex(AssertionError, "latch"):
                guard.check_writer((self.texts | {path: "fn f(w: &mut super::StreamWriter) { w.latch.close(); }"}).get, [*self.code, path])
        with self.subTest("a function after the methods"), self.assertRaisesRegex(AssertionError, "latch"):
            guard.check_writer((self.texts | {guard.HELPERS: helpers + "\nfn reopen() {}\n"}).get, self.code)

    def test_words_in_comments_and_literals_do_not_count(self):
        more = '// self.latch.shut = false;\n/* Latch { /* shut */ } */\nconst A: (&str, &[u8], char, &str) = ("latch \\" shut", b"Latch", \'"\', r#"a " latch"#);\n'
        text = self.texts[guard.WRITER]
        guard.check_writer((self.texts | {guard.WRITER: text.replace("mod frame;", more + "mod frame;", 1)}).get, self.code)
        self.assertEqual(guard.code_of("a // b\n c /* d /* e */ f */ g(\"//\", '\\'', b'\"', 'x', &'a u8) r##\"q\"#q\"##"), 'a c g("", "", "", "", &\'a u8) ""')

    def test_one_more_source_is_refused(self):
        for kind in ("specs", "proofs"):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for path in (*self.code, *guard.SPECS, *guard.PROOFS):
                    (root / path).parent.mkdir(parents=True, exist_ok=True)
                    (root / path).write_text("")
                self.assertEqual(guard.sources_of(root), self.code)
                (root / kind / "Extra.antt").write_text("")
                with self.assertRaisesRegex(AssertionError, "the .*s: unexpected .* and 1 that the rules do not have"):
                    guard.sources_of(root)


def graph_controls(text):
    """Alter one thing at a time in a graph that the guard accepts. Every bound step gets the same alterations."""
    code = guard.sources_of(guard.ROOT)
    bound = {role.output: role for role in guard.roles(code)}
    kept = {row["output"]: row for row in guard.check(json.loads(text), code)["steps"]}
    library = [f"{guard.RATTLE}/library/{name}/{name}" for name in guard.LIBRARY]

    def read(output, path):
        return lambda edit: edit.inputs(output).append(edit.new(path))

    def read_known(output, path):
        return lambda edit: edit.inputs(output).append(edit.artifact(path))

    def unread(output, *paths):
        def change(edit):
            inputs = edit.inputs(output)
            for path in paths:
                inputs.remove(edit.artifact(edit.path(path[1:]) if path[0] == "=" else path))
        return change

    def words(output, *more, at=None):
        """Put words into a command: at its end, or before the first of a given word. `=x` is x below the output directory."""
        def change(edit):
            arguments = edit.arguments(output)
            place = len(arguments) if at is None else arguments.index(at)
            arguments[place:place] = [edit.path(word[1:]) if word[0] == "=" else word for word in more]
        return change

    def without(output, flag, value):
        """Take a flag with this value out of a command."""
        def change(edit):
            arguments, wanted = edit.arguments(output), edit.path(value[1:]) if value[0] == "=" else value
            place = next(at for at, word in enumerate(arguments) if word == wanted and arguments[at - 1] == flag)
            del arguments[place - 1:place + 1]
        return change

    def word(output, old, new=None):
        def change(edit):
            arguments = edit.arguments(output)
            old_word, new_word = (item and (edit.path(item[1:]) if item[0] == "=" else item) for item in (old, new))
            place = arguments.index(old_word)
            arguments[place:place + 1] = [] if new_word is None else [new_word]
        return change

    def threads(output, number):
        """Give a step another number of threads."""
        def change(edit):
            arguments = edit.arguments(output)
            place = arguments.index("--threads") + 1
            assert arguments[place] != number
            arguments[place] = number
        return change

    def swapped(output, first, second):
        def change(edit):
            arguments = edit.arguments(output)
            one, two = (arguments.index(edit.path(path)) for path in (first, second))
            arguments[one], arguments[two] = arguments[two], arguments[one]
        return change

    def both(*changes):
        return lambda edit: [change(edit) for change in changes]

    def made_by(product, label, mnemonic="Genrule", beside=False):
        """Another action makes this file, instead of its own or, with `beside`, as well."""
        def change(edit):
            made, variables = edit.artifact(edit.path(product)), edit.action(product).get("environmentVariables", [])
            for action in () if beside else edit.raw["actions"]:
                action["outputIds"] = [item for item in action["outputIds"] if int(item) != made]
            edit.raw["actions"].append({"targetId": edit.target(label), "mnemonic": mnemonic, "arguments": ["other"], "environmentVariables": variables,
                                        "inputDepSetIds": [], "outputIds": [made]})
        return change

    def stranger(edit, product, path):
        """Another target makes this path, and what belongs beside it, by the same kind of action as makes the product."""
        made = [edit.new(edit.path(name)) for name in guard.family(path)]
        edit.raw["actions"].append(dict(edit.action(product), targetId=edit.target("@@evil+//:evil"), arguments=["evil"], inputDepSetIds=[], outputIds=made))
        return made[guard.family(path).index(path)]

    def copied(output, product):
        """The step reads and names a file of the same kind that another action made, in place of its own."""
        def change(edit):
            made = stranger(edit, product, f"external/evil+/{product.rsplit('/', 1)[-1]}")
            inputs, arguments, old = edit.inputs(output), edit.arguments(output), edit.path(product)
            inputs[inputs.index(edit.artifact(old))] = made
            arguments[:] = [edit.view.paths[made] if argument == old else argument for argument in arguments]
        return change

    def without_logic(name, outputs):
        """One of the logic's directories is missing: its value and every source below it, in all of these steps."""
        def change(edit):
            for output in outputs:
                arguments, inputs = edit.arguments(output), edit.inputs(output)
                place = next(at for at, value in enumerate(arguments) if value.startswith(name + "=") and arguments[at - 1] == "--logic")
                folder = arguments[place].partition("=")[2] + "/"
                del arguments[place - 1:place + 1]
                inputs[:] = [item for item in inputs if not edit.view.paths[item].startswith(folder)]
        return change

    def variables(output, change):
        return lambda edit: change(edit.action(output).setdefault("environmentVariables", []))

    def twin(output, path):
        """The step reads another artifact with the path of this source."""
        def change(edit):
            inputs = edit.inputs(output)
            place = inputs.index(edit.artifact(path))
            inputs[place] = edit.new(path)
        return change

    def another_verdict(edit):
        edit.raw["actions"].append(dict(edit.action("protocol_test_harness.verdict"),
                                        outputIds=[edit.new(edit.path(name)) for name in guard.family("other.verdict")]))

    def foreign_verdict(edit):
        stranger(edit, "protocol_test_harness.verdict", "external/evil+/other.verdict")

    cases = [("the verdicts", another_verdict), ("the verdicts", foreign_verdict)]
    checked = [f"{guard.RATTLE}/bazel/{name}" for name in ("checked_logic", "checked_linux_logic")]
    for output, role in bound.items():
        command, reads = f"the command of {output}: ", f"what {output} reads"
        verdict, compiled, products = role.command == "verdict", role.command in guard.SECOND, [row["path"] for row in kept[output]["products"]]
        # Flags with which a step proves less, or another output: each alone, and with a value in both forms.
        for flag in (*guard.NARROWING, "--axiom", "--unproved-module", "--sliced", "--fallback"):
            cases += [(command, words(output, *more, at="--output")) for more in ((flag,), (flag, "x"), (flag + "=x",))]
        cases += [(command, words(output, "--if-io-tests=x")), (command, words(output, "--if-io-tests", "=fang.rti")),
                  (command, words(output, "--no-fallback")), (command, words(output, "--output", "=" + output)),
                  (command, word(output, "=" + output, "=other.theorem")), (command, words(output, "=" + output)),
                  (command, words(output, "evil")), (command, words(output, "--threads", "1")),
                  (command, word(output, "--threads", "--thread")),
                  *((command, threads(output, number)) for number in ("8", "" if compiled else "1", "12" if compiled else "120"))]
        # Every product that a step reads: gone while the command still names it, and swapped for another action's.
        cases += [(reads, unread(output, "=" + product)) for product in products]
        named = [product for product in products if not product.endswith((".below", ".records", ".layouts"))]
        cases += [(command, copied(output, product)) for product in named]
        # A library's contracts, or its theorem and its bodies, gone from the command and from the inputs alike.
        for name in library if not compiled else ():
            if verdict:
                cases += [(command, both(without(output, "--bodies", f"={name}.rtb"), word(output, f"={name}.theorem"),
                                         unread(output, f"={name}.rtb", f"={name}.theorem")))]
            else:
                side = f"={name}.contracts" + (".layouts" if role.command == "typing" else ".below")
                cases += [(command, both(without(output, "--contracts", f"={name}.contracts"), unread(output, f"={name}.contracts", side))),
                          (reads, unread(output, side))]
        # Interfaces, and the values of --if-io-tests, gone alike.
        for value in role.interfaces:
            gone = [without(output, "--interface", "=" + value), unread(output, "=" + value)]
            gone += [without(output, "--if-io-tests", "=" + value)] if role.io else []
            cases += [(command, both(*gone)), (command, without(output, "--interface", "=" + value))]
        for value in guard.IO_VALUES if role.io else ():
            cases += [(command, without(output, "--if-io-tests", "=" + value)), (command, word(output, "--if-io-tests", "--interface"))]
        # One file more, from anywhere, that the command doesn't name; and one that it does.
        cases += [(reads, read(output, path)) for path in (
            "proofs/Extra.antt", "specs/Extra.antt", "src/extra.rt", f"{guard.RATTLE}/bazel/harness/Extra.antt", f"{guard.RATTLE}/library/core/src/lib.rt",
            "external/evil+/proofs/Extra.antt", "external/rattle+more/Extra.antt")]
        cases += [] if guard.shared.HARNESS_ROOT in role.reads else [(reads, read_known(output, guard.shared.HARNESS_ROOT))]
        cases += [(command, both(read(output, "proofs/Extra.antt"), words(output, "--antt", "Extra.antt=proofs/Extra.antt")))]
        # The logic: one directory less, one source less, one source more.
        lemmas = f"{guard.RATTLE}/logic/contracts/src/"
        cases += [(command, words(output, "--logic", "Extra=proofs")), (reads, read_known(output, lemmas + "Lib.antt"))] if compiled else [
            ("the logic that", without_logic("RattleContracts", [output])), ("the logic sources", unread(output, lemmas + "Lib.antt")),
            ("the logic sources", read(output, lemmas + "Extra.antt")), ("the logic that", words(output, "--logic", "Extra=proofs"))]
        # Its environment.
        cases += [("the environment", variables(output, lambda found: found.append({"key": "RATTLE_ONLY", "value": "x"}))),
                  ("the environment", variables(output, lambda found: found.clear())),
                  *(("the environment", variables(output, lambda found, value=value: found[0].update(value=value))) for value in (
                      "glibc.malloc.top_pad=1:x", "glibc.malloc.top_pad=1", guard.ENVIRONMENT[0][1] + ":glibc.malloc.check=3",
                      guard.ENVIRONMENT[0][1].replace("hugetlb=1", "hugetlb=0")))]
        # Its sources, its order and its maker.
        cases += [(reads, unread(output, path)) for path in (*(guard.CALLERS if "src/lib.rt" in role.reads else role.reads),
                                                             *(path for _, _, path in role.antt))]
        cases += [("repeated artifact of a source", twin(output, path)) for path in (*role.reads[:3], *(path for _, _, path in role.antt[:2]))]
        cases += [(command, word(output, role.root, "evil.rt"))] if role.root else []
        cases += [(command, word(output, "--tests"))] if role.tested else [(command, words(output, "--tests", at="--output"))]
        for flag, name, path in role.antt:
            cases += [(command, word(output, f"{name}={path}", f"{name}=proofs/Other.antt")),
                      (command, words(output, flag, f"{name}={path}")),
                      (command, both(without(output, flag, f"{name}={path}"), unread(output, path)))]
        cases += [("in another order", swapped(output, *(
            role.interfaces[:2] if compiled else (f"{name}.theorem" if verdict else f"{name}.contracts" for name in library[:2])))),
                  ("unexpected producer", graphs.owner(output, "//:other")), ("unexpected producer", graphs.owner(output, "//:fang.tests")
                   if role.owner != "//:fang.tests" else graphs.owner(output, "//:fang")),
                  ("competing producer", made_by(output, "//:other", beside=True))]
    # The makers of what the steps read, each file once: another target's, another kind of action, and a second one.
    products = {product["path"] for row in kept.values() for product in row["products"]}
    for product in sorted(products - set(bound)):
        label, mnemonic = guard.maker_of(product)
        # A file that has others beside it is missed at its own step. The steps of the logic are named in short.
        lost = ("the files that make " if len(guard.family(product)) > 1 else
                "unexpected producer of the compiler: " if product == guard.COMPILER else
                f"unexpected producer of {product.rsplit('/', 1)[1]}: ")
        cases += [(lost, made_by(product, "@@evil+//:evil", mnemonic)), (lost, made_by(product, label, "FileWrite")),
                  ("competing producer of ", made_by(product, label, mnemonic, beside=True))]
    # The same omission in every step, and in the step that makes the checked logic: only the pinned list shows it.
    cases += [("the logic that", without_logic("RattleContracts", [
                  *(output for output, role in bound.items() if role.command not in guard.SECOND), *checked])),
              ("the command that makes checked_logic is not", without_logic("RattleContracts", checked[:1])),
              ("the logic sources of checked_linux_logic", unread(checked[1], f"{guard.RATTLE}/logic/contracts/src/Lib.antt")),
              ("what makes checked_logic reads", unread(checked[0], f"{guard.RATTLE}/logic/contracts/src/Lib.antt"))]
    # A file beside another comes from the same action: a second action of the same target and kind makes it instead. That
    # holds for every step of the compiler in the graph, so also for files that nothing bound reads.
    whole = guard.Graph(json.loads(text))
    steps = [action for action in whole.actions if action["mnemonic"].startswith("Rattle")]
    prefix = whole.paths[int(next(action for action in steps if action["mnemonic"] == "RattleVerdict")["outputIds"][0])].split("/bin/")[0] + "/bin/"
    for action in steps:
        for product in [whole.paths[int(item)].removeprefix(prefix) for item in action["outputIds"]] if len(action["outputIds"]) > 1 else ():
            cases += [("the files that make ", made_by(product, whole.owner(action), action["mnemonic"]))]

    # A source that a step of the logic reads: made by an action, or another artifact with its path.
    lemma = f"{guard.RATTLE}/logic/contracts/src/Lib.antt"

    def made_source(path, times=1):
        """Actions of another target make this source."""
        return lambda edit: edit.raw["actions"].extend({"targetId": edit.target("@@evil+//:evil"), "mnemonic": "FileWrite", "arguments": ["other"],
                                                        "inputDepSetIds": [], "outputIds": [edit.artifact(path)]} for _ in range(times))

    setup, hasher = "external/bazel_tools/tools/genrule/genrule-setup.sh", f"{guard.RATTLE}/bazel/hash_library.sh"
    for name, output, path in (("the compiler", guard.COMPILER, setup), ("the compiler", guard.COMPILER, f"{guard.RATTLE}/build/rattle"),
                               ("compiler_logic.hashes", f"{guard.RATTLE}/bazel/compiler_logic.hashes", hasher),
                               ("compiler_logic.hashes", f"{guard.RATTLE}/bazel/compiler_logic.hashes", None),
                               ("stated_logic.hashes", f"{guard.RATTLE}/bazel/stated_logic.hashes", None), ("logic.hashes", f"{guard.RATTLE}/bazel/logic.hashes", None),
                               ("linux_logic.hashes", f"{guard.RATTLE}/bazel/linux_logic.hashes", None)):
        path = path or next(whole.paths[item] for item in sorted(whole.inputs(whole.only_producer(whole.only_artifact(prefix + output, "the control"), "the control")))
                            if whole.paths[item].endswith(".antt"))
        cases += [(f"what makes {name} reads a source that an action makes: {path}", made_source(path)),
                  (f"repeated artifact of a source of {name}", twin(output, path))]
    # The steps that check the logic read the sources that a hash step has read before them, which refuses a second artifact first.
    cases += [(f"repeated artifact of a source of stated_logic.hashes: {lemma}", twin(output, lemma)) for output in checked]

    # Only the pinned links have two makers, and those are one action twice. Two like actions of any other kind, target or
    # path are refused, and so is one of the links with one maker, with three, or with two that differ.
    def twice(label, mnemonic, path, times=2):
        def change(edit):
            made = edit.new(path)
            edit.raw["actions"].extend({"targetId": edit.target(label), "mnemonic": mnemonic, "arguments": ["other"], "inputDepSetIds": [],
                                        "outputIds": [made]} for _ in range(times))
        return change

    links = sorted((whole.paths[item], whole.owner(makers[0]), makers[0]["mnemonic"]) for item, makers in whole.producers.items() if len(makers) > 1)
    toolchain, kind = links[0][1:]

    def link(path, change):
        def edited(edit):
            made = edit.artifact(path)
            change(edit, [action for action in edit.raw["actions"] if made in map(int, action["outputIds"])])
        return edited

    unnamed = "competing producer of (a name that the rules do not have)"
    cases += [(unnamed, twice("@@evil+//:evil", mnemonic, "bazel-out/evil")) for mnemonic in ("Genrule", "FileWrite")]
    cases += [(unnamed, twice(toolchain, "Genrule", "bazel-out/evil")),
              ("the links that two actions make: 65", twice("@@evil+//:evil", kind, "bazel-out/evil")), ("the links that two actions make: 65", twice(toolchain, kind, "bazel-out/evil")),
              ("competing producer of src/lib.rt", made_source("src/lib.rt", 2)), ("competing producer of " + setup, made_source(setup, 2))]
    for path, _, _ in (links[0], links[-1], next(row for row in links if row[1] != toolchain)):
        cases += [("the links that two actions make: 63", link(path, lambda edit, rows: edit.raw["actions"].remove(rows[0]))),
                  ("the links that two actions make: 64", link(path, lambda edit, rows: [row.update(targetId=edit.target("@@evil+//:evil")) for row in rows])),
                  ("the links that two actions make: 64", link(path, lambda edit, rows: [
                      row.update(mnemonic="Symlink" if row["mnemonic"] == "SolibSymlink" else "SolibSymlink") for row in rows])),
                  *((unnamed, link(path, change)) for change in (
                      lambda edit, rows: edit.raw["actions"].append(dict(rows[0])),
                      lambda edit, rows: (edit.raw["actions"].remove(rows[0]), rows[1].update(outputIds=rows[1]["outputIds"] * 2)), lambda edit, rows: rows[0].update(mnemonic="Genrule"),
                      lambda edit, rows: [row.update(mnemonic="Genrule") for row in rows], lambda edit, rows: rows[0].update(actionKey="0" * 64),
                      lambda edit, rows: rows[0].update(targetId=edit.target("@@evil+//:evil"))))]

    def again(product, label, mnemonic):
        """Another action makes another artifact with this path."""
        return lambda edit: edit.raw["actions"].append({"targetId": edit.target(label), "mnemonic": mnemonic, "arguments": ["other"], "inputDepSetIds": [],
                                                        "outputIds": [edit.new(edit.path(product))]})

    def own_path(product):
        """The step reads another artifact with the path of what it makes."""
        return lambda edit: edit.inputs(product).append(edit.new(edit.path(product)))

    for product in ("fang.contracts.cache", "fang.rtg", "fang.rti", "fang.theorem.cache", f"{library[0]}.contracts.cache", f"{library[0]}.rtc", f"{library[0]}.contracts",
                    "tests/exchange_loopback.contracts"):
        cases += [("another artifact has this path", again(product, *maker)) for maker in (guard.maker_of(product), ("@@evil+//:evil", "Genrule"))]
        cases += [("another artifact has this path", own_path(product))]
    # The environment of every kind of step, also of those that aren't bound.
    for product in (f"{library[0]}.contracts", f"{library[0]}.theorem", f"{library[0]}.rti", f"{library[0]}.rtb", "tests/exchange_loopback.contracts",
                    "protocol_test_io_harness.tests.linked-theorem", "protocol_test_harness"):
        cases += [("the environment", variables(product, lambda found: found.append({"key": "BASH_ENV", "value": "x"})))]
        cases += [("the environment", variables(product, lambda found: found.extend([{"key": "GLIBC_TUNABLES", "value": "glibc.malloc.top_pad=1"}] * 2)))]
    for change in (lambda found: found.append({"key": "BASH_ENV", "value": "x"}), lambda found: found.append({"key": "LD_PRELOAD", "value": "x"}),
                   lambda found: found.append(dict(found[0])), lambda found: found[0].update(value="/evil:/bin"), lambda found: found.clear()):
        cases += [("the environment", variables(guard.COMPILER, change))]
    # A file that nothing reads has one maker too, and no action reads what it makes, or makes it twice.
    for product in ("fang.contracts.cache", "fang.rtg", "fang.theorem.cache", f"{library[0]}.contracts.cache", f"{library[0]}.rtg"):
        cases += [("competing producer", made_by(product, *guard.maker_of(product), beside=True))]
    for output in (*bound, f"{library[0]}.contracts", *checked):
        cases += [("reads what it makes", lambda edit, output=output: edit.inputs(output).append(edit.artifact(edit.path(output)))),
                  ("competing producer", lambda edit, output=output: edit.action(output)["outputIds"].append(edit.action(output)["outputIds"][0]))]
    for output in (*bound, *checked):
        cases += [("the environment", variables(output, lambda found: found.append(dict(found[0])))),
                  ("the environment", variables(output, lambda found: found.append(dict(found[0], value="glibc.malloc.top_pad=1"))))]

    # The steps that hash and check the logic: another shell, a word more or less, a file more or less, another maker.
    def shell(output, old, new):
        def change(edit):
            arguments = edit.arguments(output)
            script = arguments[2].replace(edit.path(old[1:]) if old[0] == "=" else old, new, 1)
            if script == arguments[2]:
                raise ValueError(old)
            arguments[2] = script
        return change

    hashes = [f"{guard.RATTLE}/bazel/{name}.hashes" for name, _ in guard.HASHES]
    for output in (*hashes, *checked, guard.COMPILER):
        not_theirs, first = f"the command that makes {'the compiler' if output == guard.COMPILER else output.rsplit('/', 1)[1]} is not", (
            "source" if output == guard.COMPILER else "set -e\n")
        cases += [(not_theirs, shell(output, first, new + first)) for new in ("exit 0\n", "true; exit\n", "# ", ": <<'X'\n", "exec true\n")]
        cases += [(not_theirs, shell(output, first, "")), (not_theirs, words(output, "x")), (not_theirs, word(output, "-c", "-n")),
                  (not_theirs, word(output, "/bin/bash", "/bin/true")),
                  (f"what makes {'the compiler' if output == guard.COMPILER else output.rsplit('/', 1)[1]} reads", read(output, "external/rattle+/x.sh")),
                  ("producer of", made_by(output, "@@evil+//:evil", guard.maker_of(output)[1])),
                  ("producer of", made_by(output, guard.maker_of(output)[0], "FileWrite")),
                  ("competing producer", made_by(output, *guard.maker_of(output), beside=True))]
    for output in checked:
        name = output.rsplit("/", 1)[1]
        cases += [(f"the command that makes {name} is not", shell(output, "exec ", new)) for new in ("# exec ", "echo ", "exec true ", "true || exec ")]
        cases += [(f"the command that makes {name} is not", words(output, *more, at="--output")) for more in (("--trial",), ("--only", "x"), ("--fallback",))]
        cases += [(f"the command that makes {name} is not", edit) for edit in (word(output, "--threads", "--thread"), threads(output, "8"), threads(output, "1"))]
    for output in hashes:
        name = output.rsplit("/", 1)[1]
        cases += [(f"the command that makes {name} is not", shell(output, "bash ", new)) for new in ("# bash ", "true ")]
        cases += [(f"the environment of {name}", variables(output, lambda found: found.append({"key": "BASH_ENV", "value": "x"})))]
    # Steps of Fang's that no verdict here rests on may not prove less either.
    for output in ("protocol_test_io_harness.tests.linked-theorem", "tests/exchange_loopback.contracts"):
        cases += [("is made with", words(output, *more)) for flag in (*guard.NARROWING, "--axiom", "--if-io-tests")
                  for more in ((flag,), (flag + "=x",))]

    # The programs: each is the copy of its own verdict, by the pinned rules' command, and its test gets that very file.
    for test, (names, given, scripts) in guard.TESTS.items():
        script = test[2:].replace(":", "/").lstrip("/") + ".sh"
        tree, step = f"{script}.runfiles", lambda edit, test=test: next(
            action for action in edit.raw["actions"] if action["mnemonic"] == "TestRunner" and edit.view.owner(action) == test)
        for program in names:
            verdict, other = f"{program}.verdict", next(name for name in guard.TESTS["//:protocol_test"][0] if name != program)
            command, reads = f"the command that publishes {program} is not", f"what the step that publishes {program} reads"
            cases += [(command, word(program, "=" + verdict, new)) for new in (f"={other}.verdict", f"={program}.theorem", "=" + program, "/bin/true", None)]
            cases += [(command, word(program, "=" + program, new)) for new in (f"={program}_other", "=" + verdict, None)]
            cases += [(command, word(program, guard.COPY[2], new)) for new in ("true", 'cp "$2" "$1"', 'cp /bin/true "$2"', guard.COPY[2] + "; true")]
            cases += [(command, swapped(program, verdict, program)), (command, words(program, "x")), (command, word(program, "/bin/bash", "/bin/true")),
                      (reads, unread(program, "=" + verdict)), (reads, read(program, "external/evil+/program")),
                      (reads, both(unread(program, "=" + verdict), read_known(program, "src/lib.rt"))),
                      (reads, lambda edit, program=program, verdict=f"{other}.verdict": edit.inputs(program).append(edit.artifact(edit.path(verdict)))),
                      # Both words and inputs alike: a copy of another verdict, or of another action's file.
                      (command, lambda edit, program=program, verdict=verdict, other=f"{other}.verdict": (
                          word(program, "=" + verdict, "=" + other)(edit), unread(program, "=" + verdict)(edit), edit.inputs(program).append(edit.artifact(edit.path(other))))),
                      ("the verdicts of the graph", copied(program, verdict)),
                      (f"unexpected producer of {program}: ", graphs.owner(program, "//:other")),
                      ("the published programs of the graph", lambda edit, program=program: edit.action(program).update(mnemonic="Genrule")),
                      ("the environment", lambda edit, program=program: edit.action(program).update(mnemonic="RattleVerdictCopy")),
                      ("competing producer", made_by(program, *(guard.maker_of(verdict)[0], "RattlePublish"), beside=True)),
                      ("another artifact has this path", own_path(program)), ("the environment", variables(program, lambda found: found.append({"key": "PATH", "value": "/evil"}))),
                      (f"what {test}'s files reads", unread(tree, "=" + program))]
            # The test gets the verdict itself, or a program that another step published.
            cases += [(f"what {test}'s files reads", both(unread(tree, "=" + program), lambda edit, tree=tree, verdict=verdict: edit.inputs(tree).append(edit.artifact(edit.path(verdict)))))]
            cases += [("the published programs of the graph", lambda edit, tree=tree, program=program: edit.inputs(tree).append(stranger(edit, program, "external/evil+/program")))]
        cases += [(f"what {test}'s files reads", unread(tree, "=" + name)) for name in (script, *given)]
        cases += [(f"what {test}'s files reads", unread(tree, name)) for name in scripts]
        cases += [(f"what {test}'s files reads", read(tree, "external/evil+/run.sh")),
                  (f"0 actions RunfilesTree of {test}", graphs.owner(tree, "//:other")),
                  (f"2 actions RunfilesTree of {test}", lambda edit, tree=tree: edit.raw["actions"].append(dict(edit.action(tree), outputIds=[edit.new(edit.path("other.runfiles"))]))),
                  (f"the folder of {test}'s files", lambda edit, tree=tree: edit.action(tree)["outputIds"].append(edit.new(edit.path("other.runfiles")))),
                  *((f"repeated artifact of {test}'s files", twin(tree, name)) for name in scripts),
                  *((f"{test}'s files reads a source that an action makes", made_source(name)) for name in scripts),
                  ("the tests of the graph", lambda edit, step=step: edit.raw["actions"].append(dict(step(edit), targetId=edit.target("//:other_test"), outputIds=[edit.new("bazel-out/evil/x")]))),
                  ("the tests of the graph", lambda edit, step=step: edit.raw["actions"].remove(step(edit))),
                  ("the tests of the graph", lambda edit, step=step: edit.raw["actions"].append(dict(step(edit), outputIds=[edit.new("bazel-out/evil/x")]))),
                  *((f"the command of {test}", lambda edit, step=step, change=change: change(step(edit)["arguments"])) for change in (
                      lambda found: found.append("x"), lambda found: found.pop(), lambda found: found.__setitem__(1, "./other.sh"), lambda found: found.__setitem__(0, "/bin/true")))]

        # The files that Bazel writes for the test: another maker, one that reads or runs something, and the environment.
        path, listed = f"unexpected producer of {prefix}", f"{script}.runfiles_manifest"
        for name in (script, f"{script}.repo_mapping", f"{tree}/MANIFEST", listed):
            cases += [(path + name, made_by(name, "@@evil+//:evil", whole.only_producer(whole.only_artifact(prefix + name, "the control"), "the control")["mnemonic"])),
                      (path + name, made_by(name, test, "Genrule")), (path + name, lambda edit, name=name: edit.action(name).update(arguments=["evil"])),
                      (path + name, variables(name, lambda found: found.append({"key": "PATH", "value": "/evil"}))),
                      (f"what the step that writes {prefix}{name} reads", read(name, "external/evil+/files"))]
        cases += [(f"what the step that writes {prefix}{tree}/MANIFEST reads", unread(f"{tree}/MANIFEST", "=" + listed))]
        cases += [(f"the environment of {test}", lambda edit, step=step, change=change: change(step(edit).setdefault("environmentVariables", []))) for change in (
            lambda found: found.append({"key": "LD_PRELOAD", "value": "/evil.so"}), lambda found: found[0].update(value="/evil"), lambda found: found.clear())]

        def of_runner(change, step=step):
            """Alter the inputs of the test's own step."""
            def changed(edit):
                row = {"id": edit.fresh(), "directArtifactIds": sorted(edit.view.inputs(step(edit)))}
                edit.raw["depSetOfFiles"].append(row)
                step(edit)["inputDepSetIds"] = [row["id"]]
                change(edit, row["directArtifactIds"])
            return changed

        ran = f"what the step of {test} reads"
        cases += [(ran, of_runner(lambda edit, found, tree=tree: found.remove(edit.artifact(edit.path(tree))))),
                  (ran, of_runner(lambda edit, found: found.append(edit.new("external/evil+/run.sh")))),
                  *((ran, of_runner(lambda edit, found, name=name: found.remove(edit.artifact(name)))) for name in guard.SETUP),
                  *(("repeated artifact of the step of //", of_runner(lambda edit, found, name=name: found.__setitem__(
                      found.index(edit.artifact(name)), edit.new(name)))) for name in guard.SETUP)]
    cases += [("reads a source that an action makes", made_source(name)) for name in guard.SETUP]

    def words_of(raw):
        """Every text of a graph, and each part of a path or a command that can stand alone in a refusal."""
        found, pending = set(), [raw]
        while pending:
            item = pending.pop()
            if isinstance(item, str):
                found.add(item)
            else:
                pending += [*item, *item.values()] if isinstance(item, dict) else item if isinstance(item, list) else []
        return found

    # What a refusal may say although the graph did not have it: names and flags of the rules.
    ours = words_of(json.loads(text)) | guard.vocabulary(code) | {*guard.NARROWING, *guard.shared.FORBIDDEN}

    def outcome(number):
        reason, change = cases[number]
        edit = graphs.Edit(text)
        try:
            change(edit)
        except (AssertionError, LookupError, StopIteration, ValueError) as broken:
            return f"case {number}, for {reason!r}, does not find what it should alter: {broken!r}"
        try:
            guard.check(edit.raw, code)
        except AssertionError as refusal:
            told = [word for word in words_of(edit.raw) - ours if len(word) > 3 and re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", str(refusal))]
            if told or type(refusal) is not guard.Refused:
                return f"case {number}, for {reason!r}, repeats what it refuses: {told}"
            return None if reason in str(refusal) else f"case {number}, refused for another reason than {reason!r}: {str(refusal)[:400]}"
        return f"case {number}, an altered graph is accepted: {reason}"

    global OUTCOME
    OUTCOME = outcome
    with multiprocessing.get_context("fork").Pool() as pool:
        wrong = [answer for answer in pool.map(ask, range(len(cases)), chunksize=8) if answer]
    if wrong:
        raise AssertionError("\n".join([f"{len(wrong)} of {len(cases)} altered graphs are not refused as they should be", *wrong[:20]]))
    guard.check(json.loads(text), code)
    print(f"the graph is accepted before and after; {len(cases)} altered graphs are refused, each for its own reason")
    reduced_controls(text, code)


def reduced_controls(text, code):
    """What is kept of the graph has nothing that was not compared, and shows whatever is added to it."""
    kept, bound = guard.reduced(json.loads(text), code)
    if guard.reduced(json.loads(kept), code, kept=True) != (kept, bound) or bound != guard.check(json.loads(text), code):
        raise AssertionError("a kept graph is not accepted as it is, or binds something else")
    secret = [{"key": "TOKEN", "value": "s3cr3t"}]

    def refused(raw, reason, **given):
        try:
            found = guard.reduced(raw, code, **given)[0]
        except AssertionError as refusal:
            if reason and reason in str(refusal) and "s3cr3t" not in str(refusal):
                return
            raise
        if reason or found == json.dumps(raw, separators=(",", ":"), sort_keys=True):
            raise AssertionError(f"not refused, and not seen as another graph: {reason}")

    def refused_anyhow(raw, given):
        try:
            guard.reduced(raw, code, **given)
        except guard.Refused as refusal:
            if "elsewhere" in str(refusal):
                raise
            return
        raise AssertionError("another name of a file is not refused")

    # A graph as Bazel prints it, with private values wherever nobody compares one: the same is kept as without them.
    raw = json.loads(text)
    spare = [action for action in raw["actions"] if not action["mnemonic"].startswith("Rattle") and "arguments" in action and action["mnemonic"] in ("Rustc", "CppCompile", "AnttCheck")]
    for action in raw["actions"]:
        action |= {"actionKey": "s3cr3t", "executionInfo": secret, "executionPlatform": "s3cr3t", "fileContents": "s3cr3t", "substitutions": secret}
    for action in spare:
        action |= {"arguments": ["--token=s3cr3t"], "environmentVariables": secret, "paramFiles": [{"execPath": "s3cr3t", "arguments": ["s3cr3t"]}]}
    raw |= {"configuration": [{"id": 1, "checksum": "s3cr3t"}], "ruleClasses": [{"id": 1, "name": "s3cr3t"}], "aspectDescriptors": ["s3cr3t"]}
    if not spare or guard.reduced(raw, code)[0] != kept or "s3cr3t" in kept:
        raise AssertionError("a value that nobody compares changes what is kept")
    parts = ("targets", "pathFragments", "artifacts", "depSetOfFiles", "actions")
    for source, given in ((text, {}), (kept, {"kept": True})):
        for change in (lambda raw: raw, *(lambda raw, part=part: raw[part][-1] for part in parts)):
            raw = json.loads(source)
            change(raw)["more"] = "s3cr3t"
            refused(raw, "fields that are not known here: 1", **given)
        for number in (0, -1):
            raw = json.loads(source)
            raw["actions"][number].setdefault("environmentVariables", []).append({"key": "A", "more": "s3cr3t"})
            refused(raw, "fields that are not known here: 1", **given)
            raw = json.loads(source)
            raw["actions"][number].setdefault("paramFiles", []).append({"execPath": "x", "more": "s3cr3t"})
            refused(raw, "fields that are not known here: 1", **given)
    # In what stays of the graph, a name that these rules would not give and an id that is none.
    rows, big = json.loads(kept), int.from_bytes(b"s3cr3t", "big")
    maker = next(number for number, action in enumerate(rows["actions"]) if "arguments" not in action and "environmentVariables" in action)
    for change, reason in ((lambda raw: raw["actions"][maker].update(mnemonic="s3cr3t s"), "unexpected producer"), (lambda raw: raw["targets"][0].update(label="s3cr3t"), None),
                           (lambda raw: raw["actions"][maker].update(environmentVariables=secret), "is another one"),
                           *((lambda raw, label=label: raw["pathFragments"][-1].update(label=label), None) for label in ("..", ".", "s3cr3t s")),
                           *((lambda raw, key=key: raw[key[0]][-1].update({key[1]: big}), None) for key in (("actions", "targetId"), ("artifacts", "pathFragmentId"), ("pathFragments", "parentId"), ("targets", "id")))):
        raw = json.loads(kept)
        change(raw)
        try:
            found = guard.reduced(raw, code, kept=True)[0]
        except guard.Refused as refusal:
            if reason and reason not in str(refusal) or "s3cr3t" in str(refusal):
                raise
        else:
            if reason or found == json.dumps(raw, separators=(",", ":"), sort_keys=True):
                raise AssertionError(f"not refused, and not seen as another graph: {reason}")
    # An id that is one everywhere, but could say something.
    for number in (big ** 9, -1, True):
        raw = json.loads(kept)
        old = raw["targets"][0]["id"]
        raw["targets"][0]["id"] = number
        for action in raw["actions"]:
            action["targetId"] = number if action["targetId"] == old else action["targetId"]
        refused(raw, "an id that is no number", kept=True)
    # Whatever nothing refers to stays out of what is kept, and shows in a graph that was.
    extra = {"targets": {"id": 10 ** 9, "label": "//s3cr3t:s3cr3t"}, "pathFragments": {"id": 10 ** 9, "label": "s3cr3t"}, "artifacts": {"id": 10 ** 9, "pathFragmentId": rows["pathFragments"][0]["id"]},
             "depSetOfFiles": {"id": 10 ** 9, "directArtifactIds": [10 ** 8]}, "actions": {"targetId": rows["targets"][0]["id"], "mnemonic": "S3cr3t", "outputIds": [10 ** 9]}}
    for part, row in extra.items():
        for source, given in ((text, {}), (kept, {"kept": True})):
            raw = json.loads(source)
            if part == "actions":
                raw["artifacts"].append({"id": 10 ** 9, "pathFragmentId": 10 ** 9})
                raw["pathFragments"].append({"id": 10 ** 9, "label": "s3cr3t"})
            raw[part].append(row)
            try:
                found = guard.reduced(raw, code, **given)[0]
            except AssertionError as refusal:
                if "s3cr3t" in str(refusal):
                    raise
                continue
            if found != kept or given and found == json.dumps(raw, separators=(",", ":"), sort_keys=True):
                raise AssertionError(f"something that nothing refers to is kept: {part}")
    # A step of the tests writes exactly its files. A name of one more would be kept, and nobody compares it.
    owners = {row["id"]: row["label"] for row in json.loads(text)["targets"]}
    for source, given in ((text, {}), (kept, {"kept": True})):
        for number, action in enumerate(json.loads(source)["actions"]):
            if owners[action["targetId"]] not in guard.TESTS or action["mnemonic"] not in ("TestRunner", "FileWrite", "RepoMappingManifest", "SymlinkTree", "SourceSymlinkManifest", "RunfilesTree"):
                continue
            for change in ("one more", "another name"):
                raw = json.loads(source)
                if change == "one more":
                    raw["pathFragments"].append({"id": 10 ** 9, "label": "elsewhere"})
                    raw["artifacts"].append({"id": 10 ** 9, "pathFragmentId": 10 ** 9})
                    raw["actions"][number]["outputIds"].append(10 ** 9)
                else:
                    place = next(row for row in raw["artifacts"] if row["id"] == action["outputIds"][-1])["pathFragmentId"]
                    next(row for row in raw["pathFragments"] if row["id"] == place)["label"] = "elsewhere"
                refused(raw, "that the rules do not have", **given) if change == "one more" else refused_anyhow(raw, given)
    # No step that is there can be another one, or have back what was left out.
    for number, action in enumerate(rows["actions"]):
        changes = [lambda raw: raw["actions"][number].update(mnemonic="Other"), lambda raw: raw["actions"][number].update(actionKey="s3cr3t")]
        if "arguments" not in action:
            changes.append(lambda raw: raw["actions"][number].update(arguments=["s3cr3t"]))
        for change in changes:
            raw = json.loads(kept)
            change(raw)
            try:
                found = guard.reduced(raw, code, kept=True)[0]
            except AssertionError:
                continue
            if found == json.dumps(raw, separators=(",", ":"), sort_keys=True):
                raise AssertionError(f"a kept step may be another one: {action['mnemonic']}")
    never_repeated(text, kept, code)
    for change in (lambda raw: raw["artifacts"][0].update(isTreeArtifact=True), lambda raw: raw.update(configuration=[])):
        raw = json.loads(kept)
        change(raw)
        refused(raw, None, kept=True)
    whole = [action for action in rows["actions"] if "arguments" in action]
    print(f"what is kept of the graph has the commands of {len(whole)} of its {len(rows['actions'])} actions, all compared whole, and nothing else can be added to it")


# In a variable, because a traceback shows the lines of this file.
SECRET = "s3cr3t"


def never_repeated(text, kept, code):
    """A secret in the place of any text, name of a field or number of a graph, and behind it, is refused or not seen. No refusal
    repeats it, whichever check or error of Python's comes first, and none has an error behind it that does."""
    def places(item, trail=()):
        """The way to every value of one row, and to every name of a field, which ends in None."""
        for key, value in item.items() if isinstance(item, dict) else enumerate(item) if isinstance(item, list) else ():
            yield (*trail, key)
            if isinstance(item, dict):
                yield (*trail, key, None)
            yield from places(value, (*trail, key))

    def put(row, trail, secret):
        *above, last = trail[:-1] if trail[-1] is None else trail
        for key in above:
            row = row[key]
        if trail[-1] is None:
            row[secret] = row.pop(last)
        else:
            row[last] = row[last] + secret if isinstance(row[last], str) and secret[0] == " " else secret

    # One row of each shape is enough: of the actions one for each kind, with and without a command.
    graphs_of, tries = [(json.loads(text), {}), (json.loads(kept), {"kept": True})], []
    for number, (whole, _) in enumerate(graphs_of):
        rows = {}
        for part, held in whole.items():
            for at, row in enumerate(held):
                rows.setdefault((part, row.get("mnemonic"), tuple(sorted(row))), at)
        for (part, *_), at in rows.items():
            shapes = {}
            for trail in places(whole[part][at]):
                shapes.setdefault(tuple(key if isinstance(key, str) or key is None else 0 for key in trail), trail)
            for trail in shapes.values():
                value = whole[part][at]
                for key in trail[:-1] if trail[-1] is None else trail:
                    value = value[key]
                tries += [(number, part, at, trail, secret) for secret in ((SECRET, " " + SECRET, "@" + SECRET) if isinstance(value, str) and trail[-1] is not None else (SECRET,))]

    def outcome(number):
        """Whether it was refused, or what is wrong."""
        source, part, at, trail, secret = tries[number]
        whole, given = graphs_of[source]
        old = whole[part][at]
        whole[part][at] = json.loads(json.dumps(old))
        put(whole[part][at], trail, secret)
        try:
            return f"a secret is kept: {part} {trail}" if SECRET in guard.reduced(whole, code, **given)[0] else False
        except guard.Refused as refusal:
            repeats = SECRET in "".join(traceback.format_exception(refusal)) or refusal.__context__ or refusal.__cause__
            return f"a refusal repeats a secret: {part} {trail}" if repeats else True
        finally:
            whole[part][at] = old

    global OUTCOME
    OUTCOME = outcome
    with multiprocessing.get_context("fork").Pool() as pool:
        found = pool.map(ask, range(len(tries)), chunksize=8)
    wrong = [answer for answer in found if isinstance(answer, str)]
    if wrong or not all(any(answer is True for answer, one in zip(found, tries) if one[0] == number) for number in (0, 1)):
        raise AssertionError("\n".join([f"{len(wrong)} of {len(tries)} secrets are repeated or kept", *wrong[:20]]))
    print(f"a secret in {len(tries)} places of the graph and of what is kept of it: {sum(found)} refusals, and none repeats it")


def ask(number):
    """What the control of this number shows, in a process of its own."""
    return OUTCOME(number)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        graph_controls(Path(sys.argv[1]).read_text(encoding="utf-8"))
    else:
        unittest.main()
