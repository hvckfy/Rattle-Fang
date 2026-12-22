"""Compare Fang responses received directly and through a pinned nginx."""

import http.client
import json
import socket
import subprocess
import time
from pathlib import Path

NGINX_VERSION = "1.30.9"
NGINX_IMAGE = "nginx@sha256:3365b0811db5367912f2591c660ec6b4ec3795f3a9e02f675104d1bd25bbb652"
CONTAINER = "fang-proxy-check"
FANG = 8082
BUFFERED = 8083
UNBUFFERED = 8084
ROUTES = {"direct": FANG, "buffered": BUFFERED, "unbuffered": UNBUFFERED}
# These fields belong to one connection or to nginx.
HOP_FIELDS = {"connection", "date", "server", "transfer-encoding", "x-accel-buffering"}
EVENT_DELAY = 1.0
WRITE_TIMEOUT = 5.0
PROXY_IDLE_TIMEOUT = 4.0
# Another loopback address than the 127.0.0.1 that Fang trusts and nginx connects from.
CLIENT = "127.0.0.2"
UNIT_BYTES = 65536
SLOW_UNITS = 128
ESTABLISHED = "01"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_route(port, response):
    server = response.getheader("Server")
    expected = None if port == FANG else f"nginx/{NGINX_VERSION}"
    require(server == expected, f"port {port} answered with Server {server!r}")


def fetch(port, path, method="GET", client=None):
    connection = client or http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        body = response.read()
        check_route(port, response)
        fields = sorted((name.lower(), value) for name, value in response.getheaders()
                        if name.lower() not in HOP_FIELDS)
        return response.status, fields, body
    finally:
        if client is None:
            connection.close()


def check_healthy(port):
    status, _, body = fetch(port, "/text")
    require((status, body) == (200, b"buffered\n"), f"port {port} is unhealthy")


def check_buffered_responses():
    for method, body in (("GET", b"buffered\n"), ("HEAD", b"")):
        direct = fetch(FANG, "/text", method)
        require(direct[0] == 200 and direct[2] == body, f"unexpected direct {method}")
        require(("x-fixture", "fang") in direct[1], "the application field is missing")
        for port in (BUFFERED, UNBUFFERED):
            proxied = fetch(port, "/text", method)
            require(proxied == direct, f"{method} differs on port {port}: {proxied} != {direct}")


def check_client_address():
    """A client cannot choose the address that Fang sees, with or without the proxy."""
    for route, port in ROUTES.items():
        for fields in ({}, {"X-Forwarded-For": "203.0.113.7"}, {"X-Forwarded-For": "127.0.0.1"}):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10, source_address=(CLIENT, 0))
            try:
                connection.request("GET", "/client", headers=fields)
                response = connection.getresponse()
                body = response.read()
                check_route(port, response)
            finally:
                connection.close()
            require((response.status, body) == (200, CLIENT.encode()),
                    f"the {route} route reported the client {body!r} for {fields}")


def upstream_ports():
    """Return the local ports of established loopback connections to Fang."""
    remote = f"0100007F:{FANG:04X}"
    ports = set()
    for line in Path("/proc/net/tcp").read_text().splitlines()[1:]:
        fields = line.split()
        if fields[2] == remote and fields[3] == ESTABLISHED:
            ports.add(int(fields[1].split(":")[1], 16))
    return ports


def check_upstream_reuse(port):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        time.sleep(PROXY_IDLE_TIMEOUT + 0.5)
        require(not upstream_ports(), "nginx kept an idle connection past its timeout")
        fetch(port, "/text", client=client)
        first = upstream_ports()
        require(len(first) == 1, f"expected one upstream connection, found {first}")
        for _ in range(20):
            for method in ("GET", "HEAD"):
                require(fetch(port, "/text", method, client)[0] == 200, "a reused connection failed")
        require(upstream_ports() == first, "nginx did not reuse its connection to Fang")
        # Fang closes a connection after 100 requests. The client must not notice.
        for _ in range(100):
            require(fetch(port, "/text", client=client)[0] == 200, "replacing a connection failed")
    finally:
        client.close()


def read_events(port, path):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        start = time.monotonic()
        connection.request("GET", path)
        response = connection.getresponse()
        check_route(port, response)
        require(response.getheader("Content-Type") == "text/event-stream", "the SSE media type is missing")
        require(response.readline() == b"data: first\n", "the first event differs")
        first = time.monotonic() - start
        require(response.read() == b"\ndata: second\n\n", "the later events differ")
        return {"first_event_s": round(first, 3), "complete_s": round(time.monotonic() - start, 3)}
    finally:
        connection.close()


