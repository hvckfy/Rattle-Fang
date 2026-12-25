"""Hosted exact scalar queue controls; no unrelated failure is a witness."""
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
SOURCE = Path("src/queue_policy.rt")
LIBRARY = "fang_password"
CASES = (
    ("slot_limit", "workers > 8", "workers >= 8"),
    ("slot_limit", "queued < 1", "queued < 2"),
    ("slot_limit", "queued > MAX_QUEUED", "queued >= MAX_QUEUED"),
    ("slot_limit", "Some(workers as usize + queued)", "Some(queued)"),
    ("valid_budget", "1 <= bytes && bytes <= MAX_CREDENTIAL_BYTES", "0 <= bytes && bytes <= MAX_CREDENTIAL_BYTES"),
    ("valid_budget", "bytes <= MAX_CREDENTIAL_BYTES", "bytes < MAX_CREDENTIAL_BYTES"),
    ("queue_room", "queued < maximum", "queued <= maximum"),
    ("charge", "sum > limit as u128", "sum >= limit as u128"),
    ("charge", "let sum = used as u128 + offered as u128;", "let sum = used as u128;"),
    ("refund", "amount > used", "amount >= used"),
    ("refund", "Some(used - amount)", "Some(used)"),
    ("next_generation", "current == u64::MAX", "current >= u64::MAX - 1"),
    ("same_generation", "current == requested", "current <= requested"),
)
EQUIVALENT = ("sum > limit as u128", "(limit as u128) < sum")


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError("ambiguous semantic queue mutation anchor")
    return source.replace(old, new, 1)


def build(root, negative=False):
    args = ["bazel", "build", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
            "--@fang_openssl_backend//:mode=isolated", "--sandbox_default_allow_network=false",
            "--color=no", "--curses=no"]
    if negative:
        args.append("--keep_going")
    args.extend(["//:" + LIBRARY, "//:" + LIBRARY + ".tests"])
    run = subprocess.run(args, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, timeout=900)
    print(run.stdout, flush=True)
    return run


def require_rejection(run, name):
    diagnostic = (r"^error: `queue_policy-" + re.escape(name)
                  + r"` has goals that its tactic doesn't prove\n[ ]+--> src/queue_policy\.rt:\d+:\d+$")
    matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    if run.returncode != 1 or not matches or len(matches) != len(errors):
        raise AssertionError("missing exact semantic queue rejection for " + name)
    owners = set()
    action_errors = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    for i, error in enumerate(action_errors):
        if error.group() == "ERROR: Build did NOT complete successfully":
            continue
        owner = re.search(r"Checking the theorem of (//:" + re.escape(LIBRARY)
                          + r"(?:\.tests)?) failed: .*error executing RattleTheorem command "
                            r"\(from _library rule target \1\)", error.group())
        end = action_errors[i+1].start() if i+1 < len(action_errors) else len(run.stdout)
        if not owner or not re.search(diagnostic, run.stdout[error.end():end], re.MULTILINE):
            raise AssertionError("unattributed theorem/action rejection for " + name)
        owners.add(owner.group(1))
    if owners != {"//:" + LIBRARY, "//:" + LIBRARY + ".tests"}:
        raise AssertionError("both actual production and test theorem owners must reject " + name)


def main():
    with tempfile.TemporaryDirectory(prefix="fang-password-queue-policy-") as directory:
        root = Path(directory)
        archive = subprocess.run(["git", "archive", "HEAD"], cwd=REPO, check=True,
                                 stdout=subprocess.PIPE, timeout=60).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(root, filter="data")
        package = root / "packages" / "fang-password"
        source = package / SOURCE
        original = source.read_text(encoding="utf-8")
        try:
            source.write_text(replace_one(original, *EQUIVALENT), encoding="utf-8")
            if build(package).returncode != 0:
                raise AssertionError("equivalent exact queue bound did not prove")
            print("Equivalent queue charge accepted", flush=True)
            source.write_text(original, encoding="utf-8")
            for name, old, new in CASES:
                source.write_text(replace_one(original, old, new), encoding="utf-8")
                require_rejection(build(package, negative=True), name)
                print("Both production and test theorem reject " + name + ": " + new, flush=True)
                source.write_text(original, encoding="utf-8")
            if build(package).returncode != 0 or source.read_text(encoding="utf-8") != original:
                raise AssertionError("restored positive queue proof failed")
            print("Restored original queue predicates accepted", flush=True)
        finally:
            source.write_text(original, encoding="utf-8")
            subprocess.run(["bazel", "shutdown"], cwd=package, check=False, timeout=60)


if __name__ == "__main__":
    main()
