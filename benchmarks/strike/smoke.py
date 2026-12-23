"""Validate Strike's actual wire behavior and listener on the hosted runner."""
import http.client
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import time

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
    with tempfile.TemporaryDirectory() as directory:
        log = pathlib.Path(directory) / "strike.stderr"
        with log.open("wb") as error:
            server = subprocess.Popen([executable], stdout=subprocess.DEVNULL, stderr=error)
        try:
            deadline = time.monotonic() + 10
            port = None
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError("Strike exited before ready")
                match = re.search(r"strike: listening on http://127\.0\.0\.1:(\d+)", log.read_text())
                if match:
                    port = int(match.group(1))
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
        finally:
            if server.poll() is None:
                server.kill()
                server.wait(timeout=5)
            print(log.read_text(), end="")


if __name__ == "__main__":
    main(str(pathlib.Path(sys.argv[1]).resolve()))
