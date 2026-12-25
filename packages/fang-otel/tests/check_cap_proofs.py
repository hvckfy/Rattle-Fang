"""Reject named semantic defects in the actual trace budget contract, hosted only."""
import hashlib
import importlib.util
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
PRIVACY_SPEC = importlib.util.spec_from_file_location("trace_privacy", PACKAGE / "tests/check_privacy.py")
if PRIVACY_SPEC is None or PRIVACY_SPEC.loader is None:
    raise AssertionError("privacy scanner unavailable")
PRIVACY = importlib.util.module_from_spec(PRIVACY_SPEC)
PRIVACY_SPEC.loader.exec_module(PRIVACY)
SOURCE = Path("src/cap.rt")
# Force the real internal verdicts, publications and generated test list
# to be available even on top-level/disk-cache hits, as in the pinned
# Bazel 9.3.1 readiness gate.
NATIVE_DOWNLOAD = "--remote_download_regex=^bazel-out/[^/]+/bin/((codec_test_harness|codec_test_io_harness|example)([.]verdict)?|fang_otel[.]tests[.]test-list)$"
LINE_PREFIX = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
ERROR_LINE = LINE_PREFIX + r"error\b[^\n]*"
FOOTER = LINE_PREFIX + r"found\b[^\n]*\berrors?\b[^\n]*$"
CRASH_LINE = LINE_PREFIX + (
    r"(?:INFO:[ \t]*)?(?:fatal\b|panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
    r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)"
)
EQUIVALENT = ("next > limit as u64", "(limit as u64) < next")
# Each independent change breaks a different aspect of the total return contract.
CASES = (
    ("exact_bound", "next > limit as u64", "next >= limit as u64"),
    ("include_increment", "let next = used as u64 + extra as u64;", "let next = used as u64;"),
    ("exact_result", "Some(next as u32)", "Some(0)"),
)


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise AssertionError("mutation anchor not unique")
    return source.replace(old, new, 1)


