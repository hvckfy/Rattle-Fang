"""Check the packet size contracts against one refactoring and isolated defects."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
DEPENDENCIES = ("fang-tls-openssl", "fang-openssl-backend")
SOURCE = "src/size.rt"

# Each change applies to the original source. Only the first must still build.
CASES = [
    (None, "if total > MAX_PACKET as u128 { return None; }\n    Some(total as usize)",
     "if total <= MAX_PACKET as u128 { return Some(total as usize); }\n    None"),
    ("length_encoded", "length <= 250", "length <= 251"),
    ("length_encoded", "length <= 65535", "length < 65535"),
    ("length_encoded", "length <= MAX_VALUE", "length <= MAX_VALUE + 1"),
    ("length_encoded", "Some(length + 3)", "Some(length + 2)"),
    ("packet_with", "total > MAX_PACKET as u128", "total > MAX_PACKET as u128 + 1"),
    ("packet_with", "total > MAX_PACKET as u128", "total >= MAX_PACKET as u128"),
    ("packet_with", "used as u128 + added as u128", "used as u128"),
]


def build(work):
    return subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--@fang_openssl_backend//:mode=system", "//:fang_mysql"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


def check(work, original, function, before, after):
    if original.count(before) != 1:
        raise SystemExit(f"Expected one occurrence of {before!r}")
    (work / SOURCE).write_text(original.replace(before, after))
    print(f"{function or 'Control'}: {before!r} -> {after!r}", flush=True)
    run = build(work)
    if function is None:
        if run.returncode:
            print(run.stdout)
            raise SystemExit("Equivalent guard rejected")
        print("Equivalent guard accepted")
        return
    if run.returncode == 0:
        raise SystemExit(f"Contract gap: accepted the defect in {function}")
    # A syntax error, an unrelated failing proof or a toolchain failure is not a witness.
    diagnostic = re.search(
        rf"^error: `size-{function}` has goals that its tactic doesn't prove\n +--> src/size\.rt:\d+:\d+$",
        run.stdout, re.MULTILINE,
    )
    if run.returncode != 1 or not diagnostic:
        print(run.stdout)
        raise SystemExit("Unexpected build failure")
    print(diagnostic.group())


def main():
    with tempfile.TemporaryDirectory() as directory:
        for name in (PACKAGE.name, *DEPENDENCIES):
            shutil.copytree(PACKAGE.parent / name, Path(directory) / name,
                            ignore=shutil.ignore_patterns("bazel-*"))
        work = Path(directory) / PACKAGE.name
        original = (work / SOURCE).read_text()
        try:
            for case in CASES:
                check(work, original, *case)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False)


if __name__ == "__main__":
    main()
