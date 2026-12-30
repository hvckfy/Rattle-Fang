"""Hosted-only rejection controls for the response stream: size line, event pieces, latch and ending.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.

Where the code must be accepted, the programs that ran are tied to their
verdicts: the action graph of that very snapshot passes `check_stream_graph.py`,
and each published program on disk has the bytes of the verdict that the graph
copies it from. `--published RECORD` does the same for the checkout itself.
With `--keep DIRECTORY` each of them leaves there its verdicts, its programs and
its action graph, reduced to the steps that `check_stream_graph.py` compares
whole and the makers of what they read. `--replay DIRECTORY` runs that checker
again on those graphs and compares the files again, on any machine with this
checkout. With `RATTLE_WORKSPACE` it also needs the compiler as the job built it. It runs no test and repeats no other check of the job. What it can't see
are files and records that were all replaced alike: the log of the job has the
SHA-256 of each program, and GitHub that of the whole artifact.
"""
import argparse
import collections
import hashlib
import importlib.util
import io
import json
import lzma
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile

_SPEC = importlib.util.spec_from_file_location("check_stream_graph", Path(__file__).with_name("check_stream_graph.py"))
guard = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(guard)

ROOT = Path(__file__).resolve().parents[1]
FRAME = "src/stream/frame.rt"
WRITER = "src/stream.rt"
SPEC = "specs/StreamFrame.antt"
INVARIANTS = "proofs/Invariants.antt"
THEOREMS = ("proofs/StreamFrame.antt",)
ANSWERS = "proofs/Lib.antt"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs", "tests")
# This names the commit of the compiler and the options of the checkout's own run.
WORKFLOW = ".github/workflows/stream-frame.yml"
# With one of these beside them, Bazel would read the same files in another way. The repository has none at its root.
UNKNOWN = (".bazelrc", ".bazelignore", ".bazeliskrc", "tools/bazel", "BUILD", "REPO.bazel", "WORKSPACE", "WORKSPACE.bazel", "WORKSPACE.bzlmod")
# The sources of the compiler's repository that a build of Fang can read: the rules, the logic, and the library that is built into
# each program. What is built there is in the graph by its own path.
COMPILER = ("BUILD.bazel", "MODULE.bazel", "antt", "bazel", "library", "logic")
# With a cache Bazel leaves a file that only another step reads out of the output folder. These are kept: each verdict of
# the two tests, and the program that is published from it.
DOWNLOAD = "--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness|protocol_test_io_harness|tests/exchange_loopback)([.]verdict)?$"
# The graph that `check_stream_graph.py` binds, as the workflow asks for it.
QUERY = ("--output=jsonproto", "--include_commandline=true", "--include_artifacts=true", "--include_param_files=true",
         "deps(//:protocol_test) union deps(//tests:exchange_loopback_test)")