def bazel(root, command, targets):
    run = subprocess.run(
        ["bazel", command, "--keep_going", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", NATIVE_DOWNLOAD] + targets,
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900,
    )
    record = PRIVACY.scan(run.stdout)
    print("native diagnostic canary scan: " + json.dumps(record, sort_keys=True), flush=True)
    return subprocess.CompletedProcess(run.args, run.returncode, run.stdout.decode("utf-8", errors="strict"))


def build(root):
    return bazel(root, "build", ["//:fang_otel", "//:fang_otel.tests"])


NATIVE_GROUPS = {"fang_otel::tests::" + name for name in (
    "parent_roundtrip_children_and_future_version", "ordered_tracestate_validation_and_boundaries",
    "span_shape_time_limits_and_restrictions", "bounded_admission_fifo_close_and_drop_counts",
)}


def require_native_success(run, case):
    text = run.stdout
    flags = re.MULTILINE | re.IGNORECASE
    if (run.returncode or re.search(ERROR_LINE, text, flags)
            or re.search(FOOTER, text, flags)
            or re.search(CRASH_LINE, text, flags)
            or re.search(r"\bfatal\b|\bcompiler panicked\b", text, flags)):
        raise AssertionError("native compiler/test process failed or emitted an unrelated diagnostic")
    starts = list(re.finditer(r"^=+ Test output for //:codec_test:$", text, re.MULTILINE))
    ends = list(re.finditer(r"^=+$", text, re.MULTILINE))
    if len(starts) != 1 or len(ends) != 1 or ends[0].start() <= starts[0].end():
        raise AssertionError("missing or repeated exact native test output block")
    block = text[starts[0].end():ends[0].start()].splitlines()
    if not block or block[0] != "":
        raise AssertionError("malformed native output block boundary")
    block = block[1:]
    summary = str(len(NATIVE_GROUPS)) + " passed, 0 failed"
    if not block or block[-1] != summary:
        raise AssertionError("incomplete or nonterminal native test summary")
    observed = []
    for line in block[:-1]:
        name = re.fullmatch(r"ok[ \t]+(fang_otel::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*)", line)
        if name is None:
            raise AssertionError("unrecognized native test line")
        observed.append(name.group(1))
    # A self-consistent count is insufficient: each exact expected root
    # test must run once, and no unrelated test may stand in for one.
    if len(NATIVE_GROUPS) != len(set(NATIVE_GROUPS)) or sorted(observed) != sorted(NATIVE_GROUPS):
        raise AssertionError("wrong complete exact native test inventory")
    summary_lines = list(re.finditer(LINE_PREFIX + r"\d+[ \t]+passed,[ \t]+\d+[ \t]+failed[^\n]*$",
                                    text, flags))
    statuses = list(re.finditer(LINE_PREFIX + r"(?:ok|failed|ignored|skipped)\b[^\n]*$",
                               text, flags))
    if (len(summary_lines) != 1 or summary_lines[0].group() != summary
            or not starts[0].end() < summary_lines[0].start() < ends[0].start()
            or len(statuses) != len(NATIVE_GROUPS)
            or any(not starts[0].end() < item.start() < ends[0].start() for item in statuses)):
        raise AssertionError("native result or summary escaped exact test block")
    passed = list(re.finditer(r"^//:codec_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", text, re.MULTILINE))
    executed = list(re.finditer(r"^Executed 1 out of 1 test: 1 test passes\.$", text, re.MULTILINE))
    build_ok = list(re.finditer(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$", text, re.MULTILINE))
    if len(passed) != 1 or len(executed) != 1 or len(build_ok) != 1:
        raise AssertionError("missing/repeated exact uncached Bazel test success")
    # Actual #518 native job 159901949792 (05:02:45 and 05:18:49 UTC)
    # prints Build completed first; pristine (04:58:14 UTC) prints it
    # last. Bazel combines two output streams. Admit exactly those two
    # terminal sequences, not arbitrary trailing or interleaved INFO.
    size_warning = ("There were tests whose specified size is too big. Use the "
                    "--test_verbose_timeout_warnings command line option to see which ones these are.")
    process_summary = re.compile(
        r"INFO: [1-9][0-9]* processes?: "
        r"[0-9]+ (?:action cache hit|disk cache hit|internal|processwrapper-sandbox|linux-sandbox|local)"
        r"(?:, [0-9]+ (?:action cache hit|disk cache hit|internal|processwrapper-sandbox|linux-sandbox|local))*\.")
    markers = sorted((passed[0], executed[0], build_ok[0]), key=lambda item: item.start())
    if not ends[0].end() < markers[0].start():
        raise AssertionError("native success markers precede completion of test block")
    tail = [line for line in text[markers[0].start():].splitlines() if line.strip()]
    p, e, b = passed[0].group(), executed[0].group(), build_ok[0].group()
    # Only the actual standard size warning is permitted, at most once.
    # In the build-last order the standard process summary may follow it.
    if text.count(size_warning) != tail.count(size_warning) or tail.count(size_warning) > 1:
        raise AssertionError("misplaced/repeated Bazel size warning")
    if len(tail) >= 3 and tail[:2] == [p, e] and tail[-1] == b:
        middle = tail[2:-1]
        if middle and middle[0] == size_warning:
            middle = middle[1:]
        valid = not middle or (len(middle) == 1 and process_summary.fullmatch(middle[0]))
    else:
        valid = tail == [b, p, e] or tail == [b, p, e, size_warning]
    if not valid:
        raise AssertionError("unexpected/nonterminal exact uncached Bazel test success")
    return sorted(observed)


def native_log_controls(run):
    # Corrupt copies of each actual successful native run; do not
    # manufacture a positive log. Correlated count changes still fail.
    original = run.stdout
    names = list(re.finditer(r"^ok[ \t]+fang_otel::[^\n]+$", original, re.MULTILINE))
    if len(names) != len(NATIVE_GROUPS):
        raise AssertionError("wrong actual native controls inventory")
    name, second_name = names[:2]
    summary = re.search(r"^" + str(len(NATIVE_GROUPS)) + r" passed, 0 failed$", original, re.MULTILINE)
    terminal = re.search(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$", original, re.MULTILINE)
    passed = re.search(r"^//:codec_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", original, re.MULTILINE)
    executed = re.search(r"^Executed 1 out of 1 test: 1 test passes\.$", original, re.MULTILINE)
    if None in (name, summary, terminal, passed, executed):
        raise AssertionError("missing actual native log canary loci")
    def drop(line):
        end = line.end()
        if original[end:end + 1] == "\n":
            end += 1
        return original[:line.start()] + original[end:]
    def before_summary(line):
        return original[:summary.start()] + line + "\n" + original[summary.start():]
    def before_terminal(line):
        return original[:terminal.start()] + line + "\n" + original[terminal.start():]
    # Each candidate log retains its actual terminal ordering, including
    # the standard size warning and process summary where actually present.
    def before_first_marker(line):
        start = min(passed.start(), executed.start(), terminal.start())
        return original[:start] + line + "\n" + original[start:]
    variants = [
        (drop(name).replace(summary.group(), str(len(NATIVE_GROUPS) - 1) + " passed, 0 failed", 1), 0),
        (drop(name), 0),
        (original.replace(name.group(), "ok      fang_otel::tests::unexpected_test", 1), 0),
        (original.replace(name.group(), second_name.group(), 1), 0),
        (before_summary(name.group()).replace(summary.group(), str(len(NATIVE_GROUPS) + 1) + " passed, 0 failed", 1), 0),
        (before_summary("[8 / 9] error: unrelated native diagnostic"), 0),
        (before_terminal("[8 / 9] error: unrelated native diagnostic"), 0),
        (before_terminal("[8 / 9] found 2 errors"), 0),
        (before_terminal("[8 / 9] 1 passed, 0 failed"), 0),
        (before_terminal("[8 / 9] ok      fang_otel::http2_fields::unexpected_test"), 0),
        (drop(summary), 0),
        (before_summary(summary.group()), 0),
        (original.replace(summary.group(), str(len(NATIVE_GROUPS) - 1) + " passed, 1 failed", 1), 0),
        (drop(passed), 0),
        (drop(executed), 0),
        (drop(terminal), 0),
        (before_terminal(terminal.group()), 0),
        (original + "\nINFO: trailing output", 0),
        (original + "\nThere were tests whose specified size is too big. Unknown warning.", 0),
        (original + "\nINFO: 1 process: 1 internal.", 0),
        (original + "\nThere were tests whose specified size is too big. Use the "
         "--test_verbose_timeout_warnings command line option to see which ones these are.\n"
         "There were tests whose specified size is too big. Use the "
         "--test_verbose_timeout_warnings command line option to see which ones these are.", 0),
        (original[:executed.start()] + "INFO: unrelated interleaved output\n" + original[executed.start():], 0),
        (before_first_marker("INFO: fatal: unrelated native failure"), 0),
        (before_first_marker("[8 / 9] INFO: FATAL: unrelated native failure"), 0),
        (before_first_marker("ok      unrelated::other_test"), 0),
        (before_first_marker("[8 / 9] ignored unrelated::other_test"), 0),
        (before_terminal("[8 / 9] FATAL: unrelated native failure"), 0),
        (before_terminal("thread 'main' panicked at synthetic control"), 0),
        (original, 1),
    ]
    for text, code in variants:
        if text == original and code == 0:
            raise AssertionError("non-mutating native log control")
        try:
            require_native_success(subprocess.CompletedProcess(run.args, code, text), "actual corrupt-log control")
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt native success evidence")
    return len(variants)


def positive(root, case):
    if build(root).returncode != 0:
        raise AssertionError("positive proof failed: " + case)
    if bazel(root, "build", ["//:codec_test_harness", "//:codec_test_io_harness", "//:example"]).returncode != 0:
        raise AssertionError("positive native publication build failed: " + case)
    native = bazel(root, "test", ["--nocache_test_results", "--test_output=all", "//:codec_test"])
    groups = require_native_success(native, case)
    rejected_native_controls = native_log_controls(native)
    # Verify this actual rebuilt snapshot's graph and configured native
    # verdict/publication bytes, without pretending that the equivalent
    # mutation is the unmodified commit. Only digests and scoped counts
    # survive; the expanded raw graph is never printed.
    args = ["bazel", "aquery", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
            "--sandbox_default_allow_network=false", NATIVE_DOWNLOAD, "--output=jsonproto",
            "--include_commandline=true", "--include_artifacts=true", "--include_param_files=true",
            "deps(set(//:fang_otel //:fang_otel.tests //:codec_test //:codec_test_harness //:codec_test_io_harness //:example))"]
    graph = subprocess.run(args, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
    PRIVACY.scan(graph.stderr)
    if graph.returncode != 0:
        raise AssertionError("positive snapshot action graph failed: " + case)
    checker_spec = importlib.util.spec_from_file_location("trace_snapshot_checker", root / "tests/check_proof_actions.py")
    if checker_spec is None or checker_spec.loader is None:
        raise AssertionError("positive snapshot checker unavailable")
    checker = importlib.util.module_from_spec(checker_spec)
    checker_spec.loader.exec_module(checker)
    stage = "snapshot-check"
    try:
        value = json.loads(graph.stdout)
        record = checker.check(value)
        stage = "snapshot-publication"
        verified = checker.verify_publications(value, record, root / "bazel-bin", root)
    except Exception as error:
        # The snapshot is mutated in CI; retain only a bounded static
        # checker stage/source-line, not graph arguments or error text.
        raise AssertionError(checker.safe_failure(stage, error)) from None
    fixture = subprocess.run([str(root / "bazel-bin/example")], cwd=root,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    fixture_log = PRIVACY.scan(fixture.stderr)
    if fixture.returncode != 0:
        raise AssertionError("positive independent fixture failed")
    with tempfile.TemporaryDirectory(prefix="fang-trace-wire-") as directory:
        path = Path(directory) / "request.pb"
        path.write_bytes(fixture.stdout)
        decoder = subprocess.run(["python3", "-I", str(root / "tests/verify.py"), str(path)],
                                 cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        decoder_log = PRIVACY.scan(decoder.stdout)
        if decoder.returncode != 0:
            raise AssertionError("positive independent decoder failed")
    print("positive proof, four exact native codec groups and independent decoder: " + case, flush=True)
    return {"groups": groups, "finite_native_log_controls": rejected_native_controls,
            "graph_sha256": hashlib.sha256(graph.stdout).hexdigest(),
            "published_native_sha256": verified, "plain_native_test_witness": record["plain_native_test_witness"],
             "fixture_log": fixture_log, "decoder_log": decoder_log}


def check_named_failure(run, case):
    diagnostic = (
        r"^error: `cap-add_within`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/cap\.rt:([1-9]\d*):([1-9]\d*)$"
    )
    text = run.stdout
    errors = list(re.finditer(r"^error: .*", text, re.MULTILINE))
    matches = list(re.finditer(diagnostic, text, re.MULTILINE))
    if (run.returncode != 1 or not matches
            or [item.start() for item in matches] != [item.start() for item in errors]):
        raise AssertionError(f"no targeted production proof rejection for {case}")

    # The exact pinned Bazel/compiler output has two failing RattleTheorem
    # actions, each followed by its own diagnostic block and counted footer,
    # then one terminal build failure. Neither undelimited compiler output
    # nor a crash/other action can stand in for the genuine same-target error.
    action_errors = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    recognized = {item.start() for item in [*errors, *action_errors]}
    if ({item.start() for item in re.finditer(ERROR_LINE, text, re.MULTILINE | re.IGNORECASE)} != recognized
            or re.search(CRASH_LINE, text, re.MULTILINE | re.IGNORECASE)
            or re.search(r"\bfatal\b|\bcompiler panicked\b", text, re.IGNORECASE)):
        raise AssertionError(f"unrelated compiler or fatal error for {case}")

    terminal = "ERROR: Build did NOT complete successfully"
    terminals = [item for item in action_errors if item.group() == terminal]
    if (len(action_errors) != 3 or len(terminals) != 1 or action_errors[-1] is not terminals[0]
            or text[terminals[0].end():].strip()):
        raise AssertionError(f"missing, repeated or nonfinal terminal build summary for {case}")

    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang_otel(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$"
    )
    footer_pattern = FOOTER
    owners = {}
    attributed = []
    attributed_footers = []
    for index, error in enumerate(action_errors[:-1]):
        owner = owner_pattern.fullmatch(error.group())
        if not owner:
            raise AssertionError(f"unrelated theorem/action rejection for {case}")
        tag = owner.group(1)
        if tag in owners:
            raise AssertionError(f"repeated theorem/action owner for {case}")
        segment = text[error.end():action_errors[index + 1].start()]
        found = list(re.finditer(diagnostic, segment, re.MULTILINE))
        footers = list(re.finditer(footer_pattern, segment, re.MULTILINE | re.IGNORECASE))
        if len(found) != 1:
            raise AssertionError(f"missing or repeated exact owner diagnostic for {case}: {tag}")
        expected_footer = f"found {len(found)} " + ("error" if len(found) == 1 else "errors")
        if (len(footers) != 1 or footers[0].group() != expected_footer
                or footers[0].start() < found[-1].end()):
            raise AssertionError(f"missing, miscounted or misplaced diagnostic footer for {case}: {tag}")
        owners[tag] = len(found)
        attributed.extend(error.end() + item.start() for item in found)
        attributed_footers.append(error.end() + footers[0].start())

    if set(owners) != {"//:fang_otel", "//:fang_otel.tests"}:
        raise AssertionError(f"both production and test theorem must reject {case}: {sorted(owners)}")
    if (attributed != [item.start() for item in matches] or sum(owners.values()) != 2 or len(matches) != 2
            or attributed_footers != [item.start() for item in
                                     re.finditer(footer_pattern, text, re.MULTILINE | re.IGNORECASE)]):
        raise AssertionError(f"compiler diagnostics or footers escaped recognized action attribution for {case}")

    print("both production and test proofs reject " + case + " (cap-add_within)", flush=True)
    return owners

def rejection_log_controls(run, case):
    # Corrupted copies of the actual dual-owner rejection. A missing or
    # prefixed diagnostic can never be accepted as the targeted theorem.
    original = run.stdout
    diag = re.search(r"^error: `cap-add_within` has goals that its tactic doesn't prove\n"
                     r"[ ]+--> src/cap\.rt:[1-9]\d*:[1-9]\d*$", original, re.MULTILINE)
    counts = list(re.finditer(FOOTER, original, re.MULTILINE | re.IGNORECASE))
    terminal = "ERROR: Build did NOT complete successfully"
    if diag is None or len(counts) != 2 or original.count(terminal) != 1:
        raise AssertionError("missing actual dual-owner control loci")
    end = original.rindex(terminal)
    def before_terminal(line):
        return original[:end] + line + "\n" + original[end:]
    def drop(item):
        return original[:item.start()] + original[item.end():]
    variants = [
        (drop(diag), 1),
        (original[:diag.end()] + "\n" + diag.group() + original[diag.end():], 1),
        (original.replace("failed: (Exit 1): rattle failed:", "failed: (Exit 2): rattle failed:", 1), 1),
        (original.replace("//:fang_otel.tests", "//:fang_otel"), 1),
        (before_terminal("[8 / 9] error: unrelated planted control"), 1),
        (before_terminal("[8 / 9] found 2 errors"), 1),
        (before_terminal("[8 / 9] INFO: FATAL: unrelated planted control"), 1),
        (before_terminal("[8 / 9] thread 'main' panicked at planted control"), 1),
        (drop(counts[0]), 1),
        (original[:counts[0].start()] + "found 0 errors" + original[counts[0].end():], 1),
        (before_terminal(terminal), 1),
        (original + "\nextra output", 1),
        (original, 0),
    ]
    for text, code in variants:
        if text == original and code == 1:
            raise AssertionError("non-mutating proof log control")
        try:
            check_named_failure(subprocess.CompletedProcess(run.args, code, text), case)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt proof rejection envelope")
    return len(variants)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--native-log":
        raw = Path(sys.argv[2]).read_bytes()
        PRIVACY.scan(raw)
        output = raw.decode("utf-8", errors="strict")
        run = subprocess.CompletedProcess([], 0, output)
        groups = require_native_success(run, "ordinary exact hosted run")
        rejected = native_log_controls(run)
        print("actual ordinary native codec groups checked: " + str(len(groups)) + "; corrupt actual logs rejected: " + str(rejected), flush=True)
        return
    if len(sys.argv) != 2:
        raise SystemExit("usage: check_cap_proofs.py RECORD.json | --native-log LOG")
    report = {"named_rejections": {}, "positives": [], "native_test_groups": {}, "finite_actual_rejection_controls": {}}
    # Keep the exact sibling Protobuf module resolution from the checked-out
    # source tree; no edits to checked-out source, proof rules or ledgers.
    with tempfile.TemporaryDirectory(prefix="fang-trace-cap-") as directory:
        root = Path(directory)
        archive = subprocess.run(["git", "archive", "HEAD"], cwd=REPO, check=True,
                                 stdout=subprocess.PIPE, timeout=60).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(root, filter="data")
        package = root / "packages" / "fang-otel"
        source = package / SOURCE
        pristine = source.read_bytes()
        original = pristine.decode("utf-8")
        try:
            source.write_text(replace_one(original, *EQUIVALENT), encoding="utf-8")
            report["native_test_groups"]["equivalent_guard"] = positive(package, "equivalent guard (cap-add_within)")
            report["positives"].append("equivalent_guard")
            for name, old, new in CASES:
                source.write_text(replace_one(original, old, new), encoding="utf-8")
                failure = build(package)
                report["named_rejections"][name] = check_named_failure(failure, name)
                report["finite_actual_rejection_controls"][name] = rejection_log_controls(failure, name)
            source.write_bytes(pristine)
            report["native_test_groups"]["restored_original"] = positive(package, "restored original (cap-add_within)")
            report["positives"].append("restored_original")
            if source.read_bytes() != pristine:
                raise AssertionError("restored source changed")
        finally:
            source.write_bytes(pristine)
            subprocess.run(["bazel", "shutdown"], cwd=package, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    if (PACKAGE / SOURCE).read_bytes() != pristine:
        raise AssertionError("checked-out source changed")
    Path(sys.argv[1]).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
