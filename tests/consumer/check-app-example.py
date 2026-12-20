"""Run the README application and check its bounded HTTP/1.1 behavior on hosted Linux."""

import socket
import subprocess
import time
from pathlib import Path


def main():
    snippet = Path("../../README.md").read_text().split("```rattle\n", 1)[1].split("```", 1)[0]
    if snippet != Path("app_example.rt").read_text():
        raise ValueError("the README example differs from the built source")
    with subprocess.Popen(["bazel-bin/app_example"]) as app:
        try:
            deadline = time.monotonic() + 5
            while True:
                if app.poll() is not None:
                    raise RuntimeError(f"app exited during startup: {app.returncode}")
                try:
                    client = socket.create_connection(("127.0.0.1", 8080), timeout=1)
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
                        raise ValueError("unexpected responses or connection not closed at cap")
            if app.poll() is not None:
                raise RuntimeError("application stopped after serving a connection")
        finally:
            app.kill()


if __name__ == "__main__":
    main()
