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
from check_head_lines_proofs import (
    ANSWERS, ERROR, INPUTS, ROOT, build, enclosing, replace_one, require_rejection)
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
FOOTER = re.compile(r"^found \d+ errors?$", re.MULTILINE)
# An error line of another form than the compiler's `error: ` and Bazel's `ERROR: `, or a crash.
UNRELATED = re.compile(
    r"^(?!error: |ERROR: )[ \t]*(?:(?i:error:|fatal(?: error)?:|internal (?:compiler )?error\b|segmentation fault\b"
    r"|killed\b|traceback \(most recent call last\):|thread .+ panicked at\b))", re.MULTILINE)


def contract_of(source, function, answers):
    """The contract of `function` rejects, or a step of the answer written for one of its goals."""
    message = f"`{function}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        if path == ANSWERS:
            return (enclosing(answers, line) or "").startswith(function + "-")
        return found == message and path == source
    return accepted


def require_only_rejection(run, name, accepted):
    """The shared check, and the output has nothing but the two rejections and the end of the build.

    Each theorem action fails once with the compiler's exit status for a
    refused proof. Its diagnostics are at different places, and one footer
    after them has their number. The build's failure is the last line.
    """
    require_rejection(run, name, accepted)
    text = run.stdout
    if UNRELATED.search(text):
        raise AssertionError(f"unrelated error or crash for {name}")
    failures = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    if [failure.group() for failure in failures].count(TERMINAL) != 1 or not text.rstrip().endswith("\n" + TERMINAL):
        raise AssertionError(f"missing, repeated or early end of the build for {name}")
    if len(failures) != 3 or not all(REJECTED.fullmatch(failure.group()) for failure in failures[:-1]):
        raise AssertionError(f"not one plain rejection by each theorem action for {name}")
    attributed = 0
    for failure, following in zip(failures, failures[1:]):
        block = text[failure.end():following.start()]
        errors, footers = list(ERROR.finditer(block)), list(FOOTER.finditer(block))
        if len({error.groups() for error in errors}) != len(errors):
            raise AssertionError(f"repeated diagnostic for {name}")
        expected = f"found {len(errors)} error" + ("" if len(errors) == 1 else "s")
        if [footer.group() for footer in footers] != [expected] or footers[0].start() < errors[-1].end():
            raise AssertionError(f"missing, wrong or misplaced footer for {name}")
        attributed += len(errors)
    if attributed != len(ERROR.findall(text)) or len(FOOTER.findall(text)) != 2:
        raise AssertionError(f"diagnostic or footer outside the two actions for {name}")


def canaries():
    """Altered logs that the check must refuse, each for its own reason. No compiler runs."""
    source, function, _, _, _ = CASES[1]
    accepted = contract_of(source, function, "")
    error = f"error: `{function}` has goals that its tactic doesn't prove\n  --> {source}:25:1\n"
    elsewhere, end = error.replace(":25:1", ":26:1"), TERMINAL + "\n"

    def action(owner, body=error, footer="found 1 error\n", status=1):
        return (f"ERROR: /tmp/work/BUILD.bazel:3:15: Checking the theorem of {owner} failed: (Exit {status}): rattle "
                f"failed: error executing RattleTheorem command (from _library rule target {owner}) rattle\n"
                + body + footer)

    library, tested = action("//:fang"), action("//:fang.tests")
    good = library + tested + end

    def check(log, code=1):
        require_only_rejection(subprocess.CompletedProcess([], code, stdout=log), function, accepted)

    for log in (good, tested + library + end, action("//:fang", error + elsewhere, "found 2 errors\n") + tested + end):
        check(log)
    refused = (
        ("the build passes", good, 0, "no targeted proof rejection"),
        ("another file", good.replace(source, "src/other.rt", 1), 1, "no targeted proof rejection"),
        ("another function", good.replace(function, "cors-lists-has", 1), 1, "no targeted proof rejection"),
        ("another action", action("//:other") + good, 1, "unattributed"),
        ("only the test theorem", tested + end, 1, "both production and test theorem"),
        ("only the production theorem", library + end, 1, "both production and test theorem"),
        ("one action twice", library + good, 1, "not one plain rejection"),
        ("a crash status", action("//:fang", status=139) + tested + end, 1, "not one plain rejection"),
        ("a panic", library + "thread 'main' panicked at prover\n" + tested + end, 1, "unrelated error"),
        ("a fatal error", "fatal: out of memory\n" + good, 1, "unrelated error"),
        ("another error form", "Error: disk full\n" + good, 1, "unrelated error"),
        ("no end", library + tested, 1, "end of the build"),
        ("two ends", good + end, 1, "end of the build"),
        ("output after the end", good + "INFO: more\n", 1, "end of the build"),
        ("no footer", action("//:fang", footer="") + tested + end, 1, "footer"),
        ("a wrong count", action("//:fang", footer="found 2 errors\n") + tested + end, 1, "footer"),
        ("two footers", action("//:fang", footer="found 1 error\n" * 2) + tested + end, 1, "footer"),
        ("a diagnostic after the footer", library + elsewhere + tested + end, 1, "footer"),
        ("one diagnostic twice", action("//:fang", error * 2, "found 2 errors\n") + tested + end, 1, "repeated"),
        ("a diagnostic before the actions", error + good, 1, "outside the two actions"),
        ("a footer before the actions", "found 1 error\n" + good, 1, "outside the two actions"),
    )
    for label, log, code, reason in refused:
        try:
            check(log, code)
        except AssertionError as found:
            if reason not in str(found):
                raise AssertionError(f"canary refused for another reason: {label}: {found}") from None
        else:
            raise AssertionError(f"canary accepted: {label}")
    print(f"{len(refused)} altered logs refused, each for its reason; 3 good ones accepted", flush=True)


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
    canaries()
    snapshot = subprocess.check_output(["git", "archive", "HEAD", "--", *INPUTS, *LOOPBACK], cwd=ROOT, timeout=60)
    with tempfile.TemporaryDirectory(prefix="fang-cors-policy-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        answers = (work / ANSWERS).read_text(encoding="utf-8")
        originals = {source: (work / source).read_bytes() for source, *_ in (*CASES, *EQUIVALENT)}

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
                require_only_rejection(build(work, negative=True), function, contract_of(source, function, answers))
                print(f"both production and test theorem reject {function} at its contract: {description}", flush=True)
                restore()

            require_positive(work, "the restored original")
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
