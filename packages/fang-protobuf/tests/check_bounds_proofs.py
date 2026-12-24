"""Exercise the production Protobuf bounds contracts in a temporary package."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]

# Each edit starts from the same input. Only the first preserves its contract.
CASES = [
    (None, "count > rest.len()", "rest.len() < count"),
    ("input", "bytes.len() > MAX_MESSAGE_BYTES", "bytes.len() >= MAX_MESSAGE_BYTES"),
    ("consume", "*rest = suffix;\n    Ok(bytes)", "*rest = suffix;\n    Ok(suffix)"),
    ("consume", "*rest = suffix;", "*rest = bytes;"),
    ("consume", "count > rest.len()", "count >= rest.len()"),
    ("delimited", "size > MAX_MESSAGE_BYTES as u64", "size > MAX_MESSAGE_BYTES as u64 + 1"),
    ("delimited", "consume(rest, size as usize)", "consume(rest, 0)"),
    ("text", "Err(_) => Err(Error::Utf8)", 'Err(_) => Ok("")'),
    ("child", "Ok(depth + 1)", "Ok(depth)"),
    ("impl-Groups-new", "inherited: depth, stack", "inherited: 0, stack"),
    ("impl-Groups-enter", ">= MAX_DEPTH - self.inherited", ">= MAX_DEPTH"),
    ("impl-Groups-leave", "self.stack.pop() != Some(number)", "self.stack.pop() == None"),
    ("impl-Groups-leave", "Ok(self.stack.is_empty())", "Ok(true)"),
    ("append", "bytes.len() > room - prefix.len()", "bytes.len() > room"),
    ("append", "out.extend_from_bytes(tag);\n    out.extend_from_bytes(prefix);",
               "out.extend_from_bytes(prefix);\n    out.extend_from_bytes(tag);"),
    ("append", "out.extend_from_bytes(bytes);", ""),
    ("append", "if tag.len() > room { return", "if tag.len() > room { out.extend_from_bytes(tag); return"),
]


def check(work, method):
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang_protobuf"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if run.returncode == 0:
        if method is not None:
            raise SystemExit(f"Accepted the defect in bounds-{method}")
        print("Equivalent guard accepted")
        return
    if method is not None and run.returncode == 1:
        # The library and its test build can report the same failed proof.
        # Reject syntax errors, unrelated goals and infrastructure failures.
        expected = f"error: `bounds-{method}` has goals that its tactic doesn't prove"
        errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
        matches = re.findall(
            "^" + re.escape(expected) + r"\n +--> src/bounds\.rt:\d+:\d+$",
            run.stdout, re.MULTILINE,
        )
        failures = [line for line in run.stdout.splitlines()
                    if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
        if (matches and len(matches) == len(errors) and failures
                and all("error executing RattleTheorem command" in line for line in failures)):
            print(matches[0])
            return
    print(run.stdout)
    raise SystemExit("Unexpected build failure")


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(PACKAGE / name, work / name)
        for name in ("src", "proofs", "tests"):
            shutil.copytree(PACKAGE / name, work / name)
        if (PACKAGE / "specs").is_dir():
            shutil.copytree(PACKAGE / "specs", work / "specs")
        source = work / "src/bounds.rt"
        original = source.read_text()
        for method, before, after in CASES:
            if original.count(before) != 1:
                raise SystemExit(f"Expected one occurrence of {before!r}")
            print(f"{method or 'Control'}: {before!r} -> {after!r}", flush=True)
            source.write_text(original.replace(before, after))
            check(work, method)


if __name__ == "__main__":
    main()
