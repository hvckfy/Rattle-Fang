"""Finite controls for `check_stream_graph.py` and for how `check_stream_frame_proofs.py` reads a run.

Without arguments: what a refused build and a test run print, each accepted as
it is and refused with one thing altered. With an action graph: the same for
the graph, which hosted CI makes. Every refusal must have its own reason.
"""
import importlib.util
import json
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
                    "  error: x", "rattle: internal compiler error", "rattle: compiler crashed", "  thread 'main' overflowed")),
                *(("nothing after", refused(end=gate.END + "\n" + line + "\n"), 1) for line in ("  error: x", "rattle: compiler crashed")),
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

    def report(self, failing=(), names=NAMES, passed=None, count=None, reason="panicked at src/a.rt:1:1: no"):
        lines = "".join(f"FAILED  {name}: {reason}\n" if name in failing else f"ok      {name}\n" for name in names)
        return ("INFO: From Testing //:protocol_test:\n==================== Test output for //:protocol_test:\n" + lines
                + f"{len(names) - len(failing) if passed is None else passed} passed, {len(failing) if count is None else count} failed\n"
                + "=" * 80 + "\n//:protocol_test\n")

    def test_the_whole_inventory(self):
        wanted, one = frozenset(self.NAMES), self.NAMES[1]
        gate.require_passed_tests(run(self.report(), 0), "control", wanted)
        gate.require_failed_tests(run(self.report([one]), 3), "control", (one,), wanted)
        for reason, text, code in (
                ("missing \\['fang::stream_tests::c'\\]", self.report(names=self.NAMES[:2]), 0),
                ("unknown \\['fang::d'\\]", self.report(names=(*self.NAMES, "fang::d")), 0),
                ("1 repeated", self.report(names=(*self.NAMES, one)), 0),
                ("do not fit", self.report(passed=2), 0), ("do not fit", self.report(count=1), 0), ("do not fit", self.report(), 3),
                ("do not fit", self.report([one]), 0), ("must pass every", self.report([one]), 3),
                ("no single", self.report() * 2, 0), ("no single", self.report().replace("3 passed, 0 failed\n", ""), 0),
                ("no single", "ok      fang::a\n" + self.report(), 0), ("no single", "ERROR: Build failed\n", 1)):
            with self.subTest(reason=reason), self.assertRaisesRegex(AssertionError, reason):
                gate.require_passed_tests(run(text, code), "control", wanted)
        for failing, reason in (((), "panicked"), (self.NAMES[:1], "panicked"), (self.NAMES[:2], "panicked"), ((one,), "returned an error")):
            with self.subTest(failing=failing), self.assertRaisesRegex(AssertionError, "must fail"):
                gate.require_failed_tests(run(self.report(failing, reason=reason), 3 if failing else 0), "control", (one,), wanted)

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
    """Alter one thing at a time in a graph that the guard accepts."""
    code, linked = guard.sources_of(guard.ROOT), "fang.tests.linked-theorem"
    steps = [step.output for step in guard.STEPS]

    def read(output, path):
        return lambda edit: edit.inputs(output).append(edit.new(path))

    def read_product(output, product):
        return lambda edit: edit.inputs(output).append(edit.artifact(edit.path(product)))

    def unread(output, path):
        return lambda edit: edit.inputs(output).remove(edit.artifact(path))

    def words(output, *more):
        return lambda edit: edit.arguments(output).extend(edit.path(word[1:]) if word[0] == "=" else word for word in more)

    def word(output, old, new=None):
        def change(edit):
            arguments = edit.arguments(output)
            place = arguments.index(old)
            arguments[place:place + 1] = [] if new is None else [new]
        return change

    def side_file(product, instead):
        """Another action makes this side file, instead of the one that makes the contracts or beside it."""
        def change(edit):
            side = edit.artifact(edit.path(product))
            for action in edit.raw["actions"] if instead else ():
                action["outputIds"] = [item for item in action["outputIds"] if int(item) != side]
            edit.raw["actions"].append({"targetId": edit.target("//:fang.tests"), "mnemonic": "RattleContracts",
                                        "arguments": ["rattle"], "inputDepSetIds": [], "outputIds": [side]})
        return change

    def both(*changes):
        return lambda edit: [change(edit) for change in changes]

    def another_verdict(edit):
        edit.raw["actions"].append(dict(edit.action("protocol_test_harness.verdict"), outputIds=[edit.new(edit.path("other.verdict"))]))

    def foreign(output, mnemonic="Genrule"):
        """An action of another repository makes something, and this step reads it if an output is given."""
        def change(edit):
            made = edit.new(edit.path("external/evil+/other.verdict"))
            edit.raw["actions"].append({"targetId": edit.target("@@evil+//:evil"), "mnemonic": mnemonic,
                                        "arguments": ["evil"], "inputDepSetIds": [], "outputIds": [made]})
            if output:
                edit.inputs(output).append(made)
        return change

    def of_another_target(output):
        """The same step for another target."""
        return lambda edit: edit.action(output).update(targetId=edit.target("//:fang.tests"))

    def values(output, change):
        """Change the values of --if-io-tests in a command."""
        def alter(edit):
            arguments = edit.arguments(output)
            change(arguments, arguments.index("--if-io-tests"))
        return alter

    extra = "proofs/Extra.antt"
    cases = [("the verdicts", foreign(None, "RattleVerdict"))]
    for output in guard.IO_STEPS:
        cases += [("the values of --if-io-tests", values(output, lambda words, at: words.__setitem__(at + 1, words[at + 1] + "x"))),
                  ("the values of --if-io-tests", values(output, lambda words, at: words.__delitem__(slice(at, at + 2)))),
                  ("the values of --if-io-tests", words(output, "--if-io-tests", "=fang.rti")),
                  ("how often", words(output, "--if-io-tests=x")), ("is made with", words(output, "--axiom", "x")),
                  ("the steps with --if-io-tests", values(output, lambda words, at: words.__setitem__(slice(None), [
                      word for place, word in enumerate(words) if "--if-io-tests" not in (word, words[place - 1])]))),
                  ("unexpected producer" if output.endswith(".verdict") else "is made with", of_another_target(output))]
    for output in steps:
        cases += [("the sources", read(output, extra)), ("the sources", read(output, "src/extra.rt")),
                  ("the sources", read(output, "specs/Extra.antt")), ("selects", words(output, "--antt", f"Extra.antt={extra}")),
                  ("the sources", both(read(output, extra), words(output, "--antt", f"Extra.antt={extra}"))),
                  ("reads of Fang", read_product(output, "tests/exchange_loopback.contracts")),
                  ("the sources", read(output, "external/evil+/proofs/Extra.antt")), ("the sources", read(output, "external/rattle+more/Extra.antt")),
                  ("another repository", foreign(output)), ("is made with", words(output, "--if-io-tests", "x")),
                  ("products of Fang", words(output, "=" + output)), ("products of Fang", words(output, "=fang.rti"))]
        cases += [("the sources", unread(output, path)) for path in guard.CALLERS]
    for output in ("fang.tests.theorem", linked, "fang.theorem"):
        cases += [("the sources", unread(output, path)) for path in guard.PROOFS]
        cases += [("selects", word(output, f"{path.split('/')[1]}={path}", f"{path.split('/')[1]}=proofs/Other.antt")) for path in guard.PROOFS]
        cases += [("selects", words(output, "--antt", "Lib.antt=proofs/Lib.antt"))]
    for output in ("fang.tests.contracts", "fang.contracts", "fang.tests.theorem"):
        cases += [("the sources", unread(output, path)) for path in guard.SPECS]
    cases += [
        ("selects", word("fang.tests.theorem", "--spec", "--antt")),
        ("the sources", read(linked, "specs/Lib.antt")),
        ("reads of Fang", read_product(linked, "fang.contracts")), ("reads of Fang", read_product("fang.theorem", "fang.tests.contracts")),
        ("reads of Fang", read_product("fang.tests.theorem", "fang.tests.contracts")),
        *((reason, side_file(crate + ending, instead)) for crate in ("fang.tests.contracts", "fang.contracts")
          for ending in guard.READ_BESIDE for reason, instead in (("the files that make", True), ("competing producer", False))),
        ("neither its crate's", words(linked, "--contracts", "bazel-out/k8-fastbuild/bin/external/rattle+/rattle")),
        ("takes contracts twice", lambda edit: edit.arguments("fang.theorem").extend(
            ["--contracts", next(value for value in edit.arguments("fang.theorem") if value.endswith("std.contracts"))])),
        ("the verdicts", another_verdict),
        ("unexpected producer", graphs.owner("fang.theorem", "//:other")),
    ]
    for output, owner, taken in guard.VERDICTS:
        cases += [("--no-fallback once", word(output, "--no-fallback")), ("--no-fallback once", words(output, "--no-fallback")),
                  ("is made with", words(output, "--axiom", "x")), ("is made with", words(output, "--fallback")),
                  ("takes of Fang", read_product(output, "fang.theorem")), ("does not name", words(output, "=" + taken))]
        cases += [("is made with", words(output, "--if-io-tests", "x"))] if output not in guard.IO_STEPS else []
    cases += [("is made with", words(output, "--unproved-module", "stream")) for output in (*steps, "fang.typing")]
    guard.check(json.loads(text), code)
    for reason, change in cases:
        edit = graphs.Edit(text)
        change(edit)
        try:
            guard.check(edit.raw, code)
        except AssertionError as refusal:
            if reason not in str(refusal):
                raise AssertionError(f"refused for another reason than {reason!r}: {refusal}") from refusal
        else:
            raise AssertionError(f"an altered graph is accepted: {reason}")
    guard.check(json.loads(text), code)
    print(f"the graph is accepted before and after; {len(cases)} altered graphs are refused, each for its own reason")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        graph_controls(Path(sys.argv[1]).read_text(encoding="utf-8"))
    else:
        unittest.main()
