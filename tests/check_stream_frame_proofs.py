"""Hosted-only rejection controls for the response stream: size line, event pieces, latch and ending.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import argparse
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FRAME = "src/stream/frame.rt"
WRITER = "src/stream.rt"
SPEC = "specs/StreamFrame.antt"
INVARIANTS = "proofs/Invariants.antt"
THEOREMS = ("proofs/StreamFrame.antt",)
ANSWERS = "proofs/Lib.antt"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
METHODS = ("open", "is_shut", "close", "took", "ending")

# A step that offers nothing and stays where it is. It keeps what is still to come, so only the second contract of
# `piece` refuses it: every step brings the end nearer. `SHRINKS` is that contract's line.
STALL = ("piece", 'Part::Label => (b"data: ", Part::Text, rest)', 'Part::Label => (rest.split_at(0).0, Part::Label, rest)')
SHRINKS = "    ensures shrinks { specs.stream_frame.Shrinks part rest.now result.1 result.2.now }\n"

# The broad check: wrong production decisions, with the specification unchanged. The contract of the named function
# must reject each one in the checker's quick trial.
CASES = [
    ("digit", "if low < 10", "if low < 11"),
    ("digit", "b'a' + (low - 10)", "b'A' + (low - 10)"),
    ("size_line", "length == 0 || ", ""),
    ("size_line", "length > limit || ", ""),
    # A chunk of exactly the limit is refused.
    ("size_line", "length > limit", "length >= limit"),
    ("size_line", "length > 0xfffffff", "length > 0xffffffff"),
    ("size_line", "digit(length / 0x10), digit(length)", "digit(length), digit(length / 0x10)"),
    ("size_line", "length >= 0x10 { 5 }", "length > 0x10 { 5 }"),
    ("size_line", r"b'\r', b'\n'", r"b'\n', b'\r'"),

    ("event_size", r"if second == b'\n' { rest = more; }", ""),
    ("event_size", "left -= 7;", "left -= 1;"),
    ("event_size", "let mut left = limit - 8;", "let mut left = limit - 7;"),
    ("event_size", "if left < count { return None; }", ""),
    ("event_size", "if left < count", "if left <= count"),
    ("event_size", "if left < 7 { return None; }", ""),
    ("event_size", "if left < 7", "if left <= 7"),
    ("event_size", r"if first == b'\r' {", r"if first == b'\n' {"),
    ("event_size", "Some(limit - left)", "Some(left)"),

    ("plain", r"byte == b'\r' || byte == b'\n'", r"byte == b'\n'"),
    ("plain", "count += 1;", ""),

    ("piece", 'b"data: "', 'b"data:"'),
    STALL,
    ("piece", r"if second == b'\n' { return (line, Part::Break, more); }", ""),
    ("piece", r'Part::Break => (b"\n", Part::Label, rest)', r'Part::Break => (b"\r\n", Part::Label, rest)'),
    ("piece", r'Part::Break => (b"\n", Part::Label, rest)', r'Part::Break => (b"\n", Part::Text, rest)'),
    ("piece", r'Part::Last => (b"\n", Part::Tail, rest)', r'Part::Last => (b"\n", Part::Done, rest)'),
    ("piece", r'Part::Tail => (b"\n\r\n", Part::Done, rest)', r'Part::Tail => (b"\r\n", Part::Done, rest)'),
    ("piece", "return (line, Part::Last, tail);", "return (line, Part::Break, tail);"),

    ("open", "shut: false", "shut: true"),
    ("is_shut", "self.shut", "false"),
    ("close", "self.shut = true;", ""),
    ("took", "if self.shut { return None; }", ""),
    ("took", "let Some(count) = report else { self.shut = true; return None; };",
        "let Some(count) = report else { return None; };"),
    ("took", "count == 0 || ", ""),
    ("took", " || count > offered", ""),
    ("took", "{ self.shut = true; return None; }\n        Some(count)", "{ return None; }\n        Some(count)"),
    ("took", "\n        Some(count)", "\n        Some(offered)"),
    ("unsent", "bytes.split_at(count).1", "bytes.split_at(count).0"),
    ("unsent", "return bytes.split_at(0).0;", "return bytes;"),
    ("ending", "if is_head { return Ending::HeadOnly; }", ""),
    ("ending", "produced && !self.shut", "!self.shut"),
    ("ending", "produced && !self.shut", "produced"),
]

# Some of the wrong decisions above, each in a full build of its own. Both theorem actions must reject it at the
# contract of the named function, and nothing else may fail.
NAMED = (
    ("size line for an empty chunk", ("size_line", "length == 0 || ", "")),
    ("size line for a chunk over the limit", ("size_line", "length > limit || ", "")),
    ("chunk of exactly the limit refused", ("size_line", "length > limit", "length >= limit")),
    ("two digits of the size in the wrong places",
        ("size_line", "digit(length / 0x10), digit(length)", "digit(length), digit(length / 0x10)")),
    ("carriage return and line feed counted as two separators",
        ("event_size", r"if second == b'\n' { rest = more; }", "")),
    ("last line feed of the event not counted", ("event_size", "let mut left = limit - 8;", "let mut left = limit - 7;")),
    ("size of the event not held to the limit", ("event_size", "if left < count { return None; }", "")),
    ("event of exactly the limit refused", ("event_size", "if left < count", "if left <= count")),
    ("carriage return alone does not end a line", ("plain", r"byte == b'\r' || byte == b'\n'", r"byte == b'\n'")),
    ("carriage return and line feed offered as two separators",
        ("piece", r"if second == b'\n' { return (line, Part::Break, more); }", "")),
    ("carriage return offered in the event",
        ("piece", r'Part::Break => (b"\n", Part::Label, rest)', r'Part::Break => (b"\r\n", Part::Label, rest)')),
    ("line without its label", ("piece", r'Part::Break => (b"\n", Part::Label, rest)',
        r'Part::Break => (b"\n", Part::Text, rest)')),
    ("write goes on after the stream was shut", ("took", "if self.shut { return None; }", "")),
    ("report of no bytes goes on", ("took", "count == 0 || ", "")),
    ("report of more bytes than were offered goes on", ("took", " || count > offered", "")),
    ("step that offers nothing and stays in place", STALL),
    ("bytes that the socket took are offered again", ("unsent", "bytes.split_at(count).1", "bytes.split_at(count).0")),
    ("last chunk for a HEAD request", ("ending", "if is_head { return Ending::HeadOnly; }", "")),
    ("last chunk after the producer failed", ("ending", "produced && !self.shut", "!self.shut")),
    ("last chunk after the stream was shut", ("ending", "produced && !self.shut", "produced")),
)

# The same mistake in the code and in the specification, and in a loop invariant where one states the same number.
# The contracts agree with it, so only the named lemma can reject it. Each one is a full build of its own.
SHARED_CASES = [
    ("size_line_spells_the_size",
        [("size_line", "digit(length / 0x10), digit(length)", "digit(length), digit(length / 0x10)")],
        [("hex_digit (size / 16) ∷ hex_digit size ∷ 13", "hex_digit size ∷ hex_digit (size / 16) ∷ 13")]),
    ("size_line_has_no_leading_zero",
        [("size_line", "length >= 0x10 { 5 }", "length > 0x10 { 5 }")],
        [("(cond (leb 16 size) 5 6)", "(cond (ltb 16 size) 5 6)")]),
    ("event_size_is_the_length",
        [("event_size", "if limit < 8 { return None; }\n    let mut left = limit - 8;",
            "if limit < 7 { return None; }\n    let mut left = limit - 7;")],
        [("cond (ltb limit 8) None (spent limit (spend (limit - 8) false text))",
            "cond (ltb limit 7) None (spent limit (spend (limit - 7) false text))"),
         (INVARIANTS, "spend (now.limit - 8) false now.text.now", "spend (now.limit - 7) false now.text.now")]),
    ("lines_step",
        [("event_size", r"if second == b'\n' { rest = more; }", ""),
         ("piece", r"if second == b'\n' { return (line, Part::Break, more); }", "")],
        [("lines returned (byte ∷ rest) =\n    cond (eqb byte 13) (10 ∷ label ++ lines true rest)\n"
          "        (cond (eqb byte 10) (cond returned (lines false rest) (10 ∷ label ++ lines false rest))",
          "lines returned (byte ∷ rest) =\n    cond (eqb byte 13) (10 ∷ label ++ lines true rest)\n"
          "        (cond (eqb byte 10) (10 ∷ label ++ lines false rest)"),
         ("flow returned (byte ∷ rest) =\n    cond (eqb byte 13) (10 ∷ label ++ flow true rest)\n"
          "        (cond (eqb byte 10) (cond returned (flow false rest) (10 ∷ label ++ flow false rest))",
          "flow returned (byte ∷ rest) =\n    cond (eqb byte 13) (10 ∷ label ++ flow true rest)\n"
          "        (cond (eqb byte 10) (10 ∷ label ++ flow false rest)"),
         ("(cond (eqb byte 10) (cond returned 0 7) 1)", "(cond (eqb byte 10) 7 1)")]),
    ("shut_refuses",
        [("took", "if self.shut { return None; }", "")],
        [("cond (latch.shut || eqb count 0 || ltb offered count)", "cond (eqb count 0 || ltb offered count)")]),
    ("went_on_within",
        [("took", " || count > offered", "")],
        [("cond (latch.shut || eqb count 0 || ltb offered count)", "cond (latch.shut || eqb count 0)")]),
    ("taken_and_unsent",
        [("unsent", "bytes.split_at(count).1", "bytes.split_at(count).0")],
        [("from native.List use drop, length\n", "from native.List use drop, length, take\n"),
         ("cond (ltb (length bytes) count) [] (drop count bytes)", "cond (ltb (length bytes) count) [] (take count bytes)")]),
    # No code here: a bound on the pieces that is one larger everywhere still decreases with every piece, so the
    # contract of `piece` holds, but the steps that the lemma allows the loop are then one too few.
    ("loop_offers_the_event",
        [],
        [("weight Part.Label rest = 3 * length rest + 5", "weight Part.Label rest = 3 * length rest + 6"),
         ("weight Part.Text rest = 3 * length rest + 4", "weight Part.Text rest = 3 * length rest + 5"),
         ("weight Part.Break rest = 3 * length rest + 6", "weight Part.Break rest = 3 * length rest + 7")]),
    ("loop_ends_for_the_event",
        [],
        [("weight Part.Label rest = 3 * length rest + 5", "weight Part.Label rest = 3 * length rest + 6"),
         ("weight Part.Text rest = 3 * length rest + 4", "weight Part.Text rest = 3 * length rest + 5"),
         ("weight Part.Break rest = 3 * length rest + 6", "weight Part.Break rest = 3 * length rest + 7")]),
    ("head_gets_no_body",
        [("ending", "if is_head { return Ending::HeadOnly; }", "")],
        [("cond is_head Ending.HeadOnly (cond (produced && not latch.shut) Ending.Terminal Ending.Abandoned)",
            "cond (produced && not latch.shut) Ending.Terminal Ending.Abandoned")]),
    ("shut_never_ends_the_body",
        [("ending", "produced && !self.shut", "produced")],
        [("(cond (produced && not latch.shut) Ending.Terminal Ending.Abandoned)",
            "(cond produced Ending.Terminal Ending.Abandoned)")]),
]

EQUIVALENT = ("digit", "if low < 10", "if low <= 9")

# A mistake in the writer's own code, which no contract covers: the helpers are right and the writer uses them wrongly.
# It builds, the named wire test fails by a panic, and nothing outside the stream's own tests fails but the tests
# that the entry names, which must fail as well. The advance after a short write is not here: a blocking socket
# reports one only when its timeout or a signal ends the write, so no wire test sees it. It is `unsent` above.
SIZES = "fang::stream_tests::raw_units_carry_their_exact_size_line_up_to_the_limit"
EVENTS = "fang::stream_tests::each_event_is_one_chunk_of_data_fields_with_its_exact_size"
FITS = "fang::stream_tests::an_event_fits_exactly_or_offers_nothing"
LARGE = "fang::stream_tests::a_unit_larger_than_the_socket_buffers_arrives_whole_in_one_chunk"
ENDS = "fang::stream_tests::a_producer_error_after_a_whole_unit_leaves_the_body_unended"
HEAD = "fang::stream_tests::head_gets_the_head_of_a_stream_and_the_producer_does_not_run"
WIRE_TESTS = (SIZES, EVENTS, FITS, LARGE, ENDS, HEAD)
STREAM_TESTS = ("fang::stream_tests::", "fang::stream::")
# A server test that reads one event from the socket, byte for byte.
SERVER_EVENT = "fang::server::expanded_workers_keep_http_available_and_bound_stream_overload"
RUNTIME = (
    ("last chunk after a failed producer", ENDS, (),
        "        Ending::Abandoned => None,\n", '        Ending::Abandoned => writer.bytes(b"0\\r\\n\\r\\n").ok(),\n'),
    ("producer runs for a HEAD request", HEAD, (),
        "    let produced = if is_head { false } else {\n", "    let produced = if false { false } else {\n"),
    ("size line of an event from the length of its text", EVENTS, (SERVER_EVENT,),
        "        self.prefix(size)?;\n", "        self.prefix(data.len())?;\n"),
    ("line feed between two lines not offered", EVENTS, (),
        "            self.bytes(piece)?;\n", "            if !matches!(part, Part::Break) { self.bytes(piece)?; }\n"),
    ("size line without the limit", SIZES, (),
        "frame::size_line(length, self.limit)", "frame::size_line(length, usize::MAX)"),
    ("event that fits exactly refused", FITS, (),
        "frame::event_size(data, self.limit)", "frame::event_size(data, self.limit - 1)"),
)

FAILED_TEST = re.compile(r"^FAILED\s+(fang::\S+): (.*)$", re.MULTILINE)
SUMMARY = re.compile(r"^(\d+) passed, (\d+) failed$", re.MULTILINE)
BUILD_ERROR = re.compile(r"^(?:error(?:\[\w+\])?: |ERROR: ).*", re.MULTILINE)

ERROR = re.compile(r"^error: (.*)\n[ ]+--> (\S+?):(\d+):\d+$", re.MULTILINE)
ACTION = re.compile(
    r"Checking the theorem of (//:fang(?:\.tests)?) failed: .*"
    r"error executing RattleTheorem command \(from _library rule target \1\)")


def bazel(directory, command, *arguments):
    return subprocess.run(
        ["bazel", command, "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", *arguments],
        cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1800,
    )


def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    completed = bazel(directory, "build", *(["--keep_going"] if negative else []), "//:fang")
    print(completed.stdout, flush=True)
    return completed


def trial(directory):
    """The checker's quick run over the stream helpers alone. An error there is also one in the full build, but
    only the full build accepts code."""
    return bazel(directory, "run", "//:fang.dev", "--", "--only", "stream-frame")


def run_tests(directory):
    # A result from the cache would show an earlier run and not this one.
    completed = bazel(directory, "test", "--nocache_test_results", "--test_output=all", "//:protocol_test")
    print(completed.stdout, flush=True)
    return completed


def test_counts(run, name):
    """How many tests passed and failed, once the build succeeded and the runner reached its end."""
    counts = SUMMARY.findall(run.stdout)
    if len(counts) != 1:
        problem = BUILD_ERROR.search(run.stdout)
        raise AssertionError(f"no complete test run for {name}: {problem.group() if problem else 'no summary'}")
    return tuple(map(int, counts[0]))


def require_failed_test(run, name, test, others=()):
    """The mistake builds, every test runs, `test` and each of `others` fail by a panic, and no further test
    outside the stream's own fails."""
    passed, failed = test_counts(run, name)
    found = dict(FAILED_TEST.findall(run.stdout))
    if (run.returncode != 3 or not passed or failed != len(found)
            or not all(found.get(expected, "").startswith("panicked") for expected in (test, *others))
            or not all(other.startswith(STREAM_TESTS) or other in others for other in found)):
        raise AssertionError(f"{name} must fail {test}: exit code {run.returncode}, {failed} failed, {sorted(found)}")
    return sorted(found)


