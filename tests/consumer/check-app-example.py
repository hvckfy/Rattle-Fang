"""Run the serial and concurrent App examples and check their HTTP/1.1 behavior."""

import os
import resource
import socket
import subprocess
import time
from pathlib import Path


def cpu_seconds(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def check_descriptor_shortage(app, port):
    """The server must outlast a time without free descriptors, and must not spin."""
    # Let the server finish closing the previous connection.
    time.sleep(0.5)
    used = {int(name) for name in os.listdir(f"/proc/{app.pid}/fd")}
    first_free = next(fd for fd in range(len(used) + 1) if fd not in used)
    soft, hard = resource.prlimit(app.pid, resource.RLIMIT_NOFILE)
    resource.prlimit(app.pid, resource.RLIMIT_NOFILE, (first_free, hard))
    with socket.create_connection(("127.0.0.1", port), timeout=1) as client:
        client.sendall(b"GET /healthz HTTP/1.0\r\n\r\n")
        cpu_start = cpu_seconds(app.pid)
        try:
            client.recv(1)
            raise ValueError("the server accepted a connection without a free descriptor")
        except TimeoutError:
            pass
        if app.poll() is not None:
            raise RuntimeError(f"the server stopped without free descriptors: {app.returncode}")
        if cpu_seconds(app.pid) - cpu_start > 0.3:
            raise ValueError("the server spins without free descriptors")
        resource.prlimit(app.pid, resource.RLIMIT_NOFILE, (soft, hard))
        client.settimeout(5)
        with client.makefile("rb") as wire:
            if not wire.read().startswith(b"HTTP/1.0 200 OK\r\n"):
                raise ValueError("the server did not recover")


def check_app(binary, port):
    with subprocess.Popen([binary]) as app:
        try:
            deadline = time.monotonic() + 5
            while True:
                if app.poll() is not None:
                    raise RuntimeError(f"{binary} exited during startup: {app.returncode}")
                try:
                    client = socket.create_connection(("127.0.0.1", port), timeout=1)
                    break
                except ConnectionRefusedError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
            with client:
                client.settimeout(5)
                client.sendall(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\n\r\n" * 100)
                head = b"HTTP/1.1 200 OK\r\n"
                payload = b"Content-Type: text/plain; charset=utf-8\r\nContent-Length: 6\r\n\r\nready\n"
                expected = (head + payload) * 99 + head + b"Connection: close\r\n" + payload
                with client.makefile("rb") as wire:
                    if wire.read(len(expected)) != expected or wire.read(1) != b"":
                        raise ValueError(f"{binary} returned unexpected responses or missed its connection cap")
            if app.poll() is not None:
                raise RuntimeError(f"{binary} stopped after serving a connection")
            check_descriptor_shortage(app, port)
        finally:
            if app.poll() is None:
                try:
                    app.kill()
                except ProcessLookupError:
                    pass


def main():
    snippet = Path("../../README.md").read_text().split("```rattle\n", 1)[1].split("```", 1)[0]
    if snippet != Path("app_example.rt").read_text():
        raise ValueError("the README example differs from the built source")
    check_app("bazel-bin/app_example", 8080)
    check_app("bazel-bin/app_concurrent_example", 8081)


if __name__ == "__main__":
    main()
