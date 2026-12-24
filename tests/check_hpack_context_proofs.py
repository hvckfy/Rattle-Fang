"""Hosted-only semantic rejection controls for production HPACK context contracts.

Each mutation is isolated in a temporary snapshot of the exact candidate.
Only acceptance/rejection by the pinned named Rattle theorem actions counts.
"""
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CONTEXT = Path("src/hpack_context.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("field_cost", "Some(name + value + FIELD_OVERHEAD)", "Some(name + value)", "missing entry charge"),
    ("impl-Table-dynamic", "self.entries.len() - 1 - offset]", "offset]", "wrong index order"),
    ("impl-Decoder-prepare", "self.block.extend_from_bytes(part);", "", "missing buffered fragment"),
    ("impl-Decoder-push", "                self.poison();\n                Err(error)", "                Err(error)", "missing poison on final error"),
    ("never_index", ' || name.eq_ignore_ascii_case(b"set-cookie")', "", "missed sensitive name"),
    ("append_literal_prefix", "output.push((index - 15) as u8)", "output.push((index - 14) as u8)", "incorrect saturated literal prefix"),
)
EQUIVALENT = ("if index > 61", "if 61 < index")


def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    flags = ["--keep_going"] if negative else []
    command = [
        "bazel", "build", *flags,
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    return completed


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def require_rejection(run, name):
    diagnostic = (
        r"^error: `hpack_context-" + re.escape(name) + "`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/hpack_context\.rt:\d+:\d+$"
    )
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
    if run.returncode != 1 or not matches or len(matches) != len(errors):
        raise AssertionError(f"no targeted production proof rejection for {name}")

    # Attribute a matching semantic diagnostic to each actual theorem action.
    # An unrelated Bazel error, compiler crash or failure confined to the
    # generated test crate cannot stand in for the shared library rejection.
    action_errors = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    owners = set()
    for index, error in enumerate(action_errors):
        if error.group() == "ERROR: Build did NOT complete successfully":
            continue
        owner = re.search(
            r"Checking the theorem of (//:fang(?:\.tests)?) failed: .*"
            r"error executing RattleTheorem command \(from _library rule target \1\)",
            error.group(),
        )
        end = action_errors[index + 1].start() if index + 1 < len(action_errors) else len(run.stdout)
        if not owner or not re.search(diagnostic, run.stdout[error.end():end], re.MULTILINE):
            raise AssertionError(f"unattributed theorem/action rejection for {name}")
        owners.add(owner.group(1))
    if owners != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")



def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-hpack-context-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        context = work / CONTEXT
        original = context.read_bytes().decode("utf-8")
        try:
            if build(work).returncode != 0:
                raise AssertionError("clean HPACK context did not prove")
            print("clean HPACK context accepted", flush=True)
            context.write_bytes(replace_one(original, *EQUIVALENT).encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("equivalent context guard did not prove")
            print("equivalent HPACK context guard accepted", flush=True)
            for name, old, new, description in CASES:
                context.write_bytes(replace_one(original, old, new).encode("utf-8"))
                print(f"{name} ({description}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), name)
                print(f"both production and test theorem reject {name}: {description}", flush=True)
                context.write_bytes(original.encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("restored original context did not prove")
            print("restored original HPACK context accepted", flush=True)
        finally:
            context.write_bytes(original.encode("utf-8"))
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