def require_passed_tests(run, name):
    """Every test passes, and each wire test that a planted mistake is judged by is among them."""
    passed, failed = test_counts(run, name)
    missing = [test for test in WIRE_TESTS
               if len(re.findall(rf"^ok\s+{re.escape(test)}$", run.stdout, re.MULTILINE)) != 1]
    if run.returncode != 0 or failed or missing or FAILED_TEST.search(run.stdout):
        raise AssertionError(f"{name} must pass every test: exit code {run.returncode}, {failed} failed, "
                             f"not seen to pass: {missing}")
    return passed


def replace_one(source, old, new, where):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique in {where}")
    return source.replace(old, new, 1)


def change(work, function, old, new):
    """Replace text within one function of the helpers, so that an anchor can't match in another."""
    path = work / FRAME
    text = path.read_bytes().decode("utf-8")
    parts = re.split(rf"(?m)^((?: {{4}})?(?:pub(?:\(\w+\))? )?fn {function}\b.*\n)", text)
    if len(parts) != 3:
        raise AssertionError(f"expected one function {function} in {FRAME}")
    end = "\n    }\n" if parts[1].startswith(" ") else "\n}\n"
    body, rest = parts[2].split(end, 1)
    changed = parts[0] + parts[1] + replace_one(body, old, new, function) + end + rest
    path.write_bytes(changed.encode("utf-8"))
    print(f"{function}: {old!r} -> {new!r}", flush=True)


