"""Finite controls for `check_stream_graph.py` and for how `check_stream_frame_proofs.py` reads a run.

Without arguments: what a refused build and a test run print, each accepted as
it is and refused with one thing altered. With an action graph: the same for
the graph, which hosted CI makes. Every refusal must have its own reason.
"""
import importlib.util
import json
import multiprocessing
from pathlib import Path
import sys
import tempfile
import types
import unittest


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
          "skipped)\n\nUse --sandbox_debug to see verbose messages from the sandbox\n")
# Lines that no run without trouble prints, wherever Bazel's own lines stand.
STRANGE = ("java.lang.OutOfMemoryError: Java heap space", "rattle: cannot read src/lib.rt", "Aborting.", "TIMEOUT", "WARNING: build timed out",
           "rattle: assertion violated", "[1 / 2] SIGSEGV", "[1 / 2] fatal: unexpected failure", "INFO: something else", "WARNING: x")
PROGRESS = "[8 / 9] Checking the theorem of //:fang.tests; 53s disk-cache, processwrapper-sandbox\n"


def diagnostic(message=CONTRACT, path=gate.FRAME, line=LINE):
    return f"error: {message}\n  --> {path}:{line}:1\n   |\n{line} | fn plain(text: &[u8]) -> usize\n   | ^\n     goal returns\n\n"


def refused(production=None, tests=None, end=gate.END + "\n", footers=("found 1 error\n",) * 2):
    """What a refused build prints, with the output of either action replaced."""
    return ("INFO: Analyzed target //:fang (0 packages loaded, 0 targets configured).\n" + PROGRESS
            + FAILED.format("//:fang") + (diagnostic() if production is None else production) + footers[0] + PROGRESS
            + FAILED.format("//:fang.tests") + (diagnostic() if tests is None else tests) + footers[1]
            + "INFO: Found 1 target...\nTarget //:fang failed to build\nINFO: Elapsed time: 161.794s\n" + end)


def run(text, code=1):
    return types.SimpleNamespace(stdout=text, returncode=code)