def check_events():
    cases = (
        ("direct", "/events", True),
        ("unbuffered", "/events", True),
        # With buffering on, nginx may hold the first event or forward it at once. This depends on how
        # the bytes from Fang are split between its reads.
        ("buffered", "/events", False),
        ("buffered", "/events/unbuffered", True),
    )
    for route, path, is_prompt in cases:
        times = read_events(ROUTES[route], path)
        print(json.dumps({"check": "events", "route": route, "path": path, **times}), flush=True)
        require(times["complete_s"] >= EVENT_DELAY * 0.9, "the events arrived too early")
        require(not is_prompt or times["first_event_s"] < EVENT_DELAY * 0.9,
                f"the first event was late on the {route} route for {path}")


def open_raw(port, path):
    client = socket.socket()
    # A small receive buffer makes the client the slowest part of the path.
    client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16384)
    client.settimeout(10)
    client.connect(("127.0.0.1", port))
    client.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    return client


def check_slow_reader():
    expected = b"".join(bytes([ord("a") + i % 26]) * UNIT_BYTES for i in range(SLOW_UNITS))
    for route, port in ROUTES.items():
        with open_raw(port, "/slow") as client:
            start = time.monotonic()
            response = http.client.HTTPResponse(client)
            response.begin()
            check_route(port, response)
            body = bytearray()
            while part := response.read(4 * UNIT_BYTES):
                body += part
                time.sleep(0.05)
            require(body == expected, f"the slow reader on the {route} route got a different body")
            elapsed = round(time.monotonic() - start, 3)
            response.close()
        print(json.dumps({"check": "slow reader", "route": route, "complete_s": elapsed}), flush=True)


def failed_streams():
    return int(fetch(FANG, "/failed")[2])


def wait_for_failures(expected, limit):
    start = time.monotonic()
    while (count := failed_streams()) < expected:
        require(time.monotonic() - start < limit, f"{count} of {expected} streams ended within {limit} s")
        time.sleep(0.05)
    return round(time.monotonic() - start, 3)


def check_cancellation():
    for route, port in ROUTES.items():
        before = failed_streams()
        with open_raw(port, "/endless"):
            time.sleep(0.3)
            require(failed_streams() == before, "the stream ended before the client left")
        # Well below the write timeout, which would also end the stream.
        elapsed = wait_for_failures(before + 1, WRITE_TIMEOUT / 2)
        print(json.dumps({"check": "cancellation", "route": route, "producer_end_s": elapsed}), flush=True)
        check_healthy(port)


def check_stalled_reader():
    """A client that never reads cannot hold a worker beyond the write timeout."""
    routes = {"direct": FANG, "unbuffered": UNBUFFERED}
    before = failed_streams()
    clients = [open_raw(port, "/stalled") for port in routes.values()]
    try:
        time.sleep(1)
        require(failed_streams() == before, "a stalled stream ended early")
        for port in routes.values():
            check_healthy(port)
        elapsed = 1 + wait_for_failures(before + len(clients), WRITE_TIMEOUT + 2)
        print(json.dumps({"check": "stalled reader", "routes": list(routes), "release_s": round(elapsed, 3)}), flush=True)
    finally:
        for client in clients:
            client.close()


def wait_for_port(process, port):
    deadline = time.monotonic() + 20
    while True:
        require(process.poll() is None, f"the server for port {port} exited: {process.returncode}")
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except ConnectionRefusedError:
            require(time.monotonic() < deadline, f"port {port} did not open")
            time.sleep(0.05)


def pull_image():
    for attempt in range(3):
        if subprocess.run(["docker", "pull", "--quiet", NGINX_IMAGE], check=False).returncode == 0:
            return
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("the pinned nginx image is unavailable")


def main():
    pull_image()
    config = Path("proxy-nginx.conf").resolve(strict=True)
    with subprocess.Popen(["bazel-bin/proxy_fixture"]) as fang:
        try:
            wait_for_port(fang, FANG)
            with subprocess.Popen(["docker", "run", "--rm", "--name", CONTAINER, "--network", "host",
                                   "--volume", f"{config}:/etc/nginx/nginx.conf:ro", NGINX_IMAGE]) as nginx:
                try:
                    wait_for_port(nginx, BUFFERED)
                    wait_for_port(nginx, UNBUFFERED)
                    check_buffered_responses()
                    check_client_address()
                    check_upstream_reuse(BUFFERED)
                    check_upstream_reuse(UNBUFFERED)
                    check_events()
                    check_slow_reader()
                    check_cancellation()
                    check_stalled_reader()
                    for port in ROUTES.values():
                        check_healthy(port)
                finally:
                    subprocess.run(["docker", "kill", CONTAINER], check=False, stdout=subprocess.DEVNULL)
            require(fang.poll() is None, "Fang stopped during the checks")
        finally:
            fang.kill()


if __name__ == "__main__":
    main()
