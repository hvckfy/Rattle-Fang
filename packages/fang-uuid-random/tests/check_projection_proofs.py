"""Check the exact production UUIDv7 entropy projection with isolated source mutations."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
CODEC = Path("src/entropy_fields.rt")
CASES = (
    ("(a % 16) as u16", "(a % 15) as u16"),
    ("(a % 16) as u16", "(a % 32) as u16"),
    ("(c % 64) as u64", "(c % 63) as u64"),
    ("(c % 64) as u64", "(c % 128) as u64"),
    ("* 256 + b as u16", "* 256 + a as u16"),
    ("+ d as u64) * 256 + e as u64", "+ e as u64) * 256 + d as u64"),
    ("+ g as u64) * 256 + h as u64", "+ g as u64) * 255 + h as u64"),
    ("* 256 + j as u64", "* 256 + i as u64"),
)


def build(directory):
    command = [
        "bazel", "build",
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--@fang_openssl_backend//:mode=system",
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang_uuid_random",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=600,
    )
    print(completed.stdout, flush=True)
    return completed


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def main():
    # A disposable sibling retains the exact reviewed relative local-path
    # overrides for the real UUID and provider modules. They are never edited.
    with tempfile.TemporaryDirectory(prefix="fang-uuid-projection-", dir=PACKAGE.parent) as directory:
        root = Path(directory)
        for name in (".bazelrc", ".bazelversion", "MODULE.bazel", "BUILD.bazel"):
            shutil.copyfile(PACKAGE / name, root / name)
        for name in ("src", "specs", "proofs"):
            shutil.copytree(PACKAGE / name, root / name)
        codec = root / CODEC
        original = codec.read_text(encoding="utf-8")
        try:
            codec.write_text(replace_one(original, "((a % 16) as u16) * 256 + b as u16",
                                         "b as u16 + ((a % 16) as u16) * 256"),
                             encoding="utf-8")
            if build(root).returncode != 0:
                raise AssertionError("equivalent projection did not prove")
            for old, new in CASES:
                codec.write_text(replace_one(original, old, new), encoding="utf-8")
                run = build(root)
                diagnostic = (
                    r"^error: `entropy_fields-unpack` has goals that its tactic doesn't prove\n"
                    r"[ ]+--> src/entropy_fields\.rt:\d+:\d+$"
                )
                errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
                matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
                failures = [line for line in run.stdout.splitlines()
                            if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
                if (run.returncode != 1 or not matches or len(matches) != len(errors)
                        or not failures
                        or not all("error executing RattleTheorem command" in line
                                   and re.search(r"Checking the theorem of //:fang_uuid_random(?:\.tests)? failed:", line)
                                   for line in failures)):
                    raise AssertionError(f"no targeted projection proof rejection for {old!r}")
                print(f"targeted production projection proof rejects {old!r} -> {new!r}", flush=True)
            codec.write_text(original, encoding="utf-8")
            if build(root).returncode != 0:
                raise AssertionError("restored original entropy projection did not prove")
        finally:
            codec.write_text(original, encoding="utf-8")
            subprocess.run(["bazel", "shutdown"], cwd=root, check=False, timeout=60)


if __name__ == "__main__":
    main()
