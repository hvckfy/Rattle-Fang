"""Hosted-only rejection controls for the slots of a request's typed values.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SLOTS = "src/context/slots.rt"
ANSWERS = "proofs/Lib.antt"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CONTRACT = "context-slots-place"

# A wrong decision in `place`, with its contract and the proofs unchanged.
DEFECTS = (
    ("SLOT_LIMIT: usize = 32;", "SLOT_LIMIT: usize = 33;", "one slot too many"),
    ("SLOT_LIMIT: usize = 32;", "SLOT_LIMIT: usize = 31;", "one slot too few"),
    ("    if len >= SLOT_LIMIT { return Place::Full; }\n", "", "no limit"),
    ("let mut index = 0;", "let mut index = 1;", "first slot not looked at"),
    ("if accepts(&slots[index])", "if !accepts(&slots[index])", "a slot of another type"),
    ("Place::Held(&mut slots[index])", "Place::Held(&mut slots[0])", "always the first slot"),
)

EQUIVALENT = ("    if len >= SLOT_LIMIT { return Place::Full; }\n    Place::Free(slots)\n",
              "    if len < SLOT_LIMIT { return Place::Free(slots); }\n    Place::Full\n")

ERROR = re.compile(r"^error: (.*)\n[ ]+--> (\S+?):(\d+):\d+$", re.MULTILINE)
ACTION = re.compile(
    r"Checking the theorem of (//:fang(?:\.tests)?) failed: .*"
    r"error executing RattleTheorem command \(from _library rule target \1\)")


def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first.
    flags = ["--keep_going"] if negative else []
    command = [
        "bazel", "build", *flags,
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1800,
    )
    print(completed.stdout, flush=True)
    return completed


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique in {SLOTS}")
    return source.replace(old, new, 1)


def rejects_contract(answers):
    """Whether a diagnostic is about the contract of `place`: its goals, or an answer written for one."""
    def accepted(message, path, line):
        if path == ANSWERS:
            heads = re.findall(r"^pub (?!from |ruleset )([^\s:{]+)",
                               "\n".join(answers.splitlines()[:int(line)]), re.MULTILINE)
            return bool(heads) and heads[-1].startswith(CONTRACT + "-")
        return path == SLOTS and message == f"`{CONTRACT}` has goals that its tactic doesn't prove"
    return accepted


def require_rejection(run, description, accepted):
    """The theorems of the library and of the library with its tests both reject, for no other reason."""
    errors = ERROR.findall(run.stdout)
    if (run.returncode != 1 or not errors or len(errors) != len(re.findall(r"^error: ", run.stdout, re.MULTILINE))
            or not all(accepted(*error) for error in errors)):
        raise AssertionError(f"no targeted proof rejection: {description}")
    actions = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    owners = set()
    for index, action in enumerate(actions):
        if action.group() == "ERROR: Build did NOT complete successfully":
            continue
        owner = ACTION.search(action.group())
        end = actions[index + 1].start() if index + 1 < len(actions) else len(run.stdout)
        if not owner or not ERROR.search(run.stdout, action.end(), end):
            raise AssertionError(f"unattributed theorem rejection: {description}")
        owners.add(owner.group(1))
    if owners != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both theorems must reject it: {description}: {sorted(owners)}")


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-context-slots-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        original = (work / SLOTS).read_bytes().decode("utf-8")
        accepted = rejects_contract((work / ANSWERS).read_bytes().decode("utf-8"))

        def write(text):
            (work / SLOTS).write_bytes(text.encode("utf-8"))

        try:
            write(replace_one(original, *EQUIVALENT))
            if build(work).returncode != 0:
                raise AssertionError("equivalent helper did not prove")
            print("equivalent helper accepted", flush=True)

            for old, new, description in DEFECTS:
                write(replace_one(original, old, new))
                print(f"{description}: {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), description, accepted)
                print(f"both production and test theorem reject it: {description}", flush=True)

            write(original)
            if build(work).returncode != 0:
                raise AssertionError("restored original helper did not prove")
            print(f"restored original helper accepted; rejected {len(DEFECTS)} defects", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
