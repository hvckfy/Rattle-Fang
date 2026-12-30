"""Independent, disposable HTTP/1 checks against the actual Fang listener."""
import http.client
import os
from pathlib import Path
import select
import socket
import subprocess
import tempfile


def expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def serve(base):
    root = base / "store"
    root.mkdir(mode=0o700)
    outside = base / "outside"
    outside.write_bytes(b"private")
    outside.chmod(0o400)
    (root / "object-3").symlink_to(outside)
    os.mkfifo(root / "object-4", mode=0o400)
    os.link(outside, root / "object-5")
    for number, payload in ((6, b"0123456789"), (7, b"")):
        file = root / f"object-{number}"
        file.write_bytes(payload)
        file.chmod(0o400)

    server = subprocess.Popen(["./bazel-bin/routes", root], stdout=subprocess.PIPE)
    try:
        expect(select.select([server.stdout], [], [], 10)[0], "no listener")
        port = int(server.stdout.readline())
        run(server, root, port)
        expect(server.wait(timeout=10) == 0, "server exited abnormally")
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()


def run(server, root, port):
    def exchange(method, path, status, body=None, headers=None):
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            client.request(method, path, body=body, headers={"Connection": "close", **(headers or {})})
            response = client.getresponse()
            result = response.read()
            expect(response.status == status, f"{method} {path} unexpected {response.status}")
            expect(str(root).encode() not in result, "leaked a local path")
            return response.headers, result
        finally:
            client.close()

    url = "/static/report.TXT"
    for path in (url, "/static/link", "/static/pipe", "/static/hard", "/static/large",
                 "/static/%72eport.TXT", "/static/../outside", "/static/%2e%2e%2foutside"):
        exchange("GET", path, 404)
    # A short body must drop the unnamed prefix before the next request.
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(b"POST /upload HTTP/1.1\r\nHost: localhost\r\nContent-Length: 9\r\n\r\nabc")
        client.shutdown(socket.SHUT_WR)
    exchange("GET", url, 404)
    exchange("POST", "/upload", 400, b"x" * 8201)
    exchange("GET", url, 404)
    exchange("POST", "/upload", 204, b"abcdefghij")
    exchange("POST", "/upload", 500, b"collision")
    get, data = exchange("GET", url, 200)
    expect(data == b"abcdefghij" and get["Content-Type"] == "text/plain", "full response")
    expect(get["Content-Length"] == "10" and get["Accept-Ranges"] == "bytes", "metadata")
    expect(get["ETag"] == '"object-1"' and get["X-Content-Type-Options"] == "nosniff", "identity")
    head, data = exchange("HEAD", url, 200, headers={"Range": "bytes=3-5"})
    for key in ("Content-Type", "Content-Length", "Accept-Ranges", "ETag", "Cache-Control"):
        expect(head[key] == get[key], f"HEAD metadata {key}")
    expect(not data and not head["Content-Range"], "HEAD payload")
    for field, interval, expected in (("2-4", "2-4", b"cde"), ("7-", "7-9", b"hij"),
                                       ("-2", "8-9", b"ij"), ("8-999", "8-9", b"ij")):
        headers, body = exchange("GET", url, 206, headers={
            "Range": "bytes=" + field, "If-Range": get["ETag"], "Accept-Encoding": "gzip",
        })
        expect(headers["Content-Range"] == f"bytes {interval}/10", "selected interval")
        expect(headers["Content-Length"] == str(len(expected)) and body == expected, "window")
        expect(headers["Content-Encoding"] is None, "unexpected representation")
    for condition in ('W/"object-1"', '"old"', "Wed, 21 Oct 2015 07:28:00 GMT"):
        headers, body = exchange("GET", url, 200, headers={"Range": "bytes=2-4", "If-Range": condition})
        expect(body == b"abcdefghij" and not headers["Content-Range"], "validator fallback")
    exchange("GET", url, 304, headers={"Range": "bytes=2-4", "If-None-Match": get["ETag"]})
    exchange("GET", url, 200, headers={"Range": "bytes=2-4,5-7"})
    for path, size in ((url, 10), ("/static/empty", 0)):
        headers, body = exchange("GET", path, 416, headers={"Range": "bytes=10-"})
        expect(headers["Content-Range"] == f"bytes */{size}", "unsatisfied range")
        expect(headers["Content-Length"] == "0" and not body, "416 framing")
    headers, body = exchange("GET", "/static/large", 206, headers={"Range": "bytes=5-"})
    expect(body == b"56789", "bounded range of larger file")

    multipart = {"Content-Type": "multipart/form-data; boundary=example"}
    start = (b'--example\r\nContent-Disposition: form-data; name="file"; filename="../outside"'
             b"\r\nContent-Type: application/octet-stream\r\n\r\n")
    close = b"\r\n--example--\r\n"
    for tail in (b"", b"\r\n--example\r\nsecond", close + b"unexpected"):
        exchange("POST", "/multipart", 400, start + b"x" * 8191 + tail, multipart)
        expect(not (root / "object-2").exists(), "partial multipart publication")
    exchange("POST", "/multipart", 400, start + b"x" * 8201 + close, multipart)
    payload = b"x" * 8191
    exchange("POST", "/multipart", 204, start + payload + close, multipart)
    headers, body = exchange("GET", "/static/part.bin", 200)
    expect(body == payload and headers["Content-Type"] == "application/octet-stream", "multipart content")
    expect((root.parent / "outside").read_bytes() == b"private", "outside file changed")

    for _ in range(32):
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            client.sendall(b"GET /static/part.bin HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
    exchange("GET", url, 200)
    # After an ordinary following request, no transfer or temporary fd survives.
    for fd in Path(f"/proc/{server.pid}/fd").iterdir():
        try:
            name = os.readlink(fd)
        except FileNotFoundError:
            continue
        expect(not name.startswith(str(root) + "/"), "leaked transfer descriptor")
    exchange("POST", "/stop", 204, b"")


with tempfile.TemporaryDirectory() as directory:
    serve(Path(directory).resolve())
print("Rooted upload, GET, HEAD and byte-range loopback scenarios passed")
