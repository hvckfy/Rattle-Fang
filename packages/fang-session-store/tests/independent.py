"""Hosted-only independent finite oracle for the optional store boundary.

All inputs/rows are public synthetic values. No database or credential
source is used, no token/digest/row data is printed. The concrete
authoritative transaction remains a different acceptance lane.
"""
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

MAX = (1 << 63) - 1
UMAX = (1 << 64) - 1
COUNT_ROWS = ((-1, 1), (1, -1), (2, 1), (0, 0), (1, 2), (1024, 2048), (MAX, MAX))
ISSUE_ROWS = (
    (0, 0, 0, 0, 0, 0, 0),
    (0, 1, 0, 0, 0, 0, 0),
    (1, 1, 1, 1, 1, 1, 1),
    (10, 5, 1, 2, 5, 9, 9),
    (10, 5, 1, 2, 5, 9, 10),
    (10, 5, 2, 1, 5, 9, 9),
    (10, 5, -1, 2, 5, 9, 9),
    (10, 5, 0, 0, -1, 9, 9),
    (MAX - 1, 2, 0, 0, MAX, MAX, MAX),
    (MAX - 1, 1, MAX - 1, MAX - 1, MAX, 1, 1),
)
CAP = 400_000
FIXED_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C", "TZ": "UTC"}


def expected():
    # The oracle uses Python's unbounded integer arithmetic and observes
    # prospective results, independently of native branch order or casts.
    yield "P typed-profiles Y"
    for now in (0, 1, 7, 8, MAX - 1, MAX, MAX + 1):
        for floor in (-1, 0, 1, 7, 8, MAX - 1, MAX):
            row = ("T", now, floor, "Y", now) if 0 <= floor <= now <= MAX else ("T", now, floor, "N")
            yield " ".join(map(str, row))
    for epoch in (-1, 0, 1, MAX - 1, MAX):
        row = ("E", epoch, "Y", epoch + 1) if 0 <= epoch < MAX else ("E", epoch, "N")
        yield " ".join(map(str, row))
    for account, total in COUNT_ROWS:
        for selected in (0, 1, 2, 1024, 1025, UMAX):
            for limit in (0, 1, 2, 1024, 1025):
                allowed = 0 <= account <= total <= MAX and 0 < selected <= limit <= 1024 and selected <= account
                args = ("C", account, total, selected, limit)
                row = (*args, "Y", account - selected, total - selected) if allowed else (*args, "N")
                yield " ".join(map(str, row))
    for account_cap in (0, 1, 2, MAX):
        for total_cap in (0, 1, 3, MAX):
            for limit in (0, 1, 10, MAX):
                for now, lifetime, account, total, epoch, revision, current in ISSUE_ROWS:
                    args = ("I", account_cap, total_cap, limit, now, lifetime, account, total, epoch, revision, current)
                    allowed = (
                        0 < account_cap <= total_cap <= MAX and 0 < limit <= MAX
                        and 0 <= account <= total <= MAX
                        and account + 1 <= account_cap and total + 1 <= total_cap
                        and 0 <= epoch <= MAX and 0 <= revision == current <= MAX
                        and 0 <= now and 0 < lifetime <= limit and now + lifetime <= MAX
                    )
                    row = (*args, "Y", now, now + lifetime, limit, epoch, account + 1, total + 1) if allowed else (*args, "N")
                    yield " ".join(map(str, row))


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def validate(returncode, diagnostics, actual, wanted):
    require(returncode == 0, "oracle program status")
    require(len(actual) <= CAP and len(diagnostics) <= CAP, "oracle output bound")
    require(not diagnostics, "oracle unexpected diagnostic")
    require(actual == wanted, "oracle exact ordered rows")


def controls(wanted):
    rows = wanted.splitlines(keepends=True)
    cases = (
        (1, b"", wanted, "oracle program status"),
        (0, b"unexpected", wanted, "oracle unexpected diagnostic"),
        (0, b"", b"".join(rows[1:]), "oracle exact ordered rows"),
        (0, b"", wanted + rows[0], "oracle exact ordered rows"),
        (0, b"", b"X" + wanted[1:], "oracle exact ordered rows"),
        (0, b"", b"".join([rows[1], rows[0], *rows[2:]]), "oracle exact ordered rows"),
        (0, b"", b"X" * (CAP + 1), "oracle output bound"),
        (0, b"X" * (CAP + 1), wanted, "oracle output bound"),
    )
    for status, err, out, category in cases:
        try:
            validate(status, err, out, wanted)
        except AssertionError as error:
            require(str(error) == category, "wrong oracle control refusal")
        else:
            raise AssertionError("corrupt oracle control accepted")
    validate(0, b"", wanted, wanted)
    return len(cases)


def invoke(argv):
    import resource

    def finite_output():
        resource.setrlimit(resource.RLIMIT_FSIZE, (CAP + 1, CAP + 1))

    with tempfile.TemporaryDirectory(prefix="session-store-oracle-") as directory, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        run = subprocess.run(argv, cwd=directory, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                             env=FIXED_ENV, timeout=30, check=False, preexec_fn=finite_output)
        out.seek(0)
        err.seek(0)
        return run.returncode, err.read(CAP + 1), out.read(CAP + 1)


def main(executable):
    require(os.environ.get("GITHUB_ACTIONS") == "true", "hosted only")
    path = Path(executable)
    require(path.is_file() and not path.is_symlink() and stat.S_ISREG(path.lstat().st_mode)
            and path.stat().st_mode & 0o111, "wrong exact materialized independent program")
    rows = list(expected())
    wanted = ("\n".join(rows) + "\n").encode("ascii")
    require(len(rows) == 905 and len(wanted) <= CAP, "independent oracle scope changed")
    # Actual cap control runs only in dedicated hosted CI.
    status, _, actual = invoke([sys.executable, "-I", "-c",
        "import os; os.write(1, b'X' * 400002); os.write(1, b'X')"])
    require(status != 0 and len(actual) == CAP + 1, "oracle process output cap not exercised")
    count = controls(wanted)
    before = path.stat()
    status, err, actual = invoke([str(path.resolve(strict=True))])
    after = path.stat()
    require((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns), "independent executable changed")
    validate(status, err, actual, wanted)
    print(f"oracle controls: {count} corrupt outputs refused; real file cap refused")
    print(f"session store observation oracle: {len(rows)} exact rows, SHA-256 {hashlib.sha256(actual).hexdigest()}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: independent.py EXECUTABLE")
    try:
        main(sys.argv[1])
    except (AssertionError, OSError, subprocess.SubprocessError) as error:
        # Only known local fixed assertion categories, never process output,
        # arbitrary paths or raw diagnostic text.
        if isinstance(error, AssertionError):
            raise SystemExit(str(error)) from None
        raise SystemExit("independent oracle operation refused") from None
