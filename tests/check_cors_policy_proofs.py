"""Hosted-only rejection controls for the CORS policy decisions.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "readiness_identity")]
from check_head_lines_proofs import ANSWERS, INPUTS, ROOT, build, replace_one
import check_proofs as native

LOOPBACK = ("tests/BUILD.bazel", "tests/exchange.rt")


# A wrong decision in one function, with the specification unchanged: the
# file, the function as its contract names it, the edit and what it breaks.
CASES = (
    ("src/cors/lists.rt", "cors-lists-has",
     "known.as_slice() == item", "known.as_slice().eq_ignore_ascii_case(item)", "origins compared without case"),
    ("src/cors/lists.rt", "cors-lists-has_sole",
     "fields.len() == 1 && ", "fields.len() >= 1 && ", "first of several fields decides"),
    ("src/cors/lists.rt", "cors-lists-member_length",
     "if byte == b',' {", "if byte == b';' {", "names split at another byte"),
    ("src/cors/field_list.rt", "cors-field_list-impl-FieldList-contains_members",
     "if !name.is_empty() && !self.contains(name)", "if !self.contains(name)", "empty member refused"),
    ("src/cors/field_list.rt", "cors-field_list-impl-FieldList-push",
     "item.len() > room - separator", "item.len() > room", "separator not charged"),
    ("src/cors/origins.rt", "cors-origins-impl-Origins-allow_any",
     "if self.credentials || ", "if ", "wildcard with credentials"),
    ("src/cors/origins.rt", "cors-origins-impl-Origins-answer",
     "Some(false) => Some(WILDCARD),", "Some(false) => None,", "wildcard policy answers nothing"),
    ("src/protocol/whitespace.rt", "protocol-whitespace-ows",
     "byte == b' ' || byte == b'\\t'", "byte == b' '", "tab kept"),
)

# The same decisions, written in another way: both must prove and pass the native tests.
EQUIVALENT = (
    ("src/cors/origins.rt",
     "        if self.any_origin { return false; }\n        self.credentials = true;\n        true\n",
     "        if !self.any_origin {\n            self.credentials = true;\n            return true;\n        }\n"
     "        false\n"),
    ("src/protocol/whitespace.rt",
     "    byte == b' ' || byte == b'\\t'\n", "    if byte == b' ' { return true; }\n    byte == b'\\t'\n"),
)

TERMINAL = "ERROR: Build did NOT complete successfully"
REJECTED = re.compile(
    r"ERROR: .*Checking the theorem of (//:fang(?:\.tests)?) failed: \(Exit 1\): rattle failed: "
    r"error executing RattleTheorem command \(from _library rule target \1\)(?: .*)?")
FOOTER = re.compile(r"found \d+ errors?")
# A line that reports an error or a crash, whatever stands before the report.
LOUD = re.compile(
    r"\b(?:error|fatal|failed|exception):|\binternal (?:compiler )?error\b|\bfatal error\b|\bsegmentation fault\b"
    r"|\bkilled\b|\bcore dumped\b|\bout of memory\b|\btraceback \(most recent call last\)|\bpanicked at\b",
    re.IGNORECASE)
# `grind` stands last in an answer written by hand, and the compiler rejects it there with this advice.
NOT_PROVED = ("list a lemma about the terms that it did not look into, or the instance that you need, `grind (h a)`; "
              "to give `grind` a list here, put the call in parentheses, `(grind …)`")


def place(path, text, pattern):
    """`path:line:column` of the only match of `pattern`, or of its group."""
    match, = re.finditer(pattern, text, re.MULTILINE)
    start = match.start(match.lastindex or 0)
    return f"{path}:{text.count(chr(10), 0, start) + 1}:{start - text.rfind(chr(10), 0, start)}"


def rejection_of(source, function, code, answers):
    """The message and the place of the one diagnostic for the contract of `function`."""
    answer = re.escape(function + "-returns")
    if re.search(rf"^{answer} .*\bgrind$", answers, re.MULTILINE):
        return NOT_PROVED, place(ANSWERS, answers, rf"^{answer} .*\b(grind)$")
    name = re.escape(function.rsplit("-", 1)[1])
    return (f"`{function}` has goals that its tactic doesn't prove",
            place(source, code, rf"^ *((?:pub(?:\(super\))? )?fn {name}\b)"))


def require_only_rejection(run, name, expected):
    """Each theorem action reports the expected diagnostic once, and the output reports nothing else.

    So exactly five lines report an error: the two failed actions, a
    diagnostic after each, and the end of the build, which is the last line.
    """
    message, where = expected
    lines = run.stdout.rstrip().splitlines()
    loud = [index for index, line in enumerate(lines) if LOUD.search(line) or line == TERMINAL]
    if run.returncode != 1:
        raise AssertionError(f"wrong exit status for {name}")
    if not loud or lines[loud[-1]] != TERMINAL or loud[-1] != len(lines) - 1:
        raise AssertionError(f"the end of the build is missing or not last for {name}")
    if len(loud) != 5:
        raise AssertionError(f"missing or unrelated error for {name}")
    failures, diagnostics = loud[0:4:2], loud[1:4:2]
    owners = [found.group(1) for found in (REJECTED.fullmatch(lines[index]) for index in failures) if found]
    if sorted(owners) != ["//:fang", "//:fang.tests"]:
        raise AssertionError(f"not one plain rejection by each theorem action for {name}")
    for index in diagnostics:
        if lines[index] != "error: " + message or lines[index + 1].strip() != "--> " + where:
            raise AssertionError(f"another diagnostic or place for {name}")
    footers = [index for index, line in enumerate(lines) if FOOTER.fullmatch(line)]
    if ([lines[index] for index in footers] != ["found 1 error"] * 2
            or not diagnostics[0] < footers[0] < failures[1] or not diagnostics[1] < footers[1] < loud[-1]):
        raise AssertionError(f"missing, wrong or misplaced footer for {name}")


def canaries(originals, answers):
    """Altered logs that the check must refuse, each for its own reason. No compiler runs."""
    end = TERMINAL + "\n"

    def action(owner, body, footer="found 1 error\n", status=1):
        return (f"ERROR: /tmp/work/BUILD.bazel:3:15: Checking the theorem of {owner} failed: (Exit {status}): rattle "
                f"failed: error executing RattleTheorem command (from _library rule target {owner}) rattle\n"
                + body + footer)

    def altered(function, message, where, elsewhere):
        """The good logs and the refused ones for the rejection of `function` with `message` at `where`."""
        error = f"error: {message}\n  --> {where}\n"
        library, tested = action("//:fang", error), action("//:fang.tests", error)
        good = library + tested + end

        def first(body=error, **changes):
            return action("//:fang", body, **changes) + tested + end

        unrelated = [(f"{prefix!r} before {report!r}", library + prefix + report + "\n" + tested + end, 1, "unrelated error")
                     for prefix in ("", "  ", "INFO: ", "WARNING: ", "[69 / 70] ", "(12:00:00) INFO: ", "src/lib.rt:1:1: ")
                     for report in ("error: disk full", "ERROR: disk full", "fatal: no memory", "Killed",
                                    "thread 'main' panicked at prover", "internal compiler error")]
        return (good, tested + library + end, "INFO: Analyzed target\n" + good), (
            ("the build passes", good, 0, "exit status"),
            ("Bazel crashes", good, 37, "exit status"),
            *((f"another place: {place}", first(error.replace(where, place)), 1, "another diagnostic")
              for place in elsewhere),
            ("another message", first(error.replace(message, "unexpected token")), 1, "another diagnostic"),
            ("no place", first(f"error: {message}\n"), 1, "another diagnostic"),
            ("another action", action("//:other", error) + tested + end, 1, "not one plain rejection"),
            ("a third action", action("//:other", error) + good, 1, "unrelated error"),
            ("only the test theorem", tested + end, 1, "missing or unrelated"),
            ("only the production theorem", library + end, 1, "missing or unrelated"),
            ("one action twice", library + library + end, 1, "not one plain rejection"),
            ("a crash status", first(status=139), 1, "not one plain rejection"),
            ("two diagnostics", first(error * 2, footer="found 2 errors\n"), 1, "unrelated error"),
            *unrelated,
            ("no end", library + tested, 1, "end of the build"),
            ("two ends", good + end, 1, "unrelated error"),
            ("output after the end", good + "INFO: more\n", 1, "end of the build"),
            ("no footer", first(footer=""), 1, "footer"),
            ("a wrong count", first(footer="found 2 errors\n"), 1, "footer"),
            ("two footers", first(footer="found 1 error\n" * 2), 1, "footer"),
            ("a footer before the actions", "found 1 error\n" + first(footer=""), 1, "footer"),
        )

    accepted = refused = 0
    # A contract that its tactic rejects, and one that rejects in an answer written by hand.
    for source, function, *_ in (CASES[1], CASES[0]):
        code = originals[source].decode("utf-8")
        message, where = expected = rejection_of(source, function, code, answers)
        path, line, column = where.rsplit(":", 2)
        elsewhere = (f"src/other.rt:{line}:{column}", f"{path}:{int(line) + 1}:{column}", f"{path}:{line}:{int(column) + 1}")
        good, wrong = altered(function, message, where, elsewhere)
        for log in good:
            require_only_rejection(subprocess.CompletedProcess([], 1, stdout=log), function, expected)
        for label, log, status, reason in wrong:
            try:
                require_only_rejection(subprocess.CompletedProcess([], status, stdout=log), function, expected)
            except AssertionError as found:
                if reason not in str(found):
                    raise AssertionError(f"canary refused for another reason: {label}: {found}") from None
            else:
                raise AssertionError(f"canary accepted: {label}")
        accepted, refused = accepted + len(good), refused + len(wrong)
    print(f"{refused} altered logs refused, each for its reason; {accepted} good ones accepted", flush=True)


def require_loopback(work):
    """The loopback program passes, and what ran is its proved verdict, with no declared axioms."""
    name = "tests/exchange_loopback"
    completed = subprocess.run(
        ["bazel", "test", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", "--nocache_test_results",
         "--test_output=all", rf"--remote_download_regex=^bazel-out/[^/]+/bin/{name}([.]verdict)?$",
         "//tests:exchange_loopback_test"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1800)
    print(completed.stdout, flush=True)
    if completed.returncode != 0 or completed.stdout.count("\nexited with 0\n") != 1:
        raise AssertionError("the loopback program did not pass")
    program = work / "bazel-bin" / name
    verdict = program.with_name(program.name + ".verdict")
    ledger = verdict.with_name(verdict.name + ".axioms")
    proved = verdict.read_bytes()
    if not proved or program.read_bytes() != proved:
        raise AssertionError("the loopback program is not its verdict")
    if ledger.exists() and ledger.read_bytes():
        raise AssertionError("the loopback verdict declares axioms")


def require_positive(work, what):
    """Both theorems accept the snapshot; its unit tests and its loopback program run as proved."""
    if build(work).returncode != 0:
        raise AssertionError(f"{what} did not prove")
    evidence = {}
    if native.test(work, evidence).returncode != 0:
        raise AssertionError(f"{what} did not pass the native tests")
    require_loopback(work)
    print(f"{what}: proved, native and loopback tests passed: {json.dumps(evidence, sort_keys=True)}", flush=True)


def main():
    snapshot = subprocess.check_output(["git", "archive", "HEAD", "--", *INPUTS, *LOOPBACK], cwd=ROOT, timeout=60)
    with tempfile.TemporaryDirectory(prefix="fang-cors-policy-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        answers = (work / ANSWERS).read_text(encoding="utf-8")
        originals = {source: (work / source).read_bytes() for source, *_ in (*CASES, *EQUIVALENT)}
        canaries(originals, answers)

        def install(source, old, new):
            text = originals[source].decode("utf-8")
            (work / source).write_bytes(replace_one(text, old, new, source).encode("utf-8"))

        def restore():
            for source, content in originals.items():
                (work / source).write_bytes(content)

        try:
            for change in EQUIVALENT:
                install(*change)
            require_positive(work, "the equivalent CORS and whitespace code")
            restore()

            for source, function, old, new, description in CASES:
                install(source, old, new)
                print(f"{function} ({description}): {old!r} -> {new!r}", flush=True)
                expected = rejection_of(source, function, originals[source].decode("utf-8"), answers)
                require_only_rejection(build(work, negative=True), function, expected)
                print(f"both production and test theorem reject {function} at its contract: {description}", flush=True)
                restore()

            require_positive(work, "the restored original")
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
