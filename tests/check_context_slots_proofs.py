"""Hosted-only rejection controls for the slots of a request's typed values.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import importlib.util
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
READINESS = ROOT / "tests/readiness_identity/check_proofs.py"

# The tests of the typed values, which the native run of an accepted helper has to include.
TESTS = (
    "fang::context::tests::an_empty_store_has_no_value",
    "fang::context::tests::a_full_store_rejects_a_new_type_and_keeps_every_value",
    "fang::context::tests::replacement_in_a_full_store_changes_one_value",
    "fang::context::tests::replacement_leaves_room_for_the_last_type",
    "fang::buffered_transport_tests::repeated_transport_gives_each_exchange_empty_request_values",
)

# What a refusal says: its message, the file, and the text there that it points at.
GOALS = (f"`{CONTRACT}` has goals that its tactic doesn't prove", SLOTS, "pub(super) fn place<")
UNPROVED = ("list a lemma about the terms that it did not look into, or the instance that you need, `grind (h a)`"
            " — `grind` found no proof.")
FREE, HELD = "Place::Free(slots)", "if !accepts(&slots[index])"


def no_goal(clause):
    goal = f"{CONTRACT}-returns-then-accepts-clause-{clause}-goal"
    return (f"`needs.{goal}`: module `Rattle.fang.crate.needs` has no `{goal}`", ANSWERS, f"needs.{goal}")


# A wrong decision in `place`, with its contract and the proofs unchanged: the edit, every diagnostic of the
# refusal, and every goal that is left with the line that it is for. Nothing else may be reported. The negated
# predicate also renames the goals of its branch, so the answers written for them are refused by name.
DEFECTS = (
    ("one slot too many", "SLOT_LIMIT: usize = 32;", "SLOT_LIMIT: usize = 33;",
     (GOALS,), (("returns-clause-lends", FREE),)),
    ("one slot too few", "SLOT_LIMIT: usize = 32;", "SLOT_LIMIT: usize = 31;",
     (GOALS,), (("returns-then-len-ge31-clause-lends", "if len >= SLOT_LIMIT"),)),
    ("no limit", "    if len >= SLOT_LIMIT { return Place::Full; }\n", "",
     (GOALS,), (("returns-clause-lends", FREE),)),
    ("first slot not looked at", "let mut index = 0;", "let mut index = 1;",
     (GOALS,), (("loop-index-init", "while index < len"),)),
    ("a slot of another type", "if accepts(&slots[index])", HELD,
     (("record `needs.context-slots-place-known-10` has no field `if-accepts` (did you mean `accepts`?)", ANSWERS,
       ".if-accepts.is known.accepts.ensures.value known.loop-index"),
      no_goal("lends"), no_goal("answers"), GOALS),
     (("returns-then-not-accepts-clause-answers", HELD),)),
    ("always the first slot", "Place::Held(&mut slots[index])", "Place::Held(&mut slots[0])",
     ((UNPROVED, ANSWERS, "grind known.element-value-2.is, grind known.end-value"),
      (UNPROVED, ANSWERS, "grind known.end-value"),
      (UNPROVED, ANSWERS, "grind (known.element-value.is, known.element-value-2.is)")), ()),
)

EQUIVALENT = ("    if len >= SLOT_LIMIT { return Place::Full; }\n    Place::Free(slots)\n",
              "    if len < SLOT_LIMIT { return Place::Free(slots); }\n    Place::Full\n")

ERROR = re.compile(r"^error: (.*)\n[ ]+--> (\S+?):(\d+):(\d+)$", re.MULTILINE)
GOAL = re.compile(r"^    goal (\S+), line (\d+) : ", re.MULTILINE)
ACTION = re.compile(
    r"Checking the theorem of (//:fang(?:\.tests)?) failed: \(Exit 1\): .*"
    r"error executing RattleTheorem command \(from _library rule target \1\)")
END = "ERROR: Build did NOT complete successfully"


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


def readiness_checker():
    """The checker of the readiness controls, whose native check is the same for any snapshot of the library."""
    spec = importlib.util.spec_from_file_location("readiness_checks", READINESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require_acceptance(work, readiness, what):
    """The helper proves, and the harness built from that very proof passes every listed native test.

    The readiness checker binds the verdict to its theorems, compares the
    published program with it byte for byte, requires an empty axiom ledger
    and requires that exactly the tests of Bazel's own list ran.
    """
    if build(work).returncode != 0:
        raise AssertionError(f"{what} helper did not prove")
    evidence = {}
    completed = readiness.test(work, evidence=evidence)
    if completed.returncode != 0 or not evidence["publication"]["byte_equal"] or evidence["declared_axiom_ledger"]:
        raise AssertionError(f"{what} helper did not pass the native tests")
    missing = [name for name in TESTS if len(re.findall(rf"^ok[ \t]+{name}$", completed.stdout, re.MULTILINE)) != 1]
    if missing:
        raise AssertionError(f"{what} helper ran without {missing}")
    print(f"{what} helper accepted, with {evidence['native_roster']['test_count']} native tests", flush=True)


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique in {SLOTS}")
    return source.replace(old, new, 1)


def place_of(text, anchor):
    """The line and column of an anchor, which occurs once."""
    if text.count(anchor) != 1:
        raise AssertionError(f"diagnostic anchor {anchor!r} is not unique")
    before = text[:text.index(anchor)]
    return before.count("\n") + 1, len(before) - (before.rfind("\n") + 1) + 1


def expected_refusal(files, diagnostics, goals):
    """The diagnostics and goals of one refusal, with each anchor at its place in these files."""
    errors = [(message, path, *place_of(files[path], anchor)) for message, path, anchor in diagnostics]
    return sorted(errors), sorted((goal, place_of(files[SLOTS], anchor)[0]) for goal, anchor in goals)


def require_refusal(output, returncode, description, expected):
    """The theorems of the library and of the library with its tests each report this refusal and nothing else."""
    starts = list(re.finditer(r"^ERROR: .*", output, re.MULTILINE))
    if returncode != 1 or not starts or starts[-1].group() != END:
        raise AssertionError(f"the build did not end in a refusal: {description}")
    owners, reported = [], 0
    for start, following in zip(starts, starts[1:]):
        owner = ACTION.search(start.group())
        if not owner:
            raise AssertionError(f"unattributed refusal: {description}")
        section = output[start.end():following.start()]
        errors = sorted((message, path, int(line), int(column))
                        for message, path, line, column in ERROR.findall(section))
        goals = sorted((goal, int(line)) for goal, line in GOAL.findall(section))
        count = len(errors)
        if (errors, goals) != expected or f"\nfound {count} error{'s' * (count != 1)}\n" not in section:
            raise AssertionError(f"{owner.group(1)} refuses for another reason: {description}: {errors} {goals}")
        owners.append(owner.group(1))
        reported += count
    if sorted(owners) != ["//:fang", "//:fang.tests"]:
        raise AssertionError(f"each theorem must refuse it once: {description}: {owners}")
    if len(re.findall(r"^error", output, re.MULTILINE)) != reported:
        raise AssertionError(f"a diagnostic is outside both theorems: {description}")


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-context-slots-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        original = (work / SLOTS).read_bytes().decode("utf-8")
        answers = (work / ANSWERS).read_bytes().decode("utf-8")
        readiness = readiness_checker()

        def write(text):
            (work / SLOTS).write_bytes(text.encode("utf-8"))

        try:
            write(replace_one(original, *EQUIVALENT))
            require_acceptance(work, readiness, "equivalent")

            for description, old, new, diagnostics, goals in DEFECTS:
                mutated = replace_one(original, old, new)
                expected = expected_refusal({SLOTS: mutated, ANSWERS: answers}, diagnostics, goals)
                write(mutated)
                print(f"{description}: {old!r} -> {new!r}", flush=True)
                run = build(work, negative=True)
                require_refusal(run.stdout, run.returncode, description, expected)
                print(f"both production and test theorem refuse it, at {expected}: {description}", flush=True)

            write(original)
            require_acceptance(work, readiness, "restored original")
            print(f"refused {len(DEFECTS)} defects", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
