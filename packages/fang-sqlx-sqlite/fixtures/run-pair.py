"""One ordinary hosted stock/native compatibility fixture, no app inputs.

Use the current reviewed native fixture and locked stock reference binaries only.
All paths for SQLite are internally allocated in new runner-owned private roots.
Never run against a supplied/real application database, token, or service.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import sys
import tempfile
import time

MAX_OUTPUT = 16384
TIMEOUT = 90
ENGINE = re.compile(rb"SQLITE_ENGINE ([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)\|([0-9A-Za-z .:+_-]{1,160})")
SOURCE_LITERAL = re.compile(r'^const SOURCE_(\d+): &\[u8\] = b(".*");$', re.M)


class FixtureError(Exception):
    """Fixed scope/receipt failure, not raw database or child output."""


def executable(path):
    resolved = Path(path).resolve(strict=True)
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise FixtureError("fixture executable unavailable")
    return resolved


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fixed_inventory():
    package = Path(__file__).resolve().parent.parent
    inventory = json.loads((package / "stock-migration-inventory.json").read_text("ascii"))
    files = inventory["files"]
    matches = SOURCE_LITERAL.findall((package / "src/stock.rt").read_text("ascii"))
    constants = dict(matches)
    if len(files) != 9 or len(matches) != 9 or len(constants) != 9 or sum(f["bytes"] for f in files) != 2986:
        raise FixtureError("fixed stock source inventory mismatch")
    span_count = 0
    for i, record in enumerate(files, 1):
        content = json.loads(constants[str(i)]).encode("ascii")
        blob = hashlib.sha1(f"blob {len(content)}\0".encode("ascii") + content).hexdigest()
        if (len(content) != record["bytes"] or blob != record["git"]
                or hashlib.sha384(content).hexdigest() != record["sha384"]):
            raise FixtureError("fixed stock source digest mismatch")
        start = 0
        for span in record["spans"]:
            end = span["end"]
            if (span["start"] != start or not start < end <= len(content)
                    or hashlib.sha384(content[start:end]).hexdigest() != span["sha384"]):
                raise FixtureError("fixed stock span digest mismatch")
            start = end
            span_count += 1
        if start != len(content):
            raise FixtureError("fixed stock span partition mismatch")
    if span_count != 15:
        raise FixtureError("fixed stock span count mismatch")
    return files


def run(program, mode, directory, new_file):
    database = directory / "fixture.db"
    if stat.S_IMODE(directory.stat().st_mode) != 0o700 or database.is_symlink():
        raise FixtureError("fixture requires owned private database directory")
    if new_file:
        if database.exists():
            raise FixtureError("fixture requires an absent database")
    elif not database.is_file():
        raise FixtureError("fixture requires its stock-created file")

    with subprocess.Popen(
        [str(program), mode, str(database)], cwd=directory,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as process:
        stdout = bytearray()
        stderr = bytearray()
        deadline = time.monotonic() + TIMEOUT
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ, stdout)
                selector.register(process.stderr, selectors.EVENT_READ, stderr)
                while selector.get_map():
                    remain = deadline - time.monotonic()
                    if remain <= 0:
                        raise FixtureError("stock fixture timed out")
                    events = selector.select(remain)
                    if not events:
                        raise FixtureError("stock fixture timed out")
                    for key, _ in events:
                        result = key.data
                        part = os.read(key.fd, min(4096, MAX_OUTPUT - len(result) + 1))
                        if not part:
                            selector.unregister(key.fileobj)
                            continue
                        result.extend(part)
                        if len(result) > MAX_OUTPUT:
                            raise FixtureError("stock fixture output too large")
            if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise FixtureError("stock fixture failed")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    if not database.is_file() or database.is_symlink():
        raise FixtureError("stock fixture did not retain its owned file")
    raw = bytes(stdout)
    header, separator, logical = raw.partition(b"\n")
    engine = ENGINE.fullmatch(header)
    if not separator or engine is None or not logical:
        raise FixtureError("invalid stock fixture receipt")
    return raw, logical, engine.group(1).decode("ascii")


def uuid_hex(marker):
    value = bytearray(16)
    value[6] = 0x70
    value[8] = 0x80
    value[15] = marker
    return value.hex()


def store_line(marker, identity, idx):
    return (
        f"STORE {uuid_hex(identity)} {uuid_hex(identity + 10)} {uuid_hex(identity + 20)} "
        f"{idx} {9007199254740993 + idx} v1 fixture synthetic fixture-cek {marker}"
    ).encode("ascii")


def check_receipt(logical, records, prefix, store_count, with_sources=False):
    lines = logical.splitlines()
    if not logical.endswith(b"\n"):
        raise FixtureError("truncated stock fixture receipt")
    if with_sources:
        expected = [
            f'SOURCE {f["version"]} {f["description"]} {f["sha384"]}'.encode("ascii")
            for f in records
        ]
        if lines[:9] != expected:
            raise FixtureError("actual stock SQLx resolver checksum mismatch")
        lines = lines[9:]
    if not lines:
        raise FixtureError("missing stock catalog observation")
    match = re.fullmatch(rb"CATALOG ([0-9a-f]{2,256}) ([0-9a-f]{2,2048})", lines[0])
    if match is None:
        raise FixtureError("invalid actual stock catalog observation")
    index = bytes.fromhex(match.group(1).decode("ascii"))
    sql = bytes.fromhex(match.group(2).decode("ascii"))
    if index != b"sqlite_autoindex__sqlx_migrations_1" or not sql:
        raise FixtureError("stock intrinsic PK catalog identity mismatch")
    # Keep precisely the observed raw CREATE text. This does not invent an
    # expected normalized string; native checks the reviewed fixed shape and
    # all stock/native phases must independently agree on the real text.
    catalog = lines[0]
    expected_ledger = [
        f'LEDGER {f["version"]} {f["description"]} 1 {f["sha384"]}'.encode("ascii")
        for f in records[:prefix]
    ]
    expected_store = [f"STORE_COUNT {store_count}".encode("ascii")]
    if store_count >= 1:
        expected_store.append(store_line(7, 1, 1))
    if store_count == 2:
        expected_store.append(store_line(8, 2, 2))
    if lines[1:] != expected_ledger + expected_store + [b"STOCK_SQLITE_COMPLETE"]:
        raise FixtureError("stock migration ledger or ordinary receipt mismatch")
    return catalog


def main():
    if len(sys.argv) != 3:
        raise FixtureError("expected native and stock reference executables only")
    native, reference = (executable(arg) for arg in sys.argv[1:])
    native_hash, reference_hash = digest(native), digest(reference)
    if native == reference or native_hash == reference_hash:
        raise FixtureError("stock/native executables must differ")
    records = fixed_inventory()
    receipts = []
    observed_catalog = None

    with tempfile.TemporaryDirectory(prefix="fixed-stock-sqlite-", dir=os.environ["RUNNER_TEMP"]) as temporary:
        root = Path(temporary)
        full_native = root / "full-native"
        full_stock = root / "full-stock"
        upgrade_native = root / "upgrade-native"
        upgrade_stock = root / "upgrade-stock"
        rollback = root / "rollback"
        for directory in (full_native, full_stock, upgrade_native, upgrade_stock, rollback):
            directory.mkdir(mode=0o700)

        plan = [
            (reference, "prepare-empty", full_native, True, 0, 0, True),
            (native, "empty", full_native, False, 9, 0, False),
            (reference, "validate-empty", full_native, False, 9, 0, False),
            (reference, "stock-full", full_stock, True, 9, 0, False),
            (reference, "prepare-prefix8", upgrade_native, True, 8, 2, False),
            (native, "prefix8", upgrade_native, False, 9, 1, False),
            (native, "complete-retained", upgrade_native, False, 9, 1, False),
            (reference, "validate-retained", upgrade_native, False, 9, 1, False),
            (reference, "prepare-prefix8", upgrade_stock, True, 8, 2, False),
            (reference, "stock-upgrade", upgrade_stock, False, 9, 1, False),
            (reference, "prepare-rollback", rollback, True, 0, 0, False),
            (native, "rollback", rollback, False, 0, 0, False),
        ]
        for program, mode, directory, new_file, prefix, count, sources in plan:
            print("Running fixed stock fixture phase:", mode, flush=True)
            raw, logical, engine = run(program, mode, directory, new_file)
            if program == native and engine != "3.55.0":
                raise FixtureError("unexpected native SQLite engine version")
            catalog = check_receipt(logical, records, prefix, count, sources)
            if observed_catalog is None:
                observed_catalog = catalog
            elif catalog != observed_catalog:
                raise FixtureError("actual stock/native catalog observation changed")
            receipts.append((mode, raw))

        if digest(native) != native_hash or digest(reference) != reference_hash:
            raise FixtureError("fixture executable changed during execution")
        # Only bounded public migration metadata and synthetic ordinary
        # records, no private paths, raw stderr, or actual application data.
        print("Native executable SHA-256:", native_hash, flush=True)
        print("Stock executable SHA-256:", reference_hash, flush=True)
        for mode, raw in receipts:
            print("Fixture phase:", mode, flush=True)
            print(raw.decode("ascii"), end="", flush=True)
    print("All five owned stock/native database directories removed.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except FixtureError as err:
        raise SystemExit(str(err)) from None
    except (OSError, ValueError, UnicodeError, KeyError, subprocess.SubprocessError):
        raise SystemExit("ordinary fixed stock SQLite execution refused") from None
