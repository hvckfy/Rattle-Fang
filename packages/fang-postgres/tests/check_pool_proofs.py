"""Exercise the production slot contracts in an isolated copy of the package."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]

# Only the first edit preserves the contract. Each edit starts from pristine source.
CASES = [
    (None, "!idle || !timely { return None;", "!timely || !idle { return None;"),
    ("new", "capacity > MAX_CONNECTIONS", "capacity >= MAX_CONNECTIONS"),
    ("live", "self.idle.len() + self.leased + self.reserved", "self.idle.len() + self.leased"),
    ("acquire", "self.reserved += 1;", "self.leased += 1;"),
    ("publish", "!idle || !timely { return None;", "!idle { return None;"),
    ("publish", "!idle || !timely { return None;", "!timely { return None;"),
    ("recycle", "!discarded || !idle || !timely", "!idle || !timely"),
    ("recycle", "!discarded || !idle || !timely", "!discarded || !timely"),
    ("recycle", "!discarded || !idle || !timely", "!discarded || !idle"),
    ("refund", "self.reserved -= 1;\n        true", "self.reserved -= 0;\n        true"),
    ("retire", "self.leased -= 1;\n        true", "self.leased -= 0;\n        true"),
    ("publish", "pending.active = false;\n        self.reserved -= 1;\n        self.leased", "self.reserved -= 1;\n        self.leased"),
    ("recycle", "held.active = false;\n        self.leased -= 1;\n        self.idle", "self.leased -= 1;\n        self.idle"),
    ("refund", "if !pending.active || self.reserved == 0 {", "if self.reserved == 0 {"),
    ("retire", "if !held.active || self.leased == 0 {", "if self.leased == 0 {"),
]


def build(work, expected=None):
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang_postgres"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if expected is None and run.returncode == 0:
        print("Equivalent guard accepted")
        return
    if expected is not None and run.returncode == 1:
        # Refuse an unrelated tool failure, syntax error or wrong method.
        hit = re.search("^error: " + re.escape(expected) + r"\n +--> src/slots\.rt:\d+:\d+$",
                        run.stdout, re.MULTILINE)
        if hit:
            print(hit.group())
            return
    print(run.stdout)
    raise SystemExit("Expected " + (expected or "a successful control build"))


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(PACKAGE / name, work / name)
        for name in ("src", "specs", "proofs", "tests"):
            shutil.copytree(PACKAGE / name, work / name)
        source = work / "src/slots.rt"
        original = source.read_text()
        for method, old, new in CASES:
            if original.count(old) != 1:
                raise SystemExit(f"Expected one occurrence of {old!r}")
            print(f"{method or 'Control'}: {old!r} -> {new!r}", flush=True)
            source.write_text(original.replace(old, new))
            build(work, f"`slots-impl-Slots-T-{method}` has goals that its tactic doesn't prove" if method else None)
        source.write_text(original)
        (work / "proofs/Invariants.antt").rename(work / "omitted.antt")
        build(work, "a type whose invariant depends on a type parameter's values needs `slots-Slots-is_parametric`")


if __name__ == "__main__":
    main()
