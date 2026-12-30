"""Hosted-only rejection controls for typed text input and input error reports.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import importlib.util
import io
from pathlib import Path
import runpy
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
VALUES = "src/text_input/values.rt"
UNSIGNED = "src/protocol/unsigned.rt"
REPORT = "src/input_error/report.rt"
SUMMARY = "src/json_record/summary.rt"
THEOREMS = "proofs/InputErrors.antt"

# A wrong decision in one function, with the specification unchanged. The
# contract of that function must reject it, and nothing else may fail.
CONTRACTS = (
    (VALUES, "text_input-values-optional",
     "            if found.is_some() { return Err(refused(InputErrorKind::Duplicate, name)); }\n", "",
     "the last of several values wins"),
    (VALUES, "text_input-values-all", "found.push(named(name, pair.1.as_slice()));",
     "found.push(named(name, pair.0.as_slice()));", "the key is returned as the value"),
    (VALUES, "text_input-values-field", "refused(InputErrorKind::Missing, name)",
     "refused(InputErrorKind::Duplicate, name)", "an absent name is a duplicate"),
    (VALUES, "text_input-values-boolean",
     "    Err(refused(InputErrorKind::WrongType, value.name.as_slice()))\n}",
     "    Err(refused(InputErrorKind::WrongType, value.value.as_slice()))\n}", "an error holds the submitted value"),
    (UNSIGNED, "protocol-unsigned-parse_u64", "                None => None,\n", "                None => Some(n),\n",
     "a digit past the range is dropped"),
    (REPORT, "input_error-report-keep", "errors.len() < ERROR_LIMIT", "errors.len() <= ERROR_LIMIT",
     "one error past the limit"),
    (REPORT, "input_error-report-several", "if !is_rule(error.kind) { only_rules = false; }",
     "only_rules = is_rule(error.kind);", "the last error decides the status"),
    (REPORT, "input_error-report-code", '"out_of_range"', '"wrong_type"', "two kinds share a code"),
    (SUMMARY, "json_record-summary-describe", 'Some(("duplicate", Some(*name)))', 'Some(("duplicate", None))',
     "a record error without its field"),
)

# The contracts follow the constant, so only the theorems that state the limit as a number can reject this.
# `first_errors_are_kept` follows from this lemma, where the induction meets the limit.
LIMIT = (REPORT, "const ERROR_LIMIT: usize = 32;", "const ERROR_LIMIT: usize = 33;")
LIMIT_THEOREM = "room_is_filled"

EQUIVALENT = (UNSIGNED, "if byte < b'0' || byte > b'9'", "if b'0' > byte || b'9' < byte")


def shared_checks():
    """The build and the attribution of its errors, which the request-head controls define."""
    path = ROOT / "tests/check_head_lines_proofs.py"
    spec = importlib.util.spec_from_file_location("check_head_lines_proofs", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    checks = shared_checks()
    # The native run that the readiness identity controls define: every listed test of the crate reports ok,
    # the harness is byte for byte its proved verdict, and no axiom is declared.
    native = runpy.run_path(str(ROOT / "tests/readiness_identity/check_proofs.py"))["test"]
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *checks.INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-text-input-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        theorems = (work / THEOREMS).read_text(encoding="utf-8")

        def with_edit(name, old, new, run):
            """Run something on the sources with one edit, and undo the edit."""
            path = work / name
            original = path.read_bytes()
            edited = checks.replace_one(original.decode("utf-8"), old, new, name)
            path.write_bytes(edited.encode("utf-8"))
            print(f"{name}: {old!r} -> {new!r}", flush=True)
            try:
                return run()
            finally:
                path.write_bytes(original)

        def rejected():
            return checks.build(work, negative=True)

        def accepted(what):
            if checks.build(work).returncode != 0:
                raise AssertionError(f"{what} did not prove")
            evidence = {}
            if native(work, evidence=evidence).returncode != 0:
                raise AssertionError(f"{what} did not pass the native tests")
            print(f"{what} proved, and all {evidence['native_roster']['test_count']} native tests passed", flush=True)

        try:
            with_edit(*EQUIVALENT, lambda: accepted("equivalent digit check"))

            for name, function, old, new, description in CONTRACTS:
                message = f"`{function}` has goals that its tactic doesn't prove"
                checks.require_rejection(
                    with_edit(name, old, new, rejected), function,
                    lambda found, path, line: found == message and path == name)
                print(f"both production and test theorem reject {function}: {description}", flush=True)

            owners = checks.require_rejection(
                with_edit(*LIMIT, rejected), LIMIT_THEOREM, lambda found, path, line: path == THEOREMS)
            for owner, errors in owners.items():
                lemmas = {checks.enclosing(theorems, int(line)) for _, _, line in errors}
                if LIMIT_THEOREM not in lemmas:
                    raise AssertionError(f"{LIMIT_THEOREM} did not reject in {owner}: {sorted(map(str, lemmas))}")
            print(f"both production and test theorem reject a larger limit in {LIMIT_THEOREM}", flush=True)

            accepted("restored sources")
            print(f"rejected {len(CONTRACTS)} contract defects and a larger limit", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
