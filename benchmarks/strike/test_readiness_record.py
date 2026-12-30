"""Ordinary text-only readiness record controls."""

from contextlib import ExitStack
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location(
    "strike_readiness_record", Path(__file__).with_name("readiness_record.py")
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("readiness parser source unavailable")
READINESS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(READINESS)


class ReadinessRecordTests(unittest.TestCase):
    def test_existing_formats(self):
        for kind, prefix in (
            ("fang", b"READY "),
            ("strike", b"strike: listening on http://127.0.0.1:"),
        ):
            with self.subTest(kind=kind):
                self.assertEqual(
                    READINESS.parse_record(prefix + b"8080\n", kind),
                    ("ready", 8080),
                )
                self.assertEqual(
                    READINESS.parse_record(prefix + b"8080\r\n", kind),
                    ("ready", 8080),
                )
                self.assertEqual(
                    READINESS.parse_record(prefix + b"8080 \n", kind),
                    ("ready", 8080),
                )

    def test_only_complete_records_are_ready(self):
        for text in (b"", b"READY ", b"READY 8080"):
            self.assertEqual(
                READINESS.parse_record(text, "fang"), ("incomplete", None)
            )
        self.assertEqual(
            READINESS.parse_record(b"READY 8080\n", "fang"), ("ready", 8080)
        )

    def test_ordinary_diagnostic_and_invalid_port(self):
        self.assertEqual(
            READINESS.parse_record(b"Starting benchmark\n", "strike"),
            ("unrelated", None),
        )
        for text in (b"READY unavailable\n", b"READY 0\n", b"READY 65536\n"):
            self.assertEqual(READINESS.parse_record(text, "fang"), ("invalid", None))

    def test_port_endpoints_and_record_bound(self):
        self.assertEqual(READINESS.parse_record(b"READY 1\n", "fang"), ("ready", 1))
        self.assertEqual(
            READINESS.parse_record(b"READY 65535\n", "fang"), ("ready", 65535)
        )
        record = b"READY 8080"
        maximum = READINESS.MAX_RECORD_BYTES
        fitting = record + b" " * (maximum - len(record) - 1) + b"\n"
        self.assertEqual(READINESS.parse_record(fitting, "fang"), ("ready", 8080))
        self.assertEqual(
            READINESS.parse_record(fitting + b" ", "fang"), ("too_long", None)
        )

    def test_records_across_ordinary_pieces(self):
        reader = READINESS.ReadyRecords("fang")
        self.assertIsNone(reader.feed(b"Starting benchmark\nREADY 80"))
        self.assertIsNone(reader.feed(b"80"))
        self.assertEqual(reader.feed(b"\n"), 8080)

    def test_strike_record_after_diagnostic(self):
        reader = READINESS.ReadyRecords("strike")
        self.assertIsNone(reader.feed(b"Starting benchmark\n"))
        self.assertEqual(
            reader.feed(b"strike: listening on http://127.0.0.1:8080\n"),
            8080,
        )

    def test_invalid_complete_record(self):
        reader = READINESS.ReadyRecords("fang")
        with self.assertRaises(ValueError):
            reader.feed(b"READY unavailable\n")

    def test_unrelated_progress_diagnostic(self):
        reader = READINESS.ReadyRecords("strike")
        self.assertEqual(
            READINESS.parse_record(b"Starting benchmark\rPreparing\n", "strike"),
            ("unrelated", None),
        )
        self.assertIsNone(reader.feed(b"Starting benchmark\rPreparing\n"))
        self.assertEqual(
            reader.feed(b"strike: listening on http://127.0.0.1:8080\n"),
            8080,
        )

    def test_long_diagnostic_and_next_ready_record(self):
        reader = READINESS.ReadyRecords("fang")
        diagnostic = b"Preparing " + b"." * READINESS.MAX_RECORD_BYTES
        self.assertIsNone(reader.feed(diagnostic))
        self.assertLessEqual(len(reader.pending), READINESS.MAX_RECORD_BYTES)
        self.assertEqual(reader.feed(b"\nREADY 8080\n"), 8080)

    def test_split_crlf_at_exact_record_limit(self):
        reader = READINESS.ReadyRecords("fang")
        prefix = b"READY 8080"
        line = prefix + b" " * (READINESS.MAX_RECORD_BYTES - len(prefix) - 2)
        self.assertIsNone(reader.feed(line + b"\r"))
        self.assertEqual(reader.feed(b"\n"), 8080)

    def test_file_offset_reads_bounded_additions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "startup.log"
            diagnostic = b"Preparing fixture.\n"
            path.write_bytes(diagnostic)
            reader = READINESS.ReadinessLog("fang")
            self.assertIsNone(reader.read(path))
            self.assertEqual(reader.offset, len(diagnostic))
            with path.open("ab") as stream:
                stream.write(b"READY 80")
            self.assertIsNone(reader.read(path))
            self.assertEqual(reader.offset, len(diagnostic) + len(b"READY 80"))
            with path.open("ab") as stream:
                stream.write(b"80\n")
            self.assertEqual(reader.read(path), 8080)
            self.assertEqual(reader.offset, path.stat().st_size)

    def test_file_read_chunk_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "startup.log"
            diagnostic = b"Preparing fixture.\n"
            data = diagnostic * (READINESS.READ_CHUNK_BYTES // len(diagnostic) + 1)
            path.write_bytes(data + b"READY 8080\n")
            reader = READINESS.ReadinessLog("fang")
            self.assertIsNone(reader.read(path))
            self.assertEqual(reader.offset, READINESS.READ_CHUNK_BYTES)
            self.assertEqual(reader.read(path), 8080)


class DiagnosticTailTests(unittest.TestCase):
    def test_short_log_and_non_utf8_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ordinary.log"
            path.write_bytes(b"Preparing fixture.\nNotice: \xff\x1b\n")
            with path.open("rb") as stream:
                self.assertEqual(
                    READINESS.diagnostic_tail(stream),
                    "Preparing fixture.\nNotice: \ufffd\ufffd\n",
                )

    def test_exact_bound_and_truncated_tail_read(self):
        class BoundedLog(io.BytesIO):
            def read(self, size=-1):
                if not 0 <= size <= READINESS.MAX_DIAGNOSTIC_BYTES:
                    raise AssertionError("diagnostic read exceeded bound")
                return super().read(size)

        tail = b"x" * READINESS.MAX_DIAGNOSTIC_BYTES
        self.assertEqual(READINESS.diagnostic_tail(BoundedLog(tail)), tail.decode("ascii"))
        self.assertEqual(
            READINESS.diagnostic_tail(BoundedLog(b"old diagnostic\n" + tail)),
            READINESS.DIAGNOSTIC_TRUNCATED + tail.decode("ascii"),
        )
        self.assertEqual(READINESS.diagnostic_tail(BoundedLog(b"")), "")

    def test_tail_uses_the_retained_file_handle(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ordinary.log"
            path.write_bytes(b"Original fixture diagnostic.\n")
            with path.open("rb") as stream:
                path.rename(Path(directory) / "old.log")
                path.write_bytes(b"Different fixture diagnostic.\n")
                self.assertEqual(READINESS.diagnostic_tail(stream), "Original fixture diagnostic.\n")

    def test_unavailable_tail_does_not_replace_startup_error(self):
        missing = io.BytesIO()
        missing.close()
        output, fallback = io.StringIO(), io.StringIO()
        with self.assertRaisesRegex(RuntimeError, "original startup failure"):
            try:
                raise RuntimeError("original startup failure")
            finally:
                READINESS.display_diagnostic_tail(missing, output, fallback)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(fallback.getvalue(), READINESS.DIAGNOSTIC_UNAVAILABLE)

    def test_unavailable_display_does_not_replace_startup_error(self):
        closed = io.StringIO()
        closed.close()
        with self.assertRaisesRegex(RuntimeError, "original startup failure"):
            try:
                raise RuntimeError("original startup failure")
            finally:
                READINESS.display_diagnostic_tail(io.BytesIO(b"Preparing fixture.\n"), closed, closed)

    def test_diagnostic_flush_does_not_replace_startup_error(self):
        class FailingFlush(io.StringIO):
            def flush(self):
                raise OSError("ordinary diagnostic flush failure")

        fallback = io.StringIO()
        with self.assertRaisesRegex(RuntimeError, "original startup failure"):
            try:
                raise RuntimeError("original startup failure")
            finally:
                READINESS.display_diagnostic_tail(
                    io.BytesIO(b"Preparing fixture.\n"), FailingFlush(), fallback
                )
        self.assertEqual(fallback.getvalue(), READINESS.DIAGNOSTIC_UNAVAILABLE)

    def test_diagnostic_close_does_not_replace_startup_error(self):
        class FailingClose:
            def close(self):
                raise OSError("ordinary diagnostic close failure")

        with self.assertRaisesRegex(RuntimeError, "original startup failure"):
            with ExitStack() as owned:
                owned.callback(READINESS.close_diagnostic, FailingClose())
                raise RuntimeError("original startup failure")


if __name__ == "__main__":
    unittest.main()
