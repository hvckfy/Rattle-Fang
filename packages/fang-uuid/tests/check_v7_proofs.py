"""Check that the pinned compiler rejects specific production UUIDv7 layout defects.

Only the hosted CI invokes this mutation probe. Every edit is isolated in a
temporary copy; the checked-out source and proof specifications remain unchanged.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
CODEC = Path("src/v7.rt")
CASES = (
    ("split_byte", "(value % 256) as u8", "(value % 255) as u8"),
    ("layout_fields", "112 + random_a_high as u8", "96 + random_a_high as u8"),
    ("layout_fields", "128 + random_7 as u8", "64 + random_7 as u8"),
    ("layout_fields", "[time_a, time_b, time_c, time_d, time_e, time_f, version_byte, random_a_low,",
        "[time_b, time_a, time_c, time_d, time_e, time_f, version_byte, random_a_low,"),
    ("layout_fields", "version_byte, random_a_low,", "version_byte, 0,"),
    ("layout_fields", "random_b_g, random_b_h]", "random_b_h, random_b_g]"),
    ("layout", "rand_a >= 4096", "rand_a >= 4095"),
    ("layout", "unix_ms >= 281_474_976_710_656", "unix_ms >= 281_474_976_710_655"),
    ("layout", "rand_b >= 4_611_686_018_427_387_904", "rand_b >= 4_611_686_018_427_387_903"),
    ("timestamp", "version_byte / 16 != 7", "version_byte / 16 != 6"),
    ("timestamp", "variant_byte / 64 != 2", "variant_byte / 64 != 1"),
    ("timestamp", "+ time_e as u64) * 256", "+ time_e as u64) * 255"),
)


def build(directory):
    command = [
        "bazel", "build",
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang_uuid",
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
    with tempfile.TemporaryDirectory(prefix="fang-uuid-proof-") as directory:
        root = Path(directory)
        for name in (".bazelversion", "MODULE.bazel", "BUILD.bazel"):
            shutil.copyfile(PACKAGE / name, root / name)
        for name in ("src", "specs", "proofs"):
            shutil.copytree(PACKAGE / name, root / name)
        codec = root / CODEC
        original = codec.read_text(encoding="utf-8")
        try:
            # Positive control: equivalently reorder the two random-field rejection predicates.
            codec.write_text(replace_one(original, "rand_a >= 4096 || rand_b >= 4_611_686_018_427_387_904",
                                         "rand_b >= 4_611_686_018_427_387_904 || rand_a >= 4096"),
                             encoding="utf-8")
            if build(root).returncode != 0:
                raise AssertionError("equivalent predicate did not prove")
            for name, old, new in CASES:
                codec.write_text(replace_one(original, old, new), encoding="utf-8")
                run = build(root)
                # A crash, syntax error, unrelated crate failure or timeout does
                # not establish that the specific semantic contract caught a defect.
                diagnostic = (
                    r"^error: `v7-" + re.escape(name)
                    + r"` has goals that its tactic doesn't prove\n[ ]+--> src/v7\.rt:\d+:\d+$"
                )
                errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
                matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
                failures = [line for line in run.stdout.splitlines()
                            if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
                if (run.returncode != 1 or not matches or len(matches) != len(errors)
                        or not failures
                        or not all("error executing RattleTheorem command" in line for line in failures)):
                    raise AssertionError(f"no targeted proof rejection for {name}")
                print(f"targeted production proof rejects {name}", flush=True)
            codec.write_text(original, encoding="utf-8")
            if build(root).returncode != 0:
                raise AssertionError("restored original UUIDv7 did not prove")
        finally:
            codec.write_text(original, encoding="utf-8")
            subprocess.run(["bazel", "shutdown"], cwd=root, check=False, timeout=60)


if __name__ == "__main__":
    main()