# The runs whose code must be accepted, by the job that has them: the checkout's own, and those of the snapshot. Each keeps
# its evidence in a folder of this name.
CHECKOUT, SAME = "checkout", "equivalent helper"
KEPT_RUNS = {"helpers": (CHECKOUT, SAME, "restored original helpers"), "writer": ("original writer", "restored original writer")}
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
# The contracts agree with it, so only the named lemma can reject it, with the lemmas after it, which rest on the same
# definition. Both theorem actions must refuse in exactly these. Each one is a full build of its own.
SHARED_CASES = [
    ("size_line_spells_the_size", ("size_line_has_no_leading_zero",),
        [("size_line", "digit(length / 0x10), digit(length)", "digit(length), digit(length / 0x10)")],
        [("hex_digit (size / 16) ∷ hex_digit size ∷ 13", "hex_digit size ∷ hex_digit (size / 16) ∷ 13")]),
    ("size_line_has_no_leading_zero", ("size_line_spells_the_size",),
        [("size_line", "length >= 0x10 { 5 }", "length > 0x10 { 5 }")],
        [("(cond (leb 16 size) 5 6)", "(cond (ltb 16 size) 5 6)")]),
    ("event_size_is_the_length", (),
        [("event_size", "if limit < 8 { return None; }\n    let mut left = limit - 8;",
            "if limit < 7 { return None; }\n    let mut left = limit - 7;")],
        [("cond (ltb limit 8) None (spent limit (spend (limit - 8) false text))",
            "cond (ltb limit 7) None (spent limit (spend (limit - 7) false text))"),
         (INVARIANTS, "spend (now.limit - 8) false now.text.now", "spend (now.limit - 7) false now.text.now")]),
    ("lines_step", ("after_return",),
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
    ("shut_refuses", (),
        [("took", "if self.shut { return None; }", "")],
        [("cond (latch.shut || eqb count 0 || ltb offered count)", "cond (eqb count 0 || ltb offered count)")]),
    ("went_on_within", ("taken_and_unsent",),
        [("took", " || count > offered", "")],
        [("cond (latch.shut || eqb count 0 || ltb offered count)", "cond (latch.shut || eqb count 0)")]),
    ("taken_and_unsent", (),
        [("unsent", "bytes.split_at(count).1", "bytes.split_at(count).0")],
        [("from native.List use drop, length\n", "from native.List use drop, length, take\n"),
         ("cond (ltb (length bytes) count) [] (drop count bytes)", "cond (ltb (length bytes) count) [] (take count bytes)")]),
    # No code here: a bound on the pieces that is one larger everywhere still decreases with every piece, so the
    # contract of `piece` holds, but the steps that the lemma allows the loop are then one too few.
    ("loop_offers_the_event", ("loop_ends_for_the_event",),
        [],
        [("weight Part.Label rest = 3 * length rest + 5", "weight Part.Label rest = 3 * length rest + 6"),
         ("weight Part.Text rest = 3 * length rest + 4", "weight Part.Text rest = 3 * length rest + 5"),
         ("weight Part.Break rest = 3 * length rest + 6", "weight Part.Break rest = 3 * length rest + 7")]),
    ("loop_ends_for_the_event", ("loop_offers_the_event",),
        [],
        [("weight Part.Label rest = 3 * length rest + 5", "weight Part.Label rest = 3 * length rest + 6"),
         ("weight Part.Text rest = 3 * length rest + 4", "weight Part.Text rest = 3 * length rest + 5"),
         ("weight Part.Break rest = 3 * length rest + 6", "weight Part.Break rest = 3 * length rest + 7")]),
    ("head_gets_no_body", (),
        [("ending", "if is_head { return Ending::HeadOnly; }", "")],
        [("cond is_head Ending.HeadOnly (cond (produced && not latch.shut) Ending.Terminal Ending.Abandoned)",
            "cond (produced && not latch.shut) Ending.Terminal Ending.Abandoned")]),
    ("shut_never_ends_the_body", (),
        [("ending", "produced && !self.shut", "produced")],
        [("(cond (produced && not latch.shut) Ending.Terminal Ending.Abandoned)",
            "(cond produced Ending.Terminal Ending.Abandoned)")]),
]

EQUIVALENT = ("digit", "if low < 10", "if low <= 9")

# A mistake in the writer's own code, which no contract covers: the helpers are right and the writer uses them wrongly.
# It builds, every declared test runs, and exactly the listed ones fail, each by a panic: first the test that is about
# this decision, then the others that see the same wrong bytes. Each is listed with the statement that panics, which its
# file has once. `SERVER_EVENT` is the only one outside the stream's own tests; it reads one event byte for byte. The
# advance after a short write is not here: short successful counts were not deterministically exercised through a real
# socket. It is `unsent` above.
Panic = collections.namedtuple("Panic", "test path statement")
STREAM_TESTS = "src/stream_tests.rt"
SIZES = Panic("fang::stream_tests::raw_units_carry_their_exact_size_line_up_to_the_limit", STREAM_TESTS,
              'assert!(writer.write(b"0123456789abcdefg").is_err())')
EVENTS = Panic("fang::stream_tests::each_event_is_one_chunk_of_data_fields_with_its_exact_size", STREAM_TESTS,
               "assert_eq!(after_head(&wire), expected.as_slice())")
FITS = Panic("fang::stream_tests::an_event_fits_exactly_or_offers_nothing", STREAM_TESTS,
             r'assert_eq!(after_head(&wire), b"f\r\ndata: \ndata: \n\n\r\na\r\ndata: ab\n\n\r\n0\r\n\r\n")')
LARGE = Panic("fang::stream_tests::a_four_mebibyte_unit_arrives_whole_in_one_chunk", STREAM_TESTS,
              r'assert_eq!(rest, b"\r\nd\r\ndata: after\n\n\r\n0\r\n\r\n")')
ENDS = Panic("fang::stream_tests::a_producer_error_after_a_whole_unit_leaves_the_body_unended", STREAM_TESTS,
             r'assert_eq!(after_head(&wire), b"5\r\nwhole\r\n9\r\ndata: x\n\n\r\n")')
HEAD = Panic("fang::stream_tests::head_gets_the_head_of_a_stream_and_the_producer_does_not_run", STREAM_TESTS,
             'panic!("the producer ran for HEAD")')
TERMINAL = Panic("fang::stream_tests::terminal_streams_frame_only_complete_admitted_units", STREAM_TESTS, "assert_eq!(wire, expected)")
UNREFUSED = TERMINAL._replace(statement='assert!(writer.write(b"123456789").is_err())')
NEVER_RUN = Panic("fang::stream_tests::unsupported_suppressed_and_replaced_producers_never_run", STREAM_TESTS,
                  'panic!("suppressed producer ran")')
SERVER_EVENT = Panic("fang::server::expanded_workers_keep_http_available_and_bound_stream_overload", "src/server.rt",
                     "assert_eq!(head.as_slice(), expected)")
RUNTIME = (
    ("last chunk after a failed producer", (ENDS, TERMINAL),
        "        Ending::Abandoned => None,\n", '        Ending::Abandoned => writer.bytes(b"0\\r\\n\\r\\n").ok(),\n'),
    ("producer runs for a HEAD request", (HEAD, NEVER_RUN),
        "    let produced = if is_head { false } else {\n", "    let produced = if false { false } else {\n"),
    ("size line of an event from the length of its text", (EVENTS, FITS, LARGE, ENDS, TERMINAL, SERVER_EVENT),
        "        self.prefix(size)?;\n", "        self.prefix(data.len())?;\n"),
    ("line feed between two lines not offered", (EVENTS, FITS),
        "            self.bytes(piece)?;\n", "            if !matches!(part, Part::Break) { self.bytes(piece)?; }\n"),
    ("size line without the limit", (SIZES, UNREFUSED),
        "frame::size_line(length, self.limit)", "frame::size_line(length, usize::MAX)"),
    ("event that fits exactly refused", (FITS, TERMINAL),
        "frame::event_size(data, self.limit)", "frame::event_size(data, self.limit - 1)"),
)

# How Bazel counts what it ran.
RAN = r"(?:action cache hit|disk cache hit|remote cache hit|internal|local|worker|(?:processwrapper|linux|darwin)-sandbox)"
PROCESSES = rf"INFO: \d+ process(?:es)?(?:: \d+ {RAN}(?:, \d+ {RAN})*)?\."

# The runner prints one line for each test, and at the end how many passed and failed.
REPORT = re.compile(r"^=+ Test output for //:protocol_test:\n(.*?)^=+\n", re.MULTILINE | re.DOTALL)
RESULT = re.compile(r"(?:ok {6}(fang::\S+)|FAILED  (fang::\S+): panicked)")
SUMMARY = re.compile(r"(\d+) passed, (\d+) failed")
# Before a test that fails, the runner prints what its process wrote: a panic with its message, and how it ended.
PANICKED = "panicked at "
ENDED = "timeout: the monitored command dumped core"
# How the bytes of a response are shown by a comparison that fails: each from 0 to 255, as it is written and no other way.
BYTE = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9][0-9]|[0-9])"
BYTES = rf"\[(?:{BYTE}(?:, {BYTE})*)?\]"
# What Bazel prints after the report of a run, whole: nothing may stand between these lines or follow them. The target's
# result goes to standard output and the counts to standard error, so it stands after both counts or before them.
FOUND = (r"INFO: Found 1 test target\.\.\.\nTarget //:protocol_test up-to-date:\n  bazel-bin/protocol_test\.sh\n"
         r"INFO: Elapsed time: [\d.]+s, Critical Path: [\d.]+s\n")
TOO_BIG = (r"(?:There were tests whose specified size is too big\. Use the --test_verbose_timeout_warnings command line option "
           r"to see which ones these are\.\n)?")
BUILT = {True: PROCESSES + r"\nINFO: Build completed, 1 test FAILED, \d+ total actions?\n",
         False: PROCESSES + r"\nINFO: Build completed successfully, \d+ total actions?\n"}
TOLD = {True: r"//:protocol_test +FAILED in [\d.]+s\n  /\S+/testlogs/protocol_test/test\.log\n\nExecuted 1 out of 1 test: 1 fails locally\.\n" + TOO_BIG,
        False: r"//:protocol_test +PASSED in [\d.]+s\n\nExecuted 1 out of 1 test: 1 test passes\.\n" + TOO_BIG}
AFTER = {failed: re.compile(rf"{FOUND}(?:{BUILT[failed]}{TOLD[failed]}|{TOLD[failed]}{BUILT[failed]})\n?") for failed in (False, True)}
FAILED_TARGET = re.compile(r"FAIL: //:protocol_test \(Exit 1\) \(see /\S+/testlogs/protocol_test/test\.log\)")
BUILD_ERROR = re.compile(r"^(?:error(?:\[\w+\])?: |ERROR: ).*", re.MULTILINE)

