"""Bounded readiness and diagnostic log helpers for the isolated Strike harness."""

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


MAX_DIAGNOSTIC_BYTES = 4096
DIAGNOSTIC_TRUNCATED = f"[Strike stderr truncated: last {MAX_DIAGNOSTIC_BYTES} bytes]\n"
DIAGNOSTIC_UNAVAILABLE = "[Strike stderr tail unavailable]\n"


def diagnostic_tail(stream) -> str:
    """Read the bounded tail of the caller's already-open diagnostic file."""
    end = stream.seek(0, 2)
    start = max(0, end - MAX_DIAGNOSTIC_BYTES)
    stream.seek(start)
    count = end - start
    data = stream.read(count)
    if len(data) != count:
        raise OSError("diagnostic file changed during tail read")
    decoded = data.decode("utf-8", errors="replace")
    safe = "".join(char if char in "\n\t" or char.isprintable() else "\ufffd"
                   for char in decoded)
    return (DIAGNOSTIC_TRUNCATED if start else "") + safe


def display_diagnostic_tail(stream, output, fallback):
    """Best-effort display only; never replace the result of the smoke test."""
    try:
        output.write(diagnostic_tail(stream))
        output.flush()
    except Exception:
        try:
            fallback.write(DIAGNOSTIC_UNAVAILABLE)
            fallback.flush()
        except Exception:
            pass


def close_diagnostic(stream):
    """Close an owned diagnostic handle without replacing a smoke result."""
    try:
        stream.close()
    except Exception:
        pass
