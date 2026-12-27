"""Pure readiness-record classification for the isolated Strike harness."""

MAX_RECORD_BYTES = 128
FANG_PREFIX = b"READY "
STRIKE_PREFIX = b"strike: listening on http://127.0.0.1:"
PREFIXES = {"fang": FANG_PREFIX, "strike": STRIKE_PREFIX}


def parse_record(record: bytes, kind: str) -> tuple[str, int | None]:
    """Classify one bounded record without I/O or startup side effects."""
    if kind not in PREFIXES:
        raise ValueError("unknown readiness record kind")
    if len(record) > MAX_RECORD_BYTES:
        return "too_long", None
    if not record.endswith(b"\n"):
        return "incomplete", None
    line = record[:-1]
    if line.endswith(b"\r"):
        line = line[:-1]
    prefix = PREFIXES[kind]
    if not line.startswith(prefix):
        return "unrelated", None
    if b"\n" in line or b"\r" in line:
        return "invalid", None
    digits = line[len(prefix):].rstrip(b" \t")
    if not digits or not digits.isdigit():
        return "invalid", None
    port = int(digits)
    if not 1 <= port <= 65535:
        return "invalid", None
    return "ready", port

READ_CHUNK_BYTES = 4096


class ReadyRecords:
    """Collect complete records from ordinary bounded text pieces."""

    def __init__(self, kind: str):
        if kind not in PREFIXES:
            raise ValueError("unknown readiness record kind")
        self.kind = kind
        self.pending = bytearray()
        self.discarding_diagnostic = False

    def feed(self, chunk: bytes) -> int | None:
        for value in chunk:
            if self.discarding_diagnostic:
                if value == 10:
                    self.discarding_diagnostic = False
                continue
            self.pending.append(value)
            if len(self.pending) > MAX_RECORD_BYTES:
                if self.pending.startswith(PREFIXES[self.kind]):
                    raise ValueError("readiness record exceeds limit")
                self.pending.clear()
                self.discarding_diagnostic = value != 10
                continue
            if value != 10:
                continue
            status, port = parse_record(bytes(self.pending), self.kind)
            self.pending.clear()
            if status == "ready":
                return port
            if status == "invalid":
                raise ValueError("invalid readiness record")
        return None


class ReadinessLog:
    """Read bounded additions to a file owned by the CI startup caller."""

    def __init__(self, kind: str):
        self.offset = 0
        self.records = ReadyRecords(kind)

    def read(self, source) -> int | None:
        with source.open("rb") as stream:
            stream.seek(self.offset)
            chunk = stream.read(READ_CHUNK_BYTES)
        self.offset += len(chunk)
        return self.records.feed(chunk)
