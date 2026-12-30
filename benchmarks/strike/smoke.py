"""Validate Strike's actual wire behavior and listener on the hosted runner."""
from contextlib import ExitStack
import http.client
import importlib.util
import pathlib
import signal
import subprocess
import sys
import tempfile
import time

_READINESS_SPEC = importlib.util.spec_from_file_location(
    "strike_readiness_record", pathlib.Path(__file__).resolve().with_name("readiness_record.py")
)
if _READINESS_SPEC is None or _READINESS_SPEC.loader is None:
    raise RuntimeError("readiness parser source unavailable")
READINESS = importlib.util.module_from_spec(_READINESS_SPEC)
_READINESS_SPEC.loader.exec_module(READINESS)


PAYLOADS = {
    "/plaintext": ("text/plain; charset=utf-8", b"Hello, World!"),
    "/json": ("application/json", b'{"message":"Hello, World!"}'),
}


def request(connection, path, close=False):
    headers = {"Connection": "close" if close else "keep-alive"}
    connection.request("GET", path, headers=headers)
    response = connection.getresponse()
    content_type, body = PAYLOADS[path]
    assert response.version == 11 and response.status == 200
    assert response.getheader("Content-Type") == content_type
    assert response.getheader("Content-Length") == str(len(body))
    assert response.read() == body
    return response.getheader("Connection")


def main(executable):
    with tempfile.TemporaryDirectory() as directory, ExitStack() as owned:
        log = pathlib.Path(directory) / "strike.stderr"
        error = log.open("wb")
        owned.callback(READINESS.close_diagnostic, error)
        # Keep the read-only handle to the exact file before launching Strike.
        # The diagnostic tail never reopens a path after the child runs.
        diagnostic = log.open("rb")
        owned.callback(READINESS.close_diagnostic, diagnostic)
        server = subprocess.Popen([executable], stdout=subprocess.DEVNULL, stderr=error)
        READINESS.close_diagnostic(error)
        original = None
        try:
            deadline = time.monotonic() + 10
            port = None
            reader = READINESS.ReadinessLog("strike")
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError("Strike exited before ready")
                observed = reader.read(log)
                if observed is not None and time.monotonic() < deadline:
                    port = observed
                    break
                time.sleep(0.02)
            assert port is not None, "no listener readiness"
            lines = subprocess.check_output(["ss", "-H", "-ltn", f"sport = :{port}"], text=True).splitlines()
            assert len(lines) == 1
            backlog = int(lines[0].split()[2])
            expected_backlog = min(4096, int(pathlib.Path("/proc/sys/net/core/somaxconn").read_text()))
            assert backlog == expected_backlog, (backlog, expected_backlog)
            print("Strike listener Send-Q:", backlog)
            # Verify exactly 100 requests on the same connection, then close.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                for index in range(100):
                    connection = request(conn, "/plaintext" if index % 2 == 0 else "/json")
                    if index == 0:
                        first = conn.sock
                        assert first is not None
                    if index < 99:
                        assert conn.sock is first, "unexpected connection replacement"
                        assert connection != "close"
                    else:
                        assert connection == "close" and conn.sock is None
            finally:
                conn.close()
            for path in PAYLOADS:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    assert request(conn, path, close=True) == "close"
                finally:
                    conn.close()
            server.send_signal(signal.SIGTERM)
            assert server.wait(timeout=15) == 0
            print("Strike UNPROVED external fixture: correct payloads, keep-alive cap, new TCP, graceful termination")
        except BaseException as failure:
            original = failure
            raise
        finally:
            try:
                if server.poll() is None:
                    server.kill()
                    server.wait(timeout=5)
            except Exception:
                if original is None:
                    raise
                original.add_note("Strike cleanup failed after an earlier error")
            finally:
                READINESS.display_diagnostic_tail(diagnostic, sys.stdout, sys.stderr)


if __name__ == "__main__":
    main(str(pathlib.Path(sys.argv[1]).resolve()))