# A diagnostic of the compiler: its message, the place, the line of the source there, and a mark below it. Notes follow,
# each indented, up to an empty line.
# Lines and columns count from one.
PLACE = re.compile(r" +--> (\S+?):([1-9][0-9]*):([1-9][0-9]*)")
BAR, EXCERPT, MARK = re.compile(r" +\|"), re.compile(r" *(\d+) \| ?(.*)"), re.compile(r" +\|( +)(\^+)")
NOTE = re.compile(r" {4,}\S.*")
ACTION = re.compile(
    r"ERROR: \S+/BUILD\.bazel:\d+:\d+: Checking the theorem of (//:fang(?:\.tests)?) failed: \(Exit 1\): rattle failed: "
    r"error executing RattleTheorem command \(from _library rule target \1\) .*")
OWNERS = ("//:fang", "//:fang.tests")
END = "ERROR: Build did NOT complete successfully"
FOOTER = re.compile(r"found (\d+) errors?")
HINT = "Use --sandbox_debug to see verbose messages from the sandbox and retain the sandbox build root for debugging"
# The compiler itself says when memory is short.
MEMORY = re.compile(r"antt: memory is short, so some of the \d+ jobs wait at times: \d+ MiB are left to take\. Under `ulimit -v` or "
                    r"`ulimit -d` each job's stack counts as 1 GiB")
# A line of Bazel's progress: how many actions and tests, then one action by the message of its kind and how it stands, or
# how many run.
TARGETS = r"\d+ targets?(?: and \d+ aspects?)?"
PROGRESS = re.compile(
    r"\[[\d,]+ / [\d,]+\] (?:\d+ / \d+ tests?; )?(?:no actions running|checking cached actions|\d+ actions?(?:, \d+)? running|(?:\[\w+\] )?"
    r"(?:Checking the [\w-]+ of|Running the [\w-]+ step of|Testing|RattlePublish|Action|BazelWorkspaceStatusAction|runfiles for|Checking the antt library|Copying|Creating symlink"
    r"|Creating (?:source manifest|runfiles tree)(?: for)?|Writing (?:file|script|repo mapping manifest for)|Executing genrule"
    r"|Symlink\w*|SolibSymlink) \S+(?: \[for tool\])?(?:; Downloading \S+(?:, [\d.]+ [KMG]?i?B(?: / [\d.]+ [KMG]?i?B)?)?)?"
    r"(?:; \d+s(?: [a-z]+(?:-[a-z]+)*(?:, [a-z]+(?:-[a-z]+)*)*)?)?(?: \.\.\. \(\d+ actions?(?:, \d+)? running\))?)")
# A word of trouble anywhere in a line that Bazel prints outside the output of an action or a test. Its count of actions
# that ran without a sandbox, "6 internal", is none.
BROKEN = re.compile(r"(?i)\b(?:fatal|errors?|fail(?:s|ed|ures?)?|panic(?:s|ked)?|thread '|crash(?:es|ed)?|killed|segmentation|"
                    r"traceback|stack overflow|out of memory|\w+error|signal \d+|sig[a-z]{3,4}|time(?:d )?out|terminated|abort\w*|internal (?:compiler )?error|dumped core)\b"
                    r"|^\s*found \d+ errors?|^\s*internal\b|overflowed its stack")
# Every kind of line that Bazel prints before a report or a trial and between the outputs of the actions. A line of any
# other kind refuses the run, and so does one with a word of trouble.
ORDINARY = re.compile(
    rf"\s*|{PROGRESS.pattern}|{MEMORY.pattern}|{PROCESSES}|Computing main repo mapping: (?:Fetching .*)?|Loading: (?:\d+ packages? loaded)?"
    rf"| {{4}}(?:currently loading: |Fetching ).*|Analyzing: (?:target \S+|\d+ targets) \(\d+ packages? loaded(?:, {TARGETS} configured)?\)"
    r"|Starting local Bazel server \([\d.]+\) and connecting to it\.\.\."
    rf"|INFO: (?:|Invocation ID: [\da-f-]{{36}}|Analyzed (?:target \S+|\d+ targets) \(\d+ packages? loaded, {TARGETS} configured\)\."
    r"|Found \d+ (?:test )?targets?\.\.\.|Elapsed time: [\d.]+s, Critical Path: [\d.]+s|Build completed successfully, \d+ total actions?"
    r"|From (?:Checking the [\w-]+ of|Running the [\w-]+ step of|Testing) \S+:)|Target \S+ up-to-date:|  bazel-bin/\S+")
# Two lines more in the summary of a build that proofs refused.
FAILED_BUILD = re.compile(r"Target //:fang failed to build|Use --verbose_failures to see the command lines of failed build steps\.")
# What Bazel prints right before it starts the quick trial, whose own output follows.
STARTED = "INFO: Running command line: bazel-bin/fang.dev <args omitted>"
# All that the quick trial prints when it accepts the code.
ACCEPTED = "fang passes its trial, given --only stream-frame. Only a build checks the rest, and gives a verdict."
# In a note of a diagnostic the compiler itself uses such words in these two phrases only.
PHRASES = re.compile(r"\bthe goal fails, where it asks for |\bIt did not look into ")
# Elsewhere in a note a word of trouble, of more kinds than above, refuses the run, and so does a note that starts as a
# message of its own. A part of a longer name is not such a word.
INNER = re.compile(r"(?i)(?<![\w.-])(?:fatal|\w*errors?|fail(?:s|ed|ures?|ing)?|panic\w*|crash\w*|killed|segfault|segmentation|traceback|overflow(?:ed)?"
                   r"|out of memory|\w*OutOfMemory\w*|signal|sig[a-z]{3,4}|time(?:d )?-?out|terminated|abort\w*|internal|dumped|\w*exception|unexpected"
                   r"|warning|did not|cannot|could not|unable)(?![\w.-]*\w)|(?:Error|Exception):|^\s*(?:info|debug|thread|rattle|antt|bazel|java)\b[^`]{0,3}[:']")
# How the checker says that a contract, or a step of a lemma, isn't proved. A lemma that doesn't parse, or that names
# something unknown, fails with another message, and that would show nothing about the mistake.
UNPROVED = re.compile(
    r"change the statement, or bring in a hypothesis that rules out the values shown — `.*`: the goal does not follow\."
    r"|list a lemma about the terms that it did not look into(?:, or the instance that you need, `.*`)? — `.*` found no proof\."
    r"|list a lemma about the terms that it did not look into, or the instance that you need, `.*`; to give `.*` a list "
    r"here, put the call in parentheses, `.*`"
    r"|(?:as printed|computed as far as they go), the two types differ only where one has `.*` \(expected\)(?:, right after "
    r"`.*`,)? and the other has `.*` \(found\)"
    r"|expected type `.*`, but this has type `.*`")


def bazel(directory, command, *arguments, errors=subprocess.STDOUT):
    return subprocess.run(
        ["bazel", command, "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", DOWNLOAD, *arguments],
        cwd=directory, stdout=subprocess.PIPE, stderr=errors, text=True, timeout=1800,
    )


def start(directory):
    """Let Bazel download and unpack itself on a new machine, which it reports, before any run whose output is judged."""
    release = subprocess.run(["bazel", "info", "release"], cwd=directory, stdout=subprocess.PIPE, text=True, timeout=600, check=True).stdout
    pinned = f"release {(directory / '.bazelversion').read_text().strip()}\n"
    if release != pinned:
        raise AssertionError(f"Bazel is {release!r} and not the pinned {pinned!r}")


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