def rounds():
    """The cases, with at most one for each function in a round. A function is checked against the contracts of
    those that it calls and not against their code, so mistakes in different functions don't hide each other."""
    waiting = {}
    for case in CASES:
        waiting.setdefault(case[0], []).append(case)
    for number in range(max(map(len, waiting.values()))):
        yield [cases[number] for cases in waiting.values() if number < len(cases)]


def enclosing(text, line):
    """The lemma or answer that holds a line of a proof file."""
    heads = re.findall(r"^(?:abbrev )?(?:pub )?([^\s:{]+)(?: \{\w+\})? :(?=\s|$)",
                       "\n".join(text.splitlines()[:line]), re.MULTILINE)
    return heads[-1] if heads else None


def require_rejection(run, name, accepted):
    """Both theorem actions reject, and every diagnostic is one that `accepted` takes.

    `accepted` gets the message, path and line of a diagnostic and says
    whether it is the targeted rejection. The diagnostics of each action are
    returned under its owner.
    """
    errors = ERROR.findall(run.stdout)
    if (run.returncode != 1 or not errors or len(errors) != len(re.findall(r"^error: ", run.stdout, re.MULTILINE))
            or not all(accepted(message, path, int(line)) for message, path, line in errors)):
        raise AssertionError(f"no targeted proof rejection for {name}")

    # Attribute a matching diagnostic to each actual theorem action. An
    # unrelated Bazel error, a compiler crash or a failure confined to the
    # generated test crate cannot stand in for the shared library rejection.
    action_errors = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    owners = {}
    for index, error in enumerate(action_errors):
        if error.group() == "ERROR: Build did NOT complete successfully":
            continue
        owner = ACTION.search(error.group())
        end = action_errors[index + 1].start() if index + 1 < len(action_errors) else len(run.stdout)
        found = ERROR.findall(run.stdout[error.end():end])
        if not owner or not found or not all(accepted(message, path, int(line)) for message, path, line in found):
            raise AssertionError(f"unattributed theorem/action rejection for {name}")
        owners.setdefault(owner.group(1), []).extend(found)
    if set(owners) != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")
    return owners


