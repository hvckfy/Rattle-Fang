"""Hosted-only rejection controls for the production HTTP/2 numeric helpers.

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


ROOT = Path(__file__).resolve().parents[2]
BOUNDS = Path("src/http2_frame/bounds.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("length24", "65536 * (high as u64)", "65535 * (high as u64)"),
    ("stream31", "let first = high % 128;", "let first = high;"),
    ("frame_end", "if payload > 16777215 { return None; }",
     "if payload >= 16777215 { return None; }"),
    ("frame_end", "if end > available { return None; }",
     "if end - 1 > available { return None; }"),
)
EQUIVALENT = ("if end > available { return None; }",
              "if available < end { return None; }")


def build(directory):
    command = [
        "bazel", "build",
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
        r"^error: `http2_frame-bounds-" + re.escape(name) + "`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/http2_frame/bounds\.rt:\d+:\d+$"
    )
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
    failures = [line for line in run.stdout.splitlines()
                if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
    if (run.returncode != 1 or not matches or len(matches) != len(errors)
            or not failures
            or not all("Checking the theorem of //:fang.tests failed:" in line
                       and "error executing RattleTheorem command" in line for line in failures)):
        raise AssertionError(f"no targeted production proof rejection for {name}")


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-http2-frame-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        bounds = work / BOUNDS
        original = bounds.read_bytes().decode("utf-8")
        try:
            bounds.write_bytes(replace_one(original, *EQUIVALENT).encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("equivalent guard did not prove")
            print("equivalent frame_end guard accepted", flush=True)
            for name, old, new in CASES:
                bounds.write_bytes(replace_one(original, old, new).encode("utf-8"))
                print(f"{name}: {old!r} -> {new!r}", flush=True)
                require_rejection(build(work), name)
                print(f"targeted production proof rejects {name}: {old!r}", flush=True)
                bounds.write_bytes(original.encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("restored original bounds did not prove")
            print("restored original bounds accepted", flush=True)
        finally:
            bounds.write_bytes(original.encode("utf-8"))
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