def same_bytes(verdict, program, may_be_empty=False, runnable=True):
    """The program is a plain file with exactly the bytes of the verdict, and may be run. Returns their count and digest."""
    def opened(path, what):
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            raise AssertionError(f"{what} is missing or a link: {path.name}") from error
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise AssertionError(f"{what} is not a file: {path.name}")
        return os.fdopen(descriptor, "rb")

    def state(handle):
        now = os.fstat(handle.fileno())
        return now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns, now.st_mode

    with opened(verdict, "the verdict") as proved, opened(program, "the published program") as published:
        before, digest, size = (state(proved), state(published)), hashlib.sha256(), 0
        if runnable and not before[1][4] & stat.S_IXUSR:
            raise AssertionError(f"the published program can't be run: {program.name}")
        while True:
            left, right = proved.read(1 << 20), published.read(1 << 20)
            if left != right:
                raise AssertionError(f"the published program differs from its verdict: {program.name}")
            if not left:
                break
            digest.update(left)
            size += len(left)
        if before != (state(proved), state(published)):
            raise AssertionError(f"the published program changed while it was read: {program.name}")
        if not size and not may_be_empty:
            raise AssertionError(f"the published program is empty: {program.name}")
    return {"bytes": size, "sha256": digest.hexdigest()}


def programs_of(rows, tests):
    """The rows of these tests: exactly their programs, all in one folder of Bazel's, each tied to its own verdict. Returns the folder too."""
    kept = [row for row in rows if row["test"] in tests]
    wanted = sorted((test, program) for test in tests for program in guard.TESTS[test][0])
    folders = {row["program"].partition("/bin/")[0] + "/bin" for row in kept}
    if len(folders) != 1 or sorted((row["test"], row["program"].partition("/bin/")[2]) for row in kept) != wanted:
        raise AssertionError(f"the graph's record does not have exactly the programs of {sorted(tests)}")
    for row in kept:
        if row["verdict"] != row["program"] + ".verdict" or row["verdict_id"] == row["id"]:
            raise AssertionError(f"the graph's record does not tie {row['program']} to its own verdict")
    return kept, folders.pop()


def compared(row, directory, runnable=True):
    """The row with the size and digest of its program, which has the bytes of its verdict. Both are files below this folder."""
    # Fang has no tests with `io` clauses, and the pinned rules then leave the program for them as an empty file.
    beside = row["program"].endswith("/" + guard.IO_TARGET.rpartition(":")[2])
    return row | same_bytes(directory / row["verdict"], directory / row["program"], beside, runnable)


def require_published(directory, rows, tests):
    """The programs that these tests ran are their verdicts, byte for byte. The rows are what `check_stream_graph.py` bound
    in the graph of this very folder: the exact path and artifact of each verdict and of the program copied from it."""
    (kept, folder), found = programs_of(rows, tests), []
    if not os.path.samefile(directory / "bazel-bin", directory / folder):
        raise AssertionError("bazel-bin is another folder than that of the graph")
    for row in kept:
        found.append(compared(row, directory))
        print(f"{row['program']} (artifact {row['id']}), which {row['test']} runs, is byte for byte its verdict (artifact "
              f"{row['verdict_id']}): {found[-1]['bytes']} bytes, SHA-256 {found[-1]['sha256']}", flush=True)
    return found


def head():
    """The commit that is checked out, whose snapshot is judged."""
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, stdout=subprocess.PIPE, text=True, timeout=60, check=True).stdout.strip()


def committed():
    """What the runs are made from, as the checked-out commit has it: the content of each file by its path."""
    snapshot = subprocess.check_output(["git", "archive", "HEAD", "--", *INPUTS, WORKFLOW], cwd=ROOT, timeout=60)
    with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
        rows = [row for row in archive.getmembers() if not row.isdir()]
        if not all(row.isreg() for row in rows):
            raise AssertionError("the commit has something else than files among the sources of the runs")
        return {row.name: archive.extractfile(row).read() for row in rows}


def digest_of(files):
    """One digest over the path and content of these files."""
    return hashlib.sha256("".join(f"{hashlib.sha256(files[name]).hexdigest()}  {name}\n" for name in sorted(files)).encode("utf-8")).hexdigest()


def sources_digest(root, equivalent=False):
    """One digest over the path and content of every file that a run is made from. The folder must have exactly those of the
    commit, with the equivalent helper in the place of the original one if that is the run. A snapshot has no workflow; the
    commit's own counts for it."""
    files = committed()
    if equivalent:
        files[FRAME] = changed(files[FRAME].decode("utf-8"), *EQUIVALENT).encode("utf-8")
    odd = [name for name in UNKNOWN if os.path.lexists(root / name)]
    held = [path for name in INPUTS for path in (root / name, *(root / name).rglob("*")) if path.is_symlink() or not path.is_dir()]
    held += [root / WORKFLOW] if root == ROOT else []
    # Python leaves these beside a script that another one has read.
    held = {path.relative_to(root).as_posix(): path for path in held if not (path.parent.name == "__pycache__" and path.suffix == ".pyc")}
    wanted = {name for name in files if name != WORKFLOW or root == ROOT}
    odd += sorted(name for name in wanted if name not in held or held[name].is_symlink() or not held[name].is_file() or held[name].read_bytes() != files[name])
    if odd or set(held) - wanted:
        raise AssertionError(f"the run is not made from the files of the commit: {odd[:5]}, {len(set(held) - wanted)} more files")
    return digest_of(files)


def inside(root, path):
    """Where this really is, once every link on the way is followed. It must be in the module's folder of the compiler's repository, or
    in the folder `antt` beside it, to which the module's own `antt/lib` and `antt/port` lead. No file elsewhere is read or listed."""
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise AssertionError("the compiler's repository at hand lacks a file of this build, or has a link that leads nowhere") from None
    if not any(real.is_relative_to(folder) for folder in (root, root.parent / "antt")):
        raise AssertionError("a path in the compiler's repository leads out of it")
    return real


def files_below(root, path):
    """Every file here and below, also behind a link to a folder: the compiler's repository has its proof library that way."""
    real = inside(root, path)
    if real.is_dir():
        if path.is_symlink() and real in path.parent.resolve().joinpath("x").parents:
            raise AssertionError("a folder of the compiler's repository is a link to one that it is in")
        for inner in path.iterdir():
            yield from files_below(root, inner)
    elif real.is_file():
        yield path