def goal(function):
    """The checker's name for the contract of a function. Some are methods of `Latch`."""
    return f"stream-frame-impl-Latch-{function}" if function in METHODS else f"stream-frame-{function}"


def contract_of(function, answers):
    """The contract of one function rejects, or a step of an answer written for that contract."""
    name = goal(function)
    message = f"`{name}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        if path == ANSWERS:
            return (enclosing(answers, line) or "").startswith(name + "-")
        return found == message and path == FRAME
    return accepted


def refused(run, contracts):
    """Whether each of these contracts refused the code in the quick trial, and nothing else did."""
    errors = [(message, path, int(line)) for message, path, line in ERROR.findall(run.stdout)]
    return (run.returncode != 0 and len(errors) == len(re.findall(r"^error: ", run.stdout, re.MULTILINE))
            and all(any(accepted(*error) for accepted in contracts) for error in errors)
            and all(any(accepted(*error) for error in errors) for accepted in contracts))


def in_theorems(found, path, line):
    return path in THEOREMS


def require_lemma(run, lemma, proofs):
    """Only lemmas of the proof files reject, and `lemma` is one of them in each theorem action."""
    rejecting = set()
    for owner, errors in require_rejection(run, lemma, in_theorems).items():
        lemmas = {str(enclosing(proofs[path], int(line))) for _, path, line in errors}
        if lemma not in lemmas:
            raise AssertionError(f"{lemma} did not reject in {owner}: {sorted(lemmas)}")
        rejecting |= lemmas
    return ", ".join(sorted(rejecting))


