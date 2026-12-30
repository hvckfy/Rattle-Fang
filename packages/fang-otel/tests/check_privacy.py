"""Hosted-only privacy controls. Never print raw trace values or compiler logs."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
CANARIES = (
    b"TraceStateCanaryV8xQ9", b"OTelPrivacyTrace", b"OTelSpan",
    b"OTelChld", b"OTelClnt", b"RestartTraceV8AA", b"RstrtSpn",
)
SOURCE = "tests/privacy_consumer.rt"
TARGET = "//:privacy_consumer"
PREFIX = """#![dialect(Rust)]
use fang_otel::{Context, Inbound, PropagationError, Span, SpanError, TraceState};
use std::fmt::{Debug, Display};
pub struct PrivacyDebug<T: Debug>(T);
pub struct PrivacyDisplay<T: Display>(T);
"""
# Option/Result have Debug only if their payload(s) implement it. Their
# Display refusals also show the public composite boundary, but are not a
# substitute for direct payload bounds (std has no generic Display for them).
TYPES = (
    ("context", "Context"), ("state", "TraceState"),
    ("inbound", "Inbound"), ("span", "Span"),
    ("context_result", "Result<Context, PropagationError>"),
    ("state_option", "Option<TraceState>"),
    ("inbound_option", "Option<Inbound>"),
    ("span_result", "Result<Span, SpanError>"),
)
CASES = tuple((name + "_" + trait.lower(), trait, kind)
              for name, kind in TYPES for trait in ("Debug", "Display"))
GOOD = """pub fn debug_scalar(_value: &PrivacyDebug<u8>) {}
pub fn debug_option(_value: &PrivacyDebug<Option<u8>>) {}
pub fn debug_result(_value: &PrivacyDebug<Result<u8, PropagationError>>) {}
pub fn display_scalar(_value: &PrivacyDisplay<u8>) {}
"""
RULE = """
rattle_library(
    name = "privacy_consumer",
    root = "tests/privacy_consumer.rt",
    srcs = ["tests/privacy_consumer.rt"],
    specs = [],
    proofs = [],
    proved = True,
    proves_on_build = True,
    axioms = [],
    unproved = [],
    deps = [":fang_otel", "@rattle//library/std"],
)
"""
PREFIX_LINE = len(PREFIX.splitlines()) + 1
LINE_PREFIX = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
ERROR_LINE = LINE_PREFIX + r"error\b[^\n]*"
FOOTER = LINE_PREFIX + r"found\b[^\n]*\berrors?\b[^\n]*$"
FATAL = LINE_PREFIX + (
    r"(?:INFO:[ \t]*)?(?:fatal\b|panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
    r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)"
)
FLAGS = re.MULTILINE | re.IGNORECASE
TERMINAL = "ERROR: Build did NOT complete successfully"


def require(condition):
    if not condition:
        raise AssertionError("privacy control rejected malformed or unexpectedly successful evidence")


def scan(raw):
    """Refuse raw synthetic IDs/state in diagnostic output; never echo bytes.

    Catch plaintext, canonical contiguous hex, common decimal/hex byte-array
    formatting and escaped-byte spelling. This is a fixed finite canary
    scan, not a general secret detector or a proof of arbitrary logging.
    """
    require(isinstance(raw, bytes))
    folded = raw.lower()
    for value in CANARIES:
        require(value.lower() not in folded and value.hex().encode("ascii") not in folded)
        numbers = rb"[ \t\r\n]*,[ \t\r\n]*".join(str(b).encode("ascii") for b in value)
        hexes = rb"[ \t\r\n]*,[ \t\r\n]*".join(b"0x%02x" % b for b in value)
        # Exact byte-list delimiters prevent digit-substring false positives.
        for form in (numbers, hexes):
            require(not re.search(rb"(?<![0-9a-f])" + form + rb"(?![0-9a-f])", folded))
        escaped = b"".join(b"\\x%02x" % b for b in value)
        require(escaped not in folded)
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "fixed_canaries": len(CANARIES)}


def canary_controls():
    count = 0
    for value in CANARIES:
        for form in (value, value.hex().upper().encode("ascii"),
                     b"[" + b", ".join(str(b).encode("ascii") for b in value) + b"]",
                     b"[" + b",".join(b"0x%02x" % b for b in value) + b"]",
                     b"".join(b"\\x%02x" % b for b in value)):
            try:
                scan(b"planted synthetic output: " + form + b"\n")
            except AssertionError:
                count += 1
            else:
                raise AssertionError("privacy scanner accepted planted synthetic output")
    scan(b"normal safe diagnostic and an unrelated count 18, 19, 20\n")
    return count


def diagnostic_message(trait):
    # Both traits are defined in the pinned std::fmt module. The exact
    # compiler generic-bound format is independently pinned by
    # compiler/traits/tests/errors/type_bounds.stderr.
    return ("error: " + chr(96) + "privacy_consumer::Privacy" + trait + chr(96)
            + " has a bound of " + chr(96) + "std::fmt::" + trait + chr(96)
            + ", which doesn't hold here")


def safe_output(run):
    meta = scan(run.stdout)
    # Unicode/compiler output is expected in the exact pinned toolchain.
    return run.stdout.decode("utf-8", errors="strict"), meta


def diagnostics(run, trait):
    value, meta = safe_output(run)
    diagnostic = re.compile(r"^" + re.escape(diagnostic_message(trait))
                            + r"\n[ ]+--> " + re.escape(SOURCE)
                            + r":([1-9]\d*):([1-9]\d*)$", re.MULTILINE)
    found = list(diagnostic.finditer(value))
    errors = list(re.finditer(r"^error: .*", value, re.MULTILINE))
    actions = list(re.finditer(r"^ERROR: .*", value, re.MULTILINE))
    require(run.returncode == 1 and bool(found)
            and [m.start() for m in found] == [e.start() for e in errors]
            and all(int(m.group(1)) == PREFIX_LINE for m in found))
    recognized = {item.start() for item in [*errors, *actions]}
    require(recognized == {item.start() for item in re.finditer(ERROR_LINE, value, FLAGS)}
            and not re.search(FATAL, value, FLAGS)
            and not re.search(r"\bfatal\b|\bcompiler panicked\b", value, FLAGS))
    terminals = [e for e in actions if e.group() == TERMINAL]
    require(len(actions) >= 2 and len(terminals) == 1 and actions[-1] is terminals[0]
            and not value[terminals[0].end():].strip())
    pattern = re.compile(
        r"^ERROR: .*Running the (bodies|object|interface) step of //:privacy_consumer failed: "
        r"\(Exit 1\): rattle failed: error executing (RattleBodies|RattleObject|RattleInterface) command"
        r" \(from _library rule target //:privacy_consumer\)(?: .*)?$")
    mnemonic = {"bodies": "RattleBodies", "object": "RattleObject", "interface": "RattleInterface"}
    steps, attributed, footers_seen = set(), [], []
    for i, header in enumerate(actions[:-1]):
        match = pattern.fullmatch(header.group())
        require(match is not None and mnemonic[match.group(1)] == match.group(2)
                and match.group(1) not in steps)
        steps.add(match.group(1))
        block = value[header.end():actions[i+1].start()]
        here = list(diagnostic.finditer(block))
        footers = list(re.finditer(FOOTER, block, FLAGS))
        require(len(here) == 1 and len(footers) == 1 and footers[0].group() == "found 1 error"
                and footers[0].start() >= here[-1].end())
        attributed.extend(header.end() + item.start() for item in here)
        footers_seen.append(header.end() + footers[0].start())
    require(attributed == [m.start() for m in found] and len(steps) == len(found)
            and footers_seen == [m.start() for m in re.finditer(FOOTER, value, FLAGS)])
    return {"log": meta, "owners": sorted(steps), "diagnostics": len(found)}


def successful(run):
    value, meta = safe_output(run)
    require(run.returncode == 0 and not re.search(ERROR_LINE, value, FLAGS)
            and not re.search(FOOTER, value, FLAGS) and not re.search(FATAL, value, FLAGS)
            and not re.search(r"\bfatal\b|\bcompiler panicked\b", value, FLAGS))
    positive = list(re.finditer(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$",
                                value, re.MULTILINE))
    require(len(positive) == 1 and not value[positive[0].end():].strip())
    return meta


def corrupted_actual(run, trait):
    original, _meta = safe_output(run)
    error = re.search(r"^" + re.escape(diagnostic_message(trait)) + r"$", original, re.MULTILINE)
    footer = re.search(r"^found 1 error$", original, re.MULTILINE)
    header = re.search(r"^ERROR: .*Running the (bodies|object|interface) step of //:privacy_consumer failed: "
                       r"\(Exit 1\): rattle failed: error executing (RattleBodies|RattleObject|RattleInterface) command"
                       r" \(from _library rule target //:privacy_consumer\)(?: .*)?$", original, re.MULTILINE)
    require(error is not None and footer is not None and header is not None
            and original.count(TERMINAL) == 1)
    # Anchor mutations to the actual compiler failure header rather than
    # a preceding Bazel Analyzing target message with the same label.
    def replace_header(old, new):
        require(header.group().count(old) == 1)
        return original[:header.start()] + header.group().replace(old, new, 1) + original[header.end():]
    end = original.rindex(TERMINAL)
    def before(line):
        return original[:end] + line + "\n" + original[end:]
    variants = [
        (original, 0), (original, 2),
        (original.replace(error.group(), "error: unrelated", 1), 1),
        (original.replace(" --> " + SOURCE + ":" + str(PREFIX_LINE) + ":",
                          " --> " + SOURCE + ":" + str(PREFIX_LINE + 1) + ":", 1), 1),
        (original.replace("std::fmt::" + trait, "other::" + trait, 1), 1),
        (replace_header(" step of //:privacy_consumer failed:", " step of //:other failed:"), 1),
        (replace_header("(Exit 1)", "(Exit 2)"), 1),
        (original[:footer.start()] + "found 2 errors" + original[footer.end():], 1),
        (before("[8 / 9] error: unrelated planted control"), 1),
        (before("[8 / 9] found 2 errors"), 1),
        (before("[8 / 9] INFO: FATAL: unrelated planted control"), 1),
        (before(TERMINAL), 1), (original + "\nextra output", 1),
        (before("planted " + CANARIES[0].decode("ascii")), 1),
    ]
    for candidate, code in variants:
        require(candidate != original or code != 1)
        try:
            diagnostics(subprocess.CompletedProcess([], code, candidate.encode("utf-8")), trait)
        except AssertionError:
            continue
        raise AssertionError("privacy compiler envelope accepted a corrupt actual log")
    return len(variants)


def build(directory):
    run = subprocess.run(
        ["bazel", "build", "--keep_going", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
         "--output_groups=code", TARGET],
        cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
    # Every raw success/error is scanned and never printed, even on failure.
    scan(run.stdout)
    return run


def safe_graph_diagnostic(raw):
    # Re-apply the privacy scan and accept just one canonical fixed
    # diagnostic line from the pinned checker; never echo arbitrary text.
    scan(raw)
    match = re.fullmatch(
        rb"TRACE_GRAPH_FAILURE stage=(event|read|check|controls|publication|write|snapshot-check|snapshot-publication|unknown)"
        rb" kind=(assertion|io|malformed|unexpected) source_line=(0|[1-9][0-9]{0,3})\n?", raw)
    if match is None:
        return "TRACE_GRAPH_FAILURE stage=unknown kind=unexpected source_line=0"
    stage, kind, line = (value.decode("ascii") for value in match.groups())
    return "TRACE_GRAPH_FAILURE stage=" + stage + " kind=" + kind + " source_line=" + line


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--graph-failure":
        print(safe_graph_diagnostic(Path(sys.argv[2]).read_bytes()))
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "--log":
        for path in sys.argv[2:]:
            evidence = scan(Path(path).read_bytes())
            print("native diagnostic canary scan: " + json.dumps(evidence, sort_keys=True))
        return
    if len(sys.argv) != 2:
        raise SystemExit("usage: check_privacy.py REPORT.json | --log LOG [LOG ...] | --graph-failure LOG")
    report = {"scanner_controls": canary_controls(), "rejected": {}, "positives": {}}
    # Independent temporary consumer library; same checked out fang_otel and
    # protobuf sources, pinned module resolution, no production BUILD edit.
    original_build = (PACKAGE / "BUILD.bazel").read_bytes()
    with tempfile.TemporaryDirectory(prefix="fang-trace-privacy-") as directory:
        root = Path(directory)
        archive = subprocess.run(["git", "archive", "HEAD"], cwd=REPO, check=True,
                                 stdout=subprocess.PIPE, timeout=60).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(root, filter="data")
        package = root / "packages" / "fang-otel"
        build_path = package / "BUILD.bazel"
        target = package / SOURCE
        require(build_path.read_bytes() == original_build and not target.exists())
        build_path.write_bytes(original_build + RULE.encode("utf-8"))
        try:
            target.write_text(PREFIX + GOOD, encoding="utf-8")
            print("external compile control: positive", flush=True)
            report["positives"]["pristine"] = successful(build(package))
            for name, trait, kind in CASES:
                source = PREFIX + "pub fn reject_implicit_format(_value: &Privacy" + trait + "<" + kind + ">) {}\n"
                target.write_text(source, encoding="utf-8")
                print("external compile control: " + name, flush=True)
                run = build(package)
                print("external compile exit: " + str(run.returncode), flush=True)
                result = diagnostics(run, trait)
                result["actual_log_controls"] = corrupted_actual(run, trait)
                report["rejected"][name] = result
            target.write_text(PREFIX + GOOD, encoding="utf-8")
            print("external compile control: restored positive", flush=True)
            report["positives"]["restored"] = successful(build(package))
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=package, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    require((PACKAGE / "BUILD.bazel").read_bytes() == original_build and not (PACKAGE / SOURCE).exists())
    require(set(report["rejected"]) == {item[0] for item in CASES})
    Path(sys.argv[1]).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("External privacy formatting controls: " + str(len(CASES)) +
          " exact trait-bound refusals; positive/restored compiled; raw diagnostic canaries absent.")


if __name__ == "__main__":
    main()