class Refusals(unittest.TestCase):
    TEXT = "\n" * (LINE - 1) + "fn plain(text: &[u8]) -> usize\n"
    PROOFS = {gate.THEOREMS[0]: "pub first : Set\nfirst = refl\n\npub second : Set\nsecond = refl\n"}
    LEMMA = "list a lemma about the terms that it did not look into — `grind` found no proof."

    def contract(self, text, code=1):
        gate.require_contract(run(text, code), "control", "plain", self.TEXT)

    def lemmas(self, output, names=("first",), footer="found 1 error\n"):
        gate.require_lemmas(run(refused(output, output, footers=(footer, footer))), names, self.PROOFS)

    def test_the_contract_of_the_changed_function_in_both_actions(self):
        self.contract(refused())
        self.contract(refused(end=gate.END))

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
                ("with 1 at a place", refused(production=one + "error: no place\n", footers=("found 2 errors\n", "found 1 error\n")), 1),
                ("unexpected output", refused(footers=("", "found 1 error\n")), 1),
                ("repeated: found", refused(footers=("found 1 error\nfound 1 error\n", "found 1 error\n")), 1),
                ("repeated: error", refused(footers=("found 1 error\n" + one, "found 1 error\n")), 1),
                ("unexpected output", refused(production=one + "thread 'main' panicked at src/check.rs:1:1:\n"), 1),
                ("unexpected output", refused(production=one + "     thread 'main' panicked at src/check.rs:1:1:\n"), 1),
                *(("unexpected output", refused(production=one + line + "\n"), 1) for line in (
                    "  error: a second one", "  fatal runtime error: stack overflow", "     thread 'main' overflowed its stack",
                    "rattle: internal compiler error")),
                *(("unattributed", refused().replace("INFO: Found", line + "\nINFO: Found"), 1) for line in (
                    "INFO: fatal: unexpected failure", "INFO: From Linking: a crash", "INFO: one action failed", "rattle dumped core", *STRANGE,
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
        contracts = [gate.contract_of("plain", "")]
        good = head + start + one + count

        def trial(text, code=1, contracts=contracts):
            gate.require_refused(run(text, code), contracts, "plain")

        trial(good)
        trial(good + "\n")
        two = one + diagnostic(CONTRACT.replace("plain", "piece"))
        trial(head + start + two + "found 2 errors\n", contracts=[*contracts, gate.contract_of("piece", "")])
        cases = [("exit code 0", good, 0), ("exit code 37", good, 37), ("exit code -11", good, -11), ("exit code 101", good, 101),
                 ("started 0", head + one + count, 1), ("started 2", head + start + start + one + count, 1),
                 ("no end", head + start + one, 1), ("no end", head + start, 1), ("with 0 at a place", head + start + count, 1),
                 ("with 1 at a place", head + start + one + "found 2 errors\n", 1), ("with 2 at a place", head + start + one + one + "found 2 errors\n", 1),
                 ("with 1 at a place", head + start + one + "error: no place\n" + "found 2 errors\n", 1), ("more follows", good + count, 1),
                 ("more follows", good + one, 1), ("exactly the contracts", head + start + two + "found 2 errors\n", 1),
                 ("exactly the contracts", head + start + diagnostic(CONTRACT.replace("plain", "piece")) + count, 1)]
        for trouble in ("INFO: fatal: unexpected failure", "fatal: unexpected failure", "thread 'main' panicked at src/check.rs:1:1:",
                        "rattle: internal compiler error", "Segmentation fault (core dumped)", "ERROR: another action failed"):
            cases += [("trouble before", head + trouble + "\n" + start + one + count, 1), ("more follows", good + trouble + "\n", 1),
                      ("unexpected output", head + start + trouble + "\n" + one + count, 1), ("unexpected output", head + start + one + trouble + "\n" + count, 1)]
        cases += [("trouble before", head + trouble + "\n" + start + one + count, 1) for trouble in STRANGE]
        for reason, text, code in cases:
            with self.subTest(reason=reason, text=text[-300:]), self.assertRaisesRegex(AssertionError, reason):
                trial(text, code)
        with self.assertRaisesRegex(AssertionError, "exactly the contracts"):
            trial(good, contracts=[*contracts, gate.contract_of("piece", "")])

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
    PANIC = "panicked at src/a.rt:1:1:\nassertion `left == right` failed\n  left: 1\n right: 2\ntimeout: the monitored command dumped core\n"
    TAIL = ("INFO: Found 1 test target...\nTarget //:protocol_test up-to-date:\n  bazel-bin/protocol_test.sh\n"
            "INFO: Elapsed time: 5.1s, Critical Path: 4.0s\nINFO: 12 processes: 7 action cache hit, 6 internal, 11 processwrapper-sandbox.\n")
    PASSED = "INFO: Build completed successfully, 12 total actions\n//:protocol_test      PASSED in 5.3s\n\nExecuted 1 out of 1 test: 1 test passes.\n"
    FAILED = ("INFO: Build completed, 1 test FAILED, 12 total actions\n//:protocol_test      FAILED in 5.3s\n"
              "  /home/x/testlogs/protocol_test/test.log\n\nExecuted 1 out of 1 test: 1 fails locally.\n")
    BIG = ("There were tests whose specified size is too big. Use the --test_verbose_timeout_warnings command line option to see "
           "which ones these are.\n")

    def report(self, failing=(), names=NAMES, passed=None, count=None, reason="panicked"):
        """What a whole run prints."""
        lines = "".join(f"{self.PANIC}FAILED  {name}: {reason}\n" if name in failing else f"ok      {name}\n" for name in names)
        return (self.BUILD + (self.TOLD if failing else "") + "INFO: From Testing //:protocol_test:\n"
                "==================== Test output for //:protocol_test:\n" + lines
                + f"{len(names) - len(failing) if passed is None else passed} passed, {len(failing) if count is None else count} failed\n"
                + "=" * 80 + "\n" + self.TAIL + (self.FAILED if failing else self.PASSED) + self.BIG + "\n")

    def test_the_whole_inventory(self):
        wanted, one, two = frozenset(self.NAMES), self.NAMES[1], self.NAMES[2]
        good, bad = self.report(), self.report([one])
        gate.require_passed_tests(run(good, 0), "control", wanted)
        gate.require_failed_tests(run(bad, 3), "control", (one,), wanted)
        gate.require_failed_tests(run(self.report([one, two]), 3), "control", (one, two), wanted)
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
        for failing, reason in (((), "panicked"), (self.NAMES[:1], "panicked"), (self.NAMES[:2], "panicked"), ((one,), "returned an error")):
            with self.subTest(failing=failing), self.assertRaisesRegex(AssertionError, "must fail"):
                gate.require_failed_tests(run(self.report(failing, reason=reason), 3 if failing else 0), "control", (one,), wanted)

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
                    gate.require_failed_tests(run(changed, code), "control", failing, wanted)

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
                            "INFO: From Linking: killed", self.TOLD.strip().replace("Exit 1", "Exit 2"), "rattle dumped core", *STRANGE):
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
        text = self.report([one])

        def refuse(reason, changed, code=3):
            self.assertNotEqual(changed, text)
            with self.subTest(reason=reason, changed=changed[-900:]), self.assertRaisesRegex(AssertionError, reason):
                gate.require_failed_tests(run(changed, code), "control", (one,), wanted)

        refuse("trouble before the report", text.replace(self.TOLD, ""))
        refuse("trouble before the report", text.replace(self.TOLD, self.TOLD * 2))
        refuse("belongs to no test", text.replace(self.PANIC, ""))
        refuse("belongs to no test", text.replace(self.PANIC, self.PANIC * 2))
        refuse("belongs to no test", text.replace(self.PANIC, self.PANIC + "one line more\n"))
        for trouble in ("fatal: unexpected failure", "INFO: fatal: unexpected failure", "error: x", "Segmentation fault", "rattle: internal compiler error"):
            refuse("belongs to no test", text.replace("  left: 1\n", trouble + "\n  left: 1\n"))
        refuse("belongs to no test", text.replace(self.PANIC, self.PANIC + "ok      fang::a\n"))
        refuse("does not end with its count", text.replace("2 passed, 1 failed\n", self.PANIC + "2 passed, 1 failed\n"))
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
                with self.assertRaisesRegex(AssertionError, "unexpected .*Extra"):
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
            made = edit.artifact(edit.path(product))
            for action in () if beside else edit.raw["actions"]:
                action["outputIds"] = [item for item in action["outputIds"] if int(item) != made]
            edit.raw["actions"].append({"targetId": edit.target(label), "mnemonic": mnemonic, "arguments": ["other"],
                                        "inputDepSetIds": [], "outputIds": [made]})
        return change

    def copied(output, product):
        """The step reads and names a file of the same kind that another action made, in place of its own."""
        def change(edit):
            made = edit.new(edit.path(f"external/evil+/{product.rsplit('/', 1)[-1]}"))
            edit.raw["actions"].append({"targetId": edit.target("@@evil+//:evil"), "mnemonic": guard.maker_of(product)[1],
                                        "arguments": ["evil"], "inputDepSetIds": [], "outputIds": [made]})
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
        edit.raw["actions"].append(dict(edit.action("protocol_test_harness.verdict"), outputIds=[edit.new(edit.path("other.verdict"))]))

    def foreign_verdict(edit):
        edit.raw["actions"].append({"targetId": edit.target("@@evil+//:evil"), "mnemonic": "RattleVerdict", "arguments": ["evil"],
                                    "inputDepSetIds": [], "outputIds": [edit.new(edit.path("external/evil+/other.verdict"))]})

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
                  (command, words(output, "evil")), ("the threads", words(output, "--threads", "1")),
                  ("the threads", word(output, "--threads", "--thread"))]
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
                  ("the environment", variables(output, lambda found: found[0].update(value="glibc.malloc.top_pad=1:x")))]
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
    for product in sorted({product["path"] for row in kept.values() for product in row["products"]} - set(bound)):
        label, mnemonic = guard.maker_of(product)
        # The second file of a step of Fang's is missed first at that step, which is bound as well.
        lost = "the files that make fang." if product.startswith("fang.") else "producer of " + product
        cases += [(lost, made_by(product, "@@evil+//:evil", mnemonic)), (lost, made_by(product, label, "FileWrite")),
                  ("producer of " + product, made_by(product, label, mnemonic, beside=True))]
    # The same omission in every step, and in the step that makes the checked logic: only the pinned list shows it.
    cases += [("the logic that", without_logic("RattleContracts", [
                  *(output for output, role in bound.items() if role.command not in guard.SECOND), *checked])),
              ("was made from", without_logic("RattleContracts", checked[:1])),
              ("was made from", unread(checked[1], f"{guard.RATTLE}/logic/contracts/src/Lib.antt"))]
    # Steps of Fang's that no verdict here rests on may not prove less either.
    for output in ("protocol_test_io_harness.tests.linked-theorem", "tests/exchange_loopback.contracts"):
        cases += [("is made with", words(output, *more)) for flag in (*guard.NARROWING, "--axiom", "--if-io-tests")
                  for more in ((flag,), (flag + "=x",))]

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


def ask(number):
    """What the control of this number shows, in a process of its own."""
    return OUTCOME(number)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        graph_controls(Path(sys.argv[1]).read_text(encoding="utf-8"))
    else:
        unittest.main()
