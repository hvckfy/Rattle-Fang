"""Check the Redis slot contracts against one refactoring and isolated defects."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]

# Each change applies to the original source. Only the first must still build.
CASES = [
    (None, "self.closed || !usable", "!usable || self.closed"),
    ("new", "capacity > MAX_POOL_CONNECTIONS", "capacity >= MAX_POOL_CONNECTIONS"),
    ("live", "self.idle.len() + self.leased + self.dialing", "self.idle.len() + self.leased"),
    ("acquire", "return Admission::Exhausted;", "return Admission::Closed;"),
    ("acquire", "self.dialing += 1;", "self.leased += 1;"),
    ("finish_dial", "self.dialing -= 1;", "if connected { self.dialing -= 1; }"),
    ("finish_dial", "self.closed || !connected", "!connected"),
    ("release", "self.closed || !usable", "self.closed"),
    ("close", "self.closed = true;", "self.closed = false;"),
]


def check(work, original, method, before, after):
    if original.count(before) != 1:
        raise SystemExit(f"Expected one occurrence of {before!r}")
    (work / "src/slots.rt").write_text(original.replace(before, after))
    print(f"{method or 'Control'}: {before} -> {after}", flush=True)
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang_redis"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if method is None and run.returncode == 0:
        print("Equivalent guard accepted")
        return
    if run.returncode == 0:
        raise SystemExit(f"Contract gap: accepted the defect in {method}")
    # A syntax error, an unrelated failing proof or a toolchain failure is not a witness.
    diagnostic = re.search(
        rf"^error: `slots-impl-Slots-T-{method}` has goals that its tactic doesn't prove\n"
        r" +--> src/slots\.rt:\d+:\d+$", run.stdout, re.MULTILINE,
    )
    if method is None or run.returncode != 1 or not diagnostic:
        print(run.stdout)
        raise SystemExit("Unexpected build failure")
    print(diagnostic.group())


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(PACKAGE / name, work / name)
        for name in ("src", "proofs", "tests"):
            shutil.copytree(PACKAGE / name, work / name)
        original = (work / "src/slots.rt").read_text()
        for case in CASES:
            check(work, original, *case)


if __name__ == "__main__":
    main()
