"""Exercise the production full-name contract in a temporary copy of the plugin."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
PROTOBUF = PLUGIN.parents[1] / "packages/fang-protobuf"
EXPECTED = "error: `names-join` has goals that its tactic doesn't prove"

# Each edit starts from the same input. Only the first preserves the contract.
CASES = [
    (True, "if scope.is_empty() { 0 } else { scope.len() + 1 }",
           "if !scope.is_empty() { scope.len() + 1 } else { 0 }"),
    (False, "scope.len() + 1", "scope.len()"),
    (False, "name.len() >= FULL_NAME_LIMIT - prefix", "name.len() > FULL_NAME_LIMIT - prefix"),
    (False, "prefix >= FULL_NAME_LIMIT ||", "prefix >= FULL_NAME_LIMIT - 1 ||"),
    (False, "full.push('.');", ""),
]


def check(work, valid):
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         f"--override_module=fang_protobuf={PROTOBUF}", "//:protoc_gen_rattle"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if valid and run.returncode == 0:
        print("Equivalent prefix accepted")
        return
    if not valid and run.returncode == 1:
        # Reject syntax errors, unrelated goals and infrastructure failures.
        errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
        matches = re.findall("^" + re.escape(EXPECTED) + r"\n +--> src/names\.rt:\d+:\d+$",
                             run.stdout, re.MULTILINE)
        failures = [line for line in run.stdout.splitlines()
                    if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
        if (matches and len(matches) == len(errors) and failures
                and all("error executing RattleTheorem command" in line for line in failures)):
            print(matches[0])
            return
    print(run.stdout)
    raise SystemExit("Unexpected build result")


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(PLUGIN / name, work / name)
        for name in ("src", "specs", "proofs"):
            shutil.copytree(PLUGIN / name, work / name)
        source = work / "src/names.rt"
        original = source.read_text()
        for valid, before, after in CASES:
            if original.count(before) != 1:
                raise SystemExit(f"Expected one occurrence of {before!r}")
            print(f"{'Control' if valid else 'Defect'}: {before!r} -> {after!r}", flush=True)
            source.write_text(original.replace(before, after))
            check(work, valid)


if __name__ == "__main__":
    main()
