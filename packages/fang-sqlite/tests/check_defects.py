"""Hosted-only controls: planted defects must fail for their own reason.

The proof must reject a defect in src/charge.rt. The probe must reject a
defect in how `Statement::collect` obtains and uses the row width.
"""

import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
CHARGE = Path("src/charge.rt")
WRAPPER = Path("src/lib.rt")
PROOF_CASES = (
    ("add_row", "ROW_OVERHEAD + columns * CELL_OVERHEAD", "ROW_OVERHEAD + 2 * CELL_OVERHEAD"),
    ("add_row", "columns > MAX_COLUMNS", "columns >= MAX_COLUMNS"),
    ("add_row", "charged > MAX_RESULT_CHARGE - overhead", "charged >= MAX_RESULT_CHARGE - overhead"),
    ("add_payload", "length > MAX_VALUE_BYTES", "length >= MAX_VALUE_BYTES"),
    ("add_payload", "charged > MAX_RESULT_CHARGE - length", "charged >= MAX_RESULT_CHARGE - length"),
)
EQUIVALENT = ("ROW_OVERHEAD + columns * CELL_OVERHEAD", "columns * CELL_OVERHEAD + ROW_OVERHEAD")

# Edits to the wrapper and the two values that the failed probe check reports.
PROBE_CASES = (
    ("width read before the first step",
     (("let mut columns: usize = 0;", "let columns = self.columns()?;"),
      ("            if rows.is_empty() { columns = self.columns()?; }\n", "")),
     '[[Integer(1), Text("x")]]', '[[Integer(1), Text("x"), Integer(7)]]'),
    ("charge for fewer cells than returned",
     (("charge::add_row(charged, columns)", "charge::add_row(charged, 2)"),),
     "Ok(7)", "Err(Limit)"),
)


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def build(package, target="//:fang_sqlite"):
    run = subprocess.run(
        ["bazel", "build", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", target],
        cwd=package, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900,
    )
    print(run.stdout, flush=True)
    return run


def require_rejection(run, name):
    """Only the contract of `name` fails, and only in the theorem action."""
    diagnostic = (r"^error: `charge-" + re.escape(name)
                  + r"` has goals that its tactic doesn't prove\n[ ]+--> src/charge\.rt:\d+:\d+$")
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
    failures = [line for line in run.stdout.splitlines()
                if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
    if (run.returncode != 1 or not matches or len(matches) != len(errors) or not failures
            or not all("error executing RattleTheorem command" in line for line in failures)):
        raise AssertionError(f"no targeted proof rejection for {name}")


def require_probe_failure(package, name, left, right):
    if build(package, "//:sqlite_probe").returncode != 0:
        raise AssertionError(f"the probe did not build: {name}")
    with tempfile.TemporaryDirectory(prefix="fang-sqlite-probe-") as directory:
        database = Path(directory) / "items.db"
        link = Path(directory) / "link.db"
        link.symlink_to(database)
        run = subprocess.run([package / "bazel-bin/sqlite_probe", database, link],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
    print(run.stdout, flush=True)
    if run.returncode == 0 or f"left: {left}\n right: {right}" not in run.stdout:
        raise AssertionError(f"the probe did not reject: {name}")


def main():
    with tempfile.TemporaryDirectory(prefix="fang-sqlite-charge-") as directory:
        package = Path(directory)
        archive = subprocess.run(["git", "archive", "HEAD"], cwd=PACKAGE, check=True,
                                 stdout=subprocess.PIPE, timeout=60).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(package, filter="data")
        source = package / CHARGE
        original = source.read_text(encoding="utf-8")
        wrapper = package / WRAPPER
        wrapper_original = wrapper.read_text(encoding="utf-8")
        try:
            source.write_text(replace_one(original, *EQUIVALENT), encoding="utf-8")
            if build(package).returncode != 0:
                raise AssertionError("equivalent sum was rejected")
            for name, old, new in PROOF_CASES:
                source.write_text(replace_one(original, old, new), encoding="utf-8")
                require_rejection(build(package), name)
                print(f"the proof rejects {new!r} in {name}", flush=True)
            source.write_text(original, encoding="utf-8")
            if build(package).returncode != 0:
                raise AssertionError("restored source was rejected")
            for name, edits, left, right in PROBE_CASES:
                changed = wrapper_original
                for old, new in edits:
                    changed = replace_one(changed, old, new)
                wrapper.write_text(changed, encoding="utf-8")
                require_probe_failure(package, name, left, right)
                print(f"the probe rejects: {name}", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=package, check=False, timeout=60)


if __name__ == "__main__":
    main()
