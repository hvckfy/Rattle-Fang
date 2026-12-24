"""Check that the pinned compiler rejects specific production codec defects.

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
CODEC = Path("src/codec.rt")
CASES = (
    ("decode_digit", "byte <= b'9'", "byte < b'9'"),
    ("encode_digit", "if digit < 10", "if digit < 9"),
    ("decode_pair", "(high_value as u16) * 16", "(high_value as u16) * 15"),
    ("encode_pair", "(encode_digit(high), encode_digit(low))",
        "(encode_digit(low), encode_digit(high))"),
    ("parse_fixed", "separator_1 != b'-' || separator_2 != b'-'",
        "separator_2 != b'-'"),
    ("parse_compact_fixed", "parse_fixed([compact_0, compact_1,", "parse_fixed([compact_0, compact_0,"),
    ("parse_braced_fixed", "close_brace != b'}'", "close_brace != b']'"),
    ("parse_urn_fixed", "prefix_0 != b'u'", "prefix_0 != b'U'"),
    ("parse_compatible", "parse_braced_fixed(fixed)", "None"),
    ("format_uuid", "digit_7, b'-',", "digit_7, b'_',"),
    ("version_nibble", "octet / 16", "octet / 8"),
    ("variant_class", "if octet < 128", "if octet < 127"),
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
            # Positive control: equivalently reorder digit predicates.
            codec.write_text(replace_one(original, "byte >= b'0' && byte <= b'9'",
                                         "byte <= b'9' && byte >= b'0'"),
                             encoding="utf-8")
            if build(root).returncode != 0:
                raise AssertionError("equivalent predicate did not prove")
            for name, old, new in CASES:
                codec.write_text(replace_one(original, old, new), encoding="utf-8")
                run = build(root)
                # A crash, syntax error, unrelated crate failure or timeout does
                # not establish that the specific semantic contract caught a defect.
                diagnostic = (
                    r"^error: `codec-" + re.escape(name)
                    + r"` has goals that its tactic doesn't prove\n[ ]+--> src/codec\.rt:\d+:\d+$"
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
                raise AssertionError("restored original codec did not prove")
        finally:
            codec.write_text(original, encoding="utf-8")
            subprocess.run(["bazel", "shutdown"], cwd=root, check=False, timeout=60)


if __name__ == "__main__":
    main()