def toolchain(graph):
    """How many files the compiler's repository has for a build, and one digest over the path and content of each: all of its sources
    for one, and what the steps of this graph read there. None where that repository is not at hand."""
    if "RATTLE_WORKSPACE" not in os.environ:
        return None
    root, found = Path(os.environ["RATTLE_WORKSPACE"]).resolve(strict=True), hashlib.sha256()
    paths = {path.relative_to(root).as_posix() for name in COMPILER if os.path.lexists(root / name) for path in files_below(root, root / name)}
    paths |= set(guard.toolchain_of(graph))
    # A name with a line break could stand for two lines of the list below.
    strange = sum(not path.isprintable() for path in paths)
    if strange:
        raise AssertionError(f"the compiler's repository at hand has names with a line break or another control character: {strange}")
    missing = sum(not os.path.lexists(root / path) or not inside(root, root / path).is_file() for path in (*paths, *COMPILER[:2]))
    if missing:
        raise AssertionError(f"the compiler's repository at hand lacks files of this build: {missing}")
    for path in sorted(paths):
        with open(inside(root, root / path), "rb") as handle:
            found.update(f"{hashlib.file_digest(handle, 'sha256').hexdigest()}  {path}\n".encode("utf-8"))
    return {"files": len(paths), "sha256": found.hexdigest()}


def tests_of(name):
    return sorted(guard.TESTS) if name == CHECKOUT else ["//:protocol_test"]


def written(record):
    return json.dumps(guard.shared.scrubbed(record), indent=1, sort_keys=True) + "\n"