def main(part=None):
    """Both parts, or only the controls of the checked helpers or of the writer. Hosted runs do these side by side."""
    missing = [description for description, case in NAMED if case not in CASES]
    if missing:
        raise AssertionError(f"named controls that the broad check does not have: {missing}")
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-stream-frame-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")

        def read(name):
            return (work / name).read_bytes().decode("utf-8")

        originals = {name: read(name) for name in (FRAME, SPEC, INVARIANTS, WRITER)}
        proofs = {name: read(name) for name in THEOREMS}
        answers = read(ANSWERS)

        def restore():
            for name, text in originals.items():
                (work / name).write_bytes(text.encode("utf-8"))

        def check_helpers():
            run = trial(work)
            if run.returncode != 0:
                print(run.stdout, flush=True)
                raise AssertionError("the quick trial rejects the unchanged helpers")
            for cases in rounds():
                for case in cases:
                    change(work, *case)
                functions = ", ".join(case[0] for case in cases)
                run = trial(work)
                if not refused(run, [contract_of(function, answers) for function, _, _ in cases]):
                    print(run.stdout, flush=True)
                    raise AssertionError(f"not rejected by exactly the contracts of {functions}")
                print(f"quick trial: each contract rejects its own mistake: {functions}", flush=True)
                restore()

            change(work, *EQUIVALENT)
            if build(work).returncode != 0:
                raise AssertionError("equivalent helper did not prove")
            passed = require_passed_tests(run_tests(work), "equivalent helper")
            print(f"equivalent helper accepted, and passes all {passed} tests", flush=True)
            restore()

            # Only the second contract of `piece` refuses a step that stays in place: without it the same step proves.
            change(work, *STALL)
            (work / FRAME).write_bytes(replace_one(read(FRAME), SHRINKS, "", FRAME).encode("utf-8"))
            run = trial(work)
            if run.returncode != 0:
                print(run.stdout, flush=True)
                raise AssertionError("a step in place is rejected without the contract that every step shrinks")
            print("without its second contract, piece is accepted with a step in place", flush=True)
            restore()

            for description, (function, old, new) in NAMED:
                print(f"full build: {description}", flush=True)
                change(work, function, old, new)
                require_rejection(build(work, negative=True), description, contract_of(function, answers))
                print(f"both production and test theorem reject {function} at its contract: {description}",
                      flush=True)
                restore()

            for lemma, code, specified in SHARED_CASES:
                print(f"full build: {lemma}, with the specification changed alike", flush=True)
                for case in code:
                    change(work, *case)
                for *where, old, new in specified:
                    name = where[0] if where else SPEC
                    (work / name).write_bytes(replace_one(read(name), old, new, name).encode("utf-8"))
                rejecting = require_lemma(build(work, negative=True), lemma, proofs)
                print(f"the contracts accept it; both production and test theorem reject it in {rejecting}",
                      flush=True)
                restore()

            if build(work).returncode != 0:
                raise AssertionError("restored original helpers did not prove")
            print(f"restored original helpers accepted; rejected {len(CASES)} defects in the quick trial, and "
                  f"{len(NAMED)} named and {len(SHARED_CASES)} shared defects in the full build", flush=True)

        def check_writer():
            for name, test, others, old, new in RUNTIME:
                print(f"tests: {name}", flush=True)
                (work / WRITER).write_bytes(replace_one(originals[WRITER], old, new, WRITER).encode("utf-8"))
                failing = require_failed_test(run_tests(work), name, test, others)
                print(f"it builds, and the wire tests catch it: {name}: {', '.join(failing)}", flush=True)
                restore()

            passed = require_passed_tests(run_tests(work), "restored original writer")
            print(f"restored original writer passes all {passed} tests; rejected {len(RUNTIME)} defects of the writer "
                  "by wire test", flush=True)

        try:
            if part != "writer":
                check_helpers()
            if part != "helpers":
                check_writer()
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", choices=("helpers", "writer"), help="only this part (default: both)")
    main(parser.parse_args().part)
