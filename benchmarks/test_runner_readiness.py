"""Startup checks for the HTTP/2 pipe and WebSocket log, without a listener."""
import importlib.util
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import h2_pair

# The WebSocket runner and the common benchmark runner are both called run.py.
SPEC = importlib.util.spec_from_file_location("websocket_run", Path(__file__).parent / "websocket" / "run.py")
websocket = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(websocket)


class Readiness(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "stdout"
        self.server = Mock(returncode=1)
        self.server.poll.return_value = None

    def pipe(self, keep_open=False):
        read, write = os.pipe()
        self.server.stdout = self.enterContext(os.fdopen(read, "rb", buffering=0))
        writer = self.enterContext(os.fdopen(write, "wb", buffering=0))
        if keep_open:
            # A regression to blocking readline must fail the test without hanging the job.
            guard = threading.Timer(2, writer.close)
            guard.start()
            self.addCleanup(guard.cancel)
        return writer

    def http2_port(self, data):
        with self.pipe() as writer:
            writer.write(data)
        return h2_pair.ready(self.server)

    def websocket_port(self, data):
        self.log.write_bytes(data)
        return websocket.wait_ready(self.server, self.log)

    def test_ports_and_record_bound(self):
        for read in (self.http2_port, self.websocket_port):
            with self.subTest(read=read.__name__):
                self.assertEqual(read(b"READY 1\n"), 1)
                self.assertEqual(read(b"READY 65535 \t\r\n"), 65535)
                exact = b"READY " + b"0" * (128 - len(b"READY 9\n")) + b"9\n"
                self.assertEqual(read(exact), 9)

    def test_invalid_or_overlong_record(self):
        for read, error in ((self.http2_port, h2_pair.Failure), (self.websocket_port, RuntimeError)):
            for field in (b"", b"+42", b"65536", b"0", b"4 2", b"\xff", b"0" * 121 + b"1"):
                with self.subTest(read=read.__name__, field=field), self.assertRaisesRegex(error, "invalid|exceeds"):
                    read(b"READY " + field + b"\n")
        with self.assertRaisesRegex(RuntimeError, "invalid"):
            self.websocket_port(b"READY 42\nextra\n")

    def test_fragmented_pipe_shares_one_deadline(self):
        writer = self.pipe(keep_open=True)
        pieces = iter((b"READY 8", b"0\r", b"\n"))

        def append(readers, writes, errors, timeout):
            writer.write(next(pieces))
            return readers, [], []

        with patch("h2_pair.select.select", side_effect=append) as wait, \
                patch("h2_pair.time.monotonic", side_effect=[0, 1, 2, 3, 4]):
            self.assertEqual(h2_pair.ready(self.server), 80)
            self.assertEqual([call.args[-1] for call in wait.call_args_list], [9, 8, 7])

    def test_pipe_eof_and_stalled_writer(self):
        with self.assertRaisesRegex(h2_pair.Failure, "EOF"):
            self.http2_port(b"READY 80")
        self.pipe(keep_open=True).write(b"READY 80")
        with patch("h2_pair.STARTUP_TIMEOUT", 0.02), self.assertRaisesRegex(h2_pair.Failure, "in time"):
            h2_pair.ready(self.server)

    def test_partial_log_needs_the_newline(self):
        self.log.write_bytes(b"READY 80")
        additions = iter((b"80\r", b"\n"))
        with self.log.open("ab", buffering=0) as writer, \
                patch("time.sleep", side_effect=lambda _: writer.write(next(additions))):
            self.assertEqual(websocket.wait_ready(self.server, self.log), 8080)
        with patch("time.monotonic", side_effect=[0, 1, 14.99, 15]), patch("time.sleep") as sleep, \
                self.assertRaisesRegex(RuntimeError, "timed out"):
            self.websocket_port(b"READY 80")
        self.assertAlmostEqual(sleep.call_args.args[0], 0.01)

    def test_late_record_or_process_exit_cannot_admit_a_sample(self):
        for read, limit, error in ((self.http2_port, 10, h2_pair.Failure), (self.websocket_port, 15, RuntimeError)):
            with self.subTest(read=read.__name__):
                with patch("time.monotonic", side_effect=[0, 1, limit]), self.assertRaisesRegex(error, "time"):
                    read(b"READY 80\n")
                self.server.poll.side_effect = [None, 1]
                with self.assertRaisesRegex(error, "exited"):
                    read(b"READY 80\n")
                self.server.poll.side_effect = None