def keep_run(kept, name, graph, rows, directory):
    """Keep what ties the programs of one run to their verdicts: the reduced graph, both files of each, and what the run was made
    from. `graph` is the text that Bazel printed. Only its digest stays, because it can have more than the checker knows."""
    text, bound = guard.reduced(json.loads(graph), guard.sources_of(directory))
    if [{key: value for key, value in row.items() if key not in ("bytes", "sha256")} for row in rows] != programs_of(bound["published"], tests_of(name))[0]:
        raise AssertionError(f"the graph of {name} is not the one that its programs were compared by")
    sources, compiler = sources_digest(directory, equivalent=name == SAME), toolchain(text)
    if compiler != toolchain(graph):
        raise AssertionError(f"the graph of {name} reads files of the compiler's repository that a replay would not know")
    folder = kept / name.replace(" ", "-")
    folder.mkdir(parents=True)
    (folder / "graph.json.xz").write_bytes(lzma.compress(text.encode("utf-8")))
    for row in rows:
        for path in (row["verdict"], row["program"]):
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(directory / path, folder / path)
    record = {"run": folder.name, "head": head(), "sources_sha256": sources, "toolchain": compiler, "printed_graph_sha256": hashlib.sha256(graph.encode("utf-8")).hexdigest(),
              "graph_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "programs": rows}
    (folder / "record.json").write_text(written(record), encoding="utf-8")


def unpacked(path):
    """The text of a kept graph: one archive, and nothing behind it."""
    reader = lzma.LZMADecompressor(lzma.FORMAT_XZ)
    text = reader.decompress(path.read_bytes(), max_length=200_000_000)
    if not reader.eof or reader.unused_data:
        raise AssertionError(f"{path.parent.name} has something behind its graph")
    return text.decode("utf-8")


def replay(kept):
    """Check what the runs of one job have kept, from its files alone: each graph again with the same checker, and both files of
    each program. Each run names itself and the digest of its sources, which must be those of this checkout, or for the
    equivalent helper those with it. The same sources must have given the same programs each time, and the equivalent helper
    another one. The digest of the graph that Bazel printed is taken as recorded: that graph is not kept. So is that of the
    compiler's files, unless its repository is at hand; it is the same for each run.

    This says that each verdict and the program published from it are the same bytes, and that the graph gives that program to
    the test. The small script that starts it, and the names under which the test finds its files, are not kept or checked."""
    names = {name.replace(" ", "-"): name for part in KEPT_RUNS.values() for name in part}
    found = {path.name for path in kept.iterdir()}
    if any(path.is_symlink() for path in kept.rglob("*")):
        raise AssertionError("a link stands among the kept runs")
    if found not in [{name.replace(" ", "-") for name in part} for part in KEPT_RUNS.values()]:
        raise AssertionError(f"these are not the kept runs of one job: {sorted(found & set(names))} and {len(found - set(names))} others")
    # This checkout has the files of its commit, also where the equivalent helper is put in the place of the original one.
    whole, programs, compilers = committed(), {}, []
    sources = [sources_digest(ROOT), digest_of(whole | {FRAME: changed(whole[FRAME].decode("utf-8"), *EQUIVALENT).encode("utf-8")})]
    for folder, name in names.items():
        if folder not in found:
            continue
        where = kept / folder
        graph = unpacked(where / "graph.json.xz")
        again, bound = guard.reduced(json.loads(graph), guard.sources_of(ROOT), kept=True)
        if again != graph:
            raise AssertionError(f"the graph of {name} has more than what is kept of one, or is written in another way")
        rows, _ = programs_of(bound["published"], tests_of(name))
        files = {"graph.json.xz", "record.json", *(row[file] for row in rows for file in ("verdict", "program"))}
        files |= {parent.as_posix() for file in files for parent in Path(file).parents if parent != Path(".")}
        held = {path.relative_to(where).as_posix() for path in where.rglob("*")}
        if held != files:
            raise AssertionError(f"{name} keeps other files than its graph names: {len(files - held)} are missing and {len(held - files)} are more")
        # An artifact that was downloaded has lost the right to run a file. The run itself has checked that.
        rows = [compared(row, where, runnable=False) for row in rows]
        text = (where / "record.json").read_bytes().decode("utf-8")
        printed, compiler = (json.loads(text).get(key) for key in ("printed_graph_sha256", "toolchain"))
        if type(printed) is not str or not re.fullmatch("[0-9a-f]{64}", printed):
            raise AssertionError(f"{name} does not say which graph Bazel printed")
        if type(compiler) is not dict or set(compiler) != {"files", "sha256"} or type(compiler["files"]) is not int or compiler["files"] <= 0 \
                or type(compiler["sha256"]) is not str or not re.fullmatch("[0-9a-f]{64}", compiler["sha256"]):
            raise AssertionError(f"{name} does not say which files of the compiler's repository it had")
        if toolchain(graph) not in (None, compiler):
            raise AssertionError(f"the compiler's repository at hand is not the one that {name} was built with")
        compilers.append(compiler)
        record = {"run": folder, "head": head(), "sources_sha256": sources[name == SAME], "toolchain": compiler, "printed_graph_sha256": printed,
                  "graph_sha256": hashlib.sha256(graph.encode("utf-8")).hexdigest(), "programs": rows}
        if text != written(record):
            raise AssertionError(f"the record of {name} does not follow from the files that it keeps, at this commit")
        programs[name] = {row["program"]: row["sha256"] for row in rows if row["test"] == "//:protocol_test"}
        print(f"{name}: its graph is accepted again, and {', '.join(row['program'].rpartition('/')[2] + ' ' + row['sha256'] for row in rows)}", flush=True)
    if any(compiler != compilers[0] for compiler in compilers):
        raise AssertionError("the runs of one job had other files of the compiler's repository")
    print("the compiler's files " + ("are those of the repository at hand" if "RATTLE_WORKSPACE" in os.environ else "are taken as recorded") + f": {compilers[0]['files']} with SHA-256 {compilers[0]['sha256']}", flush=True)
    other = programs.pop(SAME, None)
    first, *others = programs.values()
    if any(found != first for found in others):
        raise AssertionError("the same sources gave different programs")
    if other == first:
        raise AssertionError("the equivalent helper gave the program of the unchanged one, so it was not built")


def require_proved_programs(directory, name, kept=None):
    """What the tests of this folder have just run is what its proofs were checked for: its own action graph is bound as a
    whole, and the programs on disk are the verdicts of that graph. `kept` is where the evidence stays."""
    # The same options as the run before it, so that the graph is the one that it built from.
    asked = bazel(directory, "aquery", "--nocache_test_results", *QUERY, errors=subprocess.PIPE)
    if asked.returncode != 0:
        raise AssertionError(f"no action graph for {name}: {asked.stderr[-2000:]}")
    print(f"{name}: SHA-256 of its action graph: {hashlib.sha256(asked.stdout.encode('utf-8')).hexdigest()}", flush=True)
    rows = guard.check(json.loads(asked.stdout), guard.sources_of(directory))["published"]
    found = require_published(directory, rows, ["//:protocol_test"])
    if kept:
        keep_run(kept, name, asked.stdout, found, directory)
    return found


def declared_tests(work):
    """The full name of every test that the sources declare, whatever a runner says."""
    found = []
    for path in sorted((work / "src").rglob("*.rt")):
        place = path.relative_to(work / "src").with_suffix("").parts
        module, inner, waiting = ["fang", *(() if place == ("lib",) else place)], [], False
        for line in path.read_text(encoding="utf-8").splitlines():
            opened = re.match(r"(?:pub(?:\(\w+\))? )?mod (\w+) \{$", line)
            function = re.match(r"\s*(?:pub(?:\(\w+\))? )?fn (\w+)", line)
            if opened:
                inner = [opened[1]]
            elif line == "}":
                inner = []
            elif line.strip() == "#[test]":
                waiting = True
            elif waiting and function:
                found.append("::".join([*module, *inner, function[1]]))
                waiting = False
    if not found or len(set(found)) != len(found):
        raise AssertionError("the sources declare no tests, or two of one name")
    return frozenset(found)


def printed(panic, read):
    """All that the process of a test prints when this statement panics: where it is, its message, and how it ended."""
    text = read(panic.path)
    if text.count(panic.statement) != 1:
        raise AssertionError(f"{panic.path} does not have this statement once: {panic.statement}")
    before = text[:text.index(panic.statement)]
    place = f"{PANICKED}{panic.path}:{before.count(chr(10)) + 1}:{len(before) - before.rfind(chr(10))}:"
    kind, _, given = panic.statement.removesuffix(")").partition("(")
    # Two sides that are printed alike would not have failed.
    message = {"assert_eq!": rf"assertion `left == right` failed\n  left: (?P<left>{BYTES})\n right: (?!(?P=left)\n){BYTES}",
               "assert!": re.escape(f"assertion failed: {given}"), "panic!": re.escape(given.strip('"'))}[kind]
    return re.compile(f"{re.escape(place)}\n{message}\n{re.escape(ENDED)}")


def failing_tests(run, name, inventory):
    """The tests that failed, with all that the process of each printed: a panic, and nothing before or after it. The run
    reached its end and ran exactly the tests of the inventory.

    The output is read whole: the build with Bazel's ordinary lines only, one report
    of the runner, and Bazel's summary of this one target. In the report each
    line is a test's result, belongs to the one panic of the failed test that
    it comes before, or is the runner's count, which is the last.
    """
    reports = list(REPORT.finditer(run.stdout))
    if len(reports) != 1:
        problem = BUILD_ERROR.search(run.stdout)
        raise AssertionError(f"no single complete test run for {name}: {problem.group() if problem else 'no summary'}")
    *lines, last = reports[0][1].splitlines() or [""]
    count, results, panics, panic = SUMMARY.fullmatch(last), [], {}, None
    for line in lines:
        result = RESULT.fullmatch(line)
        if result and (panic is None if result[1] else panic and panic[-1] == ENDED):
            results.append(result.groups())
            if panic:
                panics[result[2]] = "\n".join(panic)
            panic = None
        elif panic is None and line.startswith(PANICKED):
            panic = [line]
        elif panic and panic[-1] != ENDED and not result and not SUMMARY.fullmatch(line) and not line.startswith(PANICKED):
            panic.append(line)
        else:
            raise AssertionError(f"{name}: a line of the report that belongs to no test: {line}")
    if count is None or panic:
        raise AssertionError(f"no single complete test run for {name}: its report does not end with its count: {last}")
    names = [passed or failed for passed, failed in results]
    if len(set(names)) != len(names) or set(names) != inventory:
        raise AssertionError(f"{name} did not run each declared test once: missing {sorted(inventory - set(names))}, "
                             f"unknown {sorted(set(names) - inventory)}, {len(names) - len(set(names))} repeated")
    failing = panics
    if count.groups() != (str(len(names) - len(failing)), str(len(failing))) or run.returncode != (3 if failing else 0):
        raise AssertionError(f"{name}: exit code {run.returncode} and the count {last!r} do not fit its results")
    before = run.stdout[:reports[0].start()].splitlines()
    told = [line for line in before if FAILED_TARGET.fullmatch(line)]
    trouble = unusual(line for line in before if line not in told)
    if trouble or len(told) != (1 if failing else 0):
        raise AssertionError(f"{name}: trouble before the report: {trouble or told}")
    if not AFTER[bool(failing)].fullmatch(run.stdout[reports[0].end():]):
        raise AssertionError(f"{name}: more than Bazel's summary follows the report: {run.stdout[reports[0].end():][:2000]}")
    return failing


def require_failed_tests(run, name, expected, inventory, read):
    """The mistake builds, every test runs, and exactly the expected ones fail, each by the panic of its own statement."""
    failing = failing_tests(run, name, inventory)
    wanted = {panic.test: panic for panic in expected}
    if failing.keys() != wanted.keys():
        raise AssertionError(f"{name} must fail {sorted(wanted)}, and failed {sorted(failing)}")
    for test, panic in wanted.items():
        if not printed(panic, read).fullmatch(failing[test]):
            raise AssertionError(f"{name}: {test} must fail at {panic.statement!r}, and prints {failing[test][:2000]}")


def require_passed_tests(run, name, inventory):
    """Every declared test runs and passes."""
    failing = failing_tests(run, name, inventory)
    if failing:
        raise AssertionError(f"{name} must pass every test, and failed {sorted(failing)}")


def replace_one(source, old, new, where):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique in {where}")
    return source.replace(old, new, 1)


def change(work, function, old, new):
    """Replace text within one function of the helpers, so that an anchor can't match in another."""
    path = work / FRAME
    path.write_bytes(changed(path.read_bytes().decode("utf-8"), function, old, new).encode("utf-8"))
    print(f"{function}: {old!r} -> {new!r}", flush=True)


def changed(text, function, old, new):
    parts = re.split(rf"(?m)^((?: {{4}})?(?:pub(?:\(\w+\))? )?fn {function}\b.*\n)", text)
    if len(parts) != 3:
        raise AssertionError(f"expected one function {function} in {FRAME}")
    end = "\n    }\n" if parts[1].startswith(" ") else "\n}\n"
    body, rest = parts[2].split(end, 1)
    return parts[0] + parts[1] + replace_one(body, old, new, function) + end + rest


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


def unusual(lines):
    """The lines that Bazel does not print in a run without trouble."""
    return [line for line in lines if not ORDINARY.fullmatch(line) or BROKEN.search(line)]


def diagnostics(lines, whose, wrong, read):
    """The refusals that a theorem action or the quick trial prints: [(message, path, line)] and how many lines they
    take. No two are alike, each shows the line of the source at its place, and the compiler's count of them ends them."""
    def place_of(shown):
        """The place of a diagnostic, if these four lines are what the compiler prints there."""
        found = [pattern.fullmatch(line) for pattern, line in zip((PLACE, BAR, EXCERPT, MARK), shown)]
        if len(found) != 4 or not all(found):
            return None
        path, line, column = found[0][1], int(found[0][2]), int(found[0][3])
        try:
            source = read(path).splitlines()[line - 1]
        except (IndexError, KeyError, OSError):
            return None
        # A contract is refused where its function is declared: at the first character of the line, with one mark right below.
        first = len(source) - len(source.lstrip()) + 1
        if path == FRAME and (column, found[3][1], found[3][2]) != (first, " " * first, "^"):
            return None
        return (path, line) if found[2].groups() == (str(line), source) else None

    errors, number = [], 0
    while number < len(lines):
        line = lines[number]
        counted = FOOTER.fullmatch(line)
        if counted:
            if not errors or len(errors) != int(counted[1]) or len(set(errors)) != len(errors):
                raise wrong(f"{whose} reports {line}, with {len(errors)} at a place in a source")
            return errors, number + 1
        number += 1
        if line.startswith("error: "):
            place = place_of(lines[number:number + 4])
            if not place:
                raise wrong(f"{whose} reports an error without its place in a source: {line}")
            errors.append((line.removeprefix("error: "), *place))
            number += 4
            while number < len(lines) and NOTE.fullmatch(lines[number]) and not INNER.search(PHRASES.sub("", lines[number])):
                number += 1
            if number < len(lines) and lines[number].strip():
                raise wrong(f"unexpected output of {whose}: {lines[number]}")
        elif line.strip() and line != HINT and not MEMORY.fullmatch(line) and (not PROGRESS.fullmatch(line) or BROKEN.search(line)):
            raise wrong(f"unexpected output of {whose}: {line}")
    raise wrong("the output has no end")


def refusals(run, name, read):
    """The diagnostics of each theorem action in a build that proofs refused: {owner: [(message, path, line)]}.

    The output is read whole. Each of the two actions fails once, with exit
    code 1. Its diagnostics follow, no two alike, and then its count of them,
    which must be right. The build fails once, at the end. Any other error, a
    crash, or a diagnostic outside an action's own output refuses the run.
    `read` gives the text of a source as the build had it.
    """
    def wrong(what):
        return AssertionError(f"no targeted proof rejection for {name}: {what}")

    lines, found, number = run.stdout.splitlines(), {}, 0
    if run.returncode != 1:
        raise wrong(f"exit code {run.returncode}")
    while number < len(lines):
        line, number = lines[number], number + 1
        failed = ACTION.fullmatch(line)
        if failed and failed[1] not in found:
            found[failed[1]], taken = diagnostics(lines[number:], failed[1], wrong, read)
            number += taken
        elif line == END:
            if sorted(found) != sorted(OWNERS) or any(rest.strip() for rest in lines[number:]):
                raise wrong(f"both production and test theorem must reject it, and nothing after them: {sorted(found)}")
            return found
        elif not FAILED_BUILD.fullmatch(line) and unusual([line]):
            raise wrong(f"unattributed or repeated: {line}")
    raise wrong("the output has no end")


def require_contract(run, name, function, read):
    """Both theorem actions reject the changed function at its contract, and nothing else in either."""
    expected = [(f"`{goal(function)}` has goals that its tactic doesn't prove", FRAME, declared_at(function, read(FRAME)))]
    for owner, errors in refusals(run, name, read).items():
        if errors != expected:
            raise AssertionError(f"{name}: {owner} must reject {expected}, and rejects {errors}")


def goal(function):
    """The checker's name for the contract of a function. Some are methods of `Latch`."""
    return f"stream-frame-impl-Latch-{function}" if function in METHODS else f"stream-frame-{function}"


def declared_at(function, text):
    """The line on which the checked module declares a function."""
    found = [number for number, line in enumerate(text.splitlines(), 1)
             if re.match(rf" *(?:pub(?:\(\w+\))? )?fn {function}\b", line)]
    if len(found) != 1:
        raise AssertionError(f"expected one function {function} in {FRAME}")
    return found[0]


def contract_of(function, read):
    """The contract of one function rejects, at the line that declares it, or a step of an answer written for that contract.
    `read` gives the text of a source as the trial had it."""
    name, answers, declared = goal(function), read(ANSWERS), declared_at(function, read(FRAME))
    message = f"`{name}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        if path == ANSWERS:
            return bool(UNPROVED.fullmatch(found)) and (enclosing(answers, line) or "").startswith(name + "-")
        return (found, path, line) == (message, FRAME, declared)
    return accepted


def output_of_trial(run, code, wrong):
    """What the quick trial itself printed. Bazel started it once, after nothing but its ordinary lines, and it ended with
    this exit code."""
    lines = run.stdout.splitlines()
    if run.returncode != code or lines.count(STARTED) != 1:
        raise wrong(f"exit code {run.returncode}, started {lines.count(STARTED)} times")
    start = lines.index(STARTED)
    trouble = unusual(lines[:start])
    if trouble:
        raise wrong(f"trouble before the trial: {trouble}")
    return lines[start + 1:]


def require_accepted(run, name):
    """The quick trial ran and accepted the code: it says so in its one line, and prints nothing else."""
    def wrong(what):
        return AssertionError(f"the quick trial does not accept {name}: {what}")

    said = [line for line in output_of_trial(run, 0, wrong) if line.strip() and not MEMORY.fullmatch(line)]
    if said != [ACCEPTED]:
        raise wrong(f"it prints {said[:20]}")


def require_refused(run, contracts, name, read):
    """Each of these contracts refused the code in the quick trial, and nothing else did. The trial ends with exit code 1
    and its count of errors."""
    def wrong(what):
        return AssertionError(f"not rejected by exactly the contracts of {name}: {what}")

    lines = output_of_trial(run, 1, wrong)
    errors, taken = diagnostics(lines, "the trial", wrong, read)
    if any(line.strip() for line in lines[taken:]):
        raise wrong(f"more follows the trial's count of errors: {lines[taken:][:20]}")
    if not (all(any(accepted(*error) for accepted in contracts) for error in errors)
            and all(any(accepted(*error) for error in errors) for accepted in contracts)):
        raise wrong(f"{errors}")


def require_lemmas(run, lemmas, read):
    """In both theorem actions these lemmas of the proof files reject, no other, and each because it isn't proved."""
    for owner, errors in refusals(run, lemmas[0], read).items():
        other = [message for message, path, _ in errors if path not in THEOREMS or not UNPROVED.fullmatch(message)]
        rejecting = {str(enclosing(read(path), line)) for _, path, line in errors if path in THEOREMS}
        if other or rejecting != set(lemmas):
            raise AssertionError(f"{owner} must reject {sorted(lemmas)}, and rejects {sorted(rejecting)}, {other}")


def main(part=None, kept=None):
    """Both parts, or only the controls of the checked helpers or of the writer. Hosted runs do these side by side. `kept` is a
    folder for the evidence of the runs that must be accepted."""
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
        inventory = declared_tests(work)
        unknown = {panic.test for _, panics, _, _ in RUNTIME for panic in panics} - inventory
        if unknown:
            raise AssertionError(f"a mistake of the writer is judged by tests that do not exist: {sorted(unknown)}")
        listed = "".join(f"{test}\n" for test in sorted(inventory))
        print(f"the sources declare {len(inventory)} tests; SHA-256 of their sorted names, one on a line: "
              f"{hashlib.sha256(listed.encode('utf-8')).hexdigest()}", flush=True)

        def restore():
            for name, text in originals.items():
                (work / name).write_bytes(text.encode("utf-8"))

        def check_helpers():
            run = trial(work)
            print(run.stdout, flush=True)
            require_accepted(run, "the unchanged helpers")
            for cases in rounds():
                for case in cases:
                    change(work, *case)
                functions = ", ".join(case[0] for case in cases)
                run = trial(work)
                print(run.stdout, flush=True)
                require_refused(run, [contract_of(function, read) for function, _, _ in cases], functions, read)
                print(f"quick trial: each contract rejects its own mistake: {functions}", flush=True)
                restore()

            change(work, *EQUIVALENT)
            if build(work).returncode != 0:
                raise AssertionError("equivalent helper did not prove")
            require_passed_tests(run_tests(work), "equivalent helper", inventory)
            require_proved_programs(work, "equivalent helper", kept)
            print(f"equivalent helper accepted, and passes all {len(inventory)} tests", flush=True)
            restore()

            # Only the second contract of `piece` refuses a step that stays in place: without it the same step proves.
            change(work, *STALL)
            (work / FRAME).write_bytes(replace_one(read(FRAME), SHRINKS, "", FRAME).encode("utf-8"))
            run = trial(work)
            print(run.stdout, flush=True)
            require_accepted(run, "a step in place without the contract that every step shrinks")
            print("without its second contract, piece is accepted with a step in place", flush=True)
            restore()

            for description, (function, old, new) in NAMED:
                print(f"full build: {description}", flush=True)
                change(work, function, old, new)
                require_contract(build(work, negative=True), description, function, read)
                print(f"both production and test theorem reject {function} at its contract: {description}",
                      flush=True)
                restore()

            for lemma, others, code, specified in SHARED_CASES:
                print(f"full build: {lemma}, with the specification changed alike", flush=True)
                for case in code:
                    change(work, *case)
                for *where, old, new in specified:
                    name = where[0] if where else SPEC
                    (work / name).write_bytes(replace_one(read(name), old, new, name).encode("utf-8"))
                require_lemmas(build(work, negative=True), (lemma, *others), read)
                print("the contracts accept it; both production and test theorem reject it in exactly "
                      + ", ".join((lemma, *others)), flush=True)
                restore()

            if build(work).returncode != 0:
                raise AssertionError("restored original helpers did not prove")
            require_passed_tests(run_tests(work), "restored original helpers", inventory)
            require_proved_programs(work, "restored original helpers", kept)
            print(f"restored original helpers accepted, and pass all {len(inventory)} tests; rejected {len(CASES)} "
                  f"defects in the quick trial, and {len(NAMED)} named and {len(SHARED_CASES)} shared defects in the "
                  "full build", flush=True)

        def check_writer():
            require_passed_tests(run_tests(work), "original writer", inventory)
            require_proved_programs(work, "original writer", kept)
            print(f"original writer passes all {len(inventory)} tests", flush=True)

            for name, panics, old, new in RUNTIME:
                print(f"tests: {name}", flush=True)
                (work / WRITER).write_bytes(replace_one(originals[WRITER], old, new, WRITER).encode("utf-8"))
                require_failed_tests(run_tests(work), name, panics, inventory, read)
                print(f"it builds, and exactly these tests catch it: {name}: {', '.join(panic.test for panic in panics)}", flush=True)
                restore()

            require_passed_tests(run_tests(work), "restored original writer", inventory)
            require_proved_programs(work, "restored original writer", kept)
            print(f"restored original writer passes all {len(inventory)} tests; rejected {len(RUNTIME)} defects of the writer "
                  "by wire test", flush=True)

        try:
            start(work)
            if part != "writer":
                check_helpers()
            if part != "helpers":
                check_writer()
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


def command(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", choices=("helpers", "writer"), help="only this part (default: both)")
    parser.add_argument("--published", type=Path, metavar="RECORD", help="only compare the programs in this checkout with the verdicts "
                        "that this record of `check_stream_graph.py` ties them to")
    parser.add_argument("--record", type=Path, help="with --published: write what was compared, as JSON")
    parser.add_argument("--graph", type=Path, help="with --published and --keep: the graph that the record was made from")
    parser.add_argument("--keep", type=Path, metavar="DIRECTORY", help="leave the reduced graph, the verdicts and the programs of each accepted run "
                        "there; needs --published or --part, because a replay takes the runs of one job")
    parser.add_argument("--replay", type=Path, metavar="DIRECTORY", help="only check what the runs of one job have left there")
    options = parser.parse_args(arguments)
    if bool(options.published and options.keep) != bool(options.graph):
        parser.error("--graph belongs to --published with --keep")
    if options.keep and not (options.published or options.part) or options.replay and (options.keep or options.published or options.part):
        parser.error("--keep needs --published or --part, and --replay stands alone")
    if options.keep and options.part == "helpers" and not (options.keep / CHECKOUT).is_dir():
        parser.error("--part helpers keeps its runs beside that of the checkout, so --published with --keep comes first")
    if options.replay:
        replay(options.replay)
    elif options.published:
        rows = require_published(ROOT, json.loads(options.published.read_text(encoding="utf-8"))["published"], sorted(guard.TESTS))
        if options.record:
            options.record.write_text(json.dumps(guard.shared.scrubbed(rows), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        if options.keep:
            keep_run(options.keep, CHECKOUT, options.graph.read_text(encoding="utf-8"), rows, ROOT)
    else:
        main(options.part, options.keep)


if __name__ == "__main__":
    command()
