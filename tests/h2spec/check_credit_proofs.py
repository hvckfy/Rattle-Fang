"""Check HTTP/2 credit contracts on isolated edits to the production Fang crate."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Each edit starts from the same source. Only the first preserves the contract.
CASES = [
    (None, "bytes == 0 || bytes > self.owed as usize", "bytes > self.owed as usize || bytes == 0"),
    ("Receive-charge", "self.owed += wire_bytes as u16;", "self.owed += 0;"),
    ("Receive-data", "return Charge::Closed;", "stream.charge(wire_bytes); return Charge::Closed;"),
    ("Receive-data", "return Charge::StreamLimit;", "self.restore(wire_bytes, true); return Charge::StreamLimit;"),
    ("Receive-restore", "!eligible || bytes == 0", "bytes == 0"),
    ("Receive-restore", "self.owed -= bytes as u16;", "self.owed -= 0;"),
    ("StreamWindow-adjusted", "if next as usize > MAX_WINDOW { return None; }", ""),
    ("StreamWindow-adjusted", "self.balance as i64 + (next as i64 - self.initial as i64)", "next as i64"),
    ("StreamWindow-adjusted", "if balance > MAX_WINDOW", "if balance < 0 || balance > MAX_WINDOW"),
    ("StreamWindow-update", "increment == 0 || increment as usize > MAX_WINDOW {", "increment as usize > MAX_WINDOW {"),
    ("Outbound-update", "> MAX_WINDOW - self.window", ">= MAX_WINDOW - self.window"),
    ("Outbound-allowance", "cap.min(MAX_FRAME)", "cap"),
    ("Outbound-select", "self.id != 0 || id == 0", "id == 0"),
    ("Outbound-start", "self.window -= self.bytes;", "self.window -= 0;"),
    ("Outbound-start", "stream.balance -= self.bytes as i32;", "stream.balance -= 0;"),
    ("Outbound-abandon", "if self.id == 0 || self.started { return false;", "if self.id == 0 { return false;"),
    ("Outbound-finish", "if !self.started { return None;", "if self.id == 0 { return None;"),
    ("Outbound-remove", "if id != self.id { return true;", "if id == 0 { return true;"),
]


def check(work, method):
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if run.returncode == 0:
        if method is not None:
            raise SystemExit(f"Accepted the defect in {method}")
        print("Equivalent guard accepted")
        return
    if method is not None and run.returncode == 1:
        # The crate and its test build may both report the same failed goal.
        # Reject other diagnostics, syntax errors and unrelated build failures.
        expected = f"error: `http2_credit-impl-{method}` has goals that its tactic doesn't prove"
        errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
        matches = re.findall(
            "^" + re.escape(expected) + r"\n +--> src/http2_credit\.rt:\d+:\d+$",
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
            shutil.copyfile(ROOT / name, work / name)
        for name in ("src", "proofs", "specs"):
            shutil.copytree(ROOT / name, work / name)
        source = work / "src/http2_credit.rt"
        original = source.read_text()
        for method, before, after in CASES:
            if original.count(before) != 1:
                raise SystemExit(f"Expected one occurrence of {before!r}")
            print(f"{method or 'Control'}: {before} -> {after}", flush=True)
            source.write_text(original.replace(before, after))
            check(work, method)


if __name__ == "__main__":
    main()
