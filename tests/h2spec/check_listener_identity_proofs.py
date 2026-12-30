"""Check isolated mutations of the actual HTTP/2 identity contracts."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path("src/http2_server/slot_identity.rt")
CASES = [
    (None, None, "if index >= 64 || generation == 0 || generation > MAX_GENERATION", "if generation > MAX_GENERATION || generation == 0 || index >= 64"),
    ("next_generation", "next", "Some(current + 1)", "Some(current)"),
    ("next_generation", "next", "if current >= MAX_GENERATION", "if current > MAX_GENERATION"),
    ("pack", "encoding", "if index >= 64 || generation == 0 || generation > MAX_GENERATION", "if index > 64 || generation == 0 || generation > MAX_GENERATION"),
    ("pack", "encoding", "if index >= 64 || generation == 0 || generation > MAX_GENERATION", "if index >= 64 || generation > MAX_GENERATION"),
    ("pack", "encoding", "if index >= 64 || generation == 0 || generation > MAX_GENERATION", "if index >= 64 || generation == 0 || generation >= MAX_GENERATION"),
    ("pack", "encoding", "generation as u128 * 64", "generation as u128 * 63"),
    ("same_generation", "identity", "if reported == 0 || reported > MAX_GENERATION", "if reported > MAX_GENERATION"),
    ("same_generation", "identity", "else { current <= reported }", "else { current < reported }"),
]


def build(work):
    return subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        timeout=600,
    )


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(ROOT / name, work / name)
        for name in ("src", "proofs", "specs"):
            shutil.copytree(ROOT / name, work / name)
        source = work / SOURCE
        original = source.read_text()
        for helper, clause, before, after in CASES:
            if original.count(before) != 1:
                raise SystemExit(f"Expected one occurrence of {before!r}")
            source.write_text(original.replace(before, after))
            print(f"{helper or 'equivalent control'}: {before} -> {after}", flush=True)
            result = build(work)
            if helper is None:
                if result.returncode != 0:
                    print(result.stdout)
                    raise SystemExit("Equivalent guard rejected")
                print("Equivalent guard accepted", flush=True)
            else:
                expected = f"error: `http2_server-slot_identity-{helper}` has goals that its tactic doesn't prove"
                errors = re.findall(r"^error: .*", result.stdout, re.MULTILINE)
                matches = re.findall(
                    "^" + re.escape(expected) + r"\n +--> src/http2_server/slot_identity\.rt:\d+:\d+$",
                    result.stdout, re.MULTILINE,
                )
                goal = re.search(r"\breturns\S*-clause-" + re.escape(clause) + r"\b", result.stdout)
                failures = [line for line in result.stdout.splitlines()
                            if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
                if (result.returncode != 1 or not matches or len(matches) != len(errors) or not goal
                        or not failures
                        or not all("error executing RattleTheorem command" in line for line in failures)):
                    print(result.stdout)
                    raise SystemExit(f"Expected only targeted theorem rejection for {helper}:{clause}")
                print(matches[0], flush=True)
                print("Rejected at", goal.group(), flush=True)
            source.write_text(original)
        restored = build(work)
        if restored.returncode != 0:
            print(restored.stdout)
            raise SystemExit("Restored candidate failed")
        print("Restored candidate accepted; all eight planted defects rejected", flush=True)


if __name__ == "__main__":
    main()
