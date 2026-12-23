"""Exercise scoped SIGTERM delivery to the consumer process, not the test runner."""

import os
import select
import signal
import socket
import subprocess
import time
from contextlib import ExitStack

TIMEOUT = 5


def line(process):
    # No buffered read-ahead: more than one received line cannot hide another
    # line from the next select call.
    result = bytearray()
    end = time.monotonic() + TIMEOUT
    while True:
        left = end - time.monotonic()
        assert left > 0 and select.select([process.stdout], [], [], left)[0], result
        data = os.read(process.stdout.fileno(), 1)
        assert data, (process.poll(), result)
        if data == b"\n":
            return bytes(result)
        result += data
        assert len(result) <= 128


def connect(port):
    return socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT)


def request(port, path):
    client = connect(port)
    try:
        client.sendall(b"GET " + path + b" HTTP/1.0\r\n\r\n")
    except BaseException:
        client.close()
        raise
    return client


def expect_closed(client):
    try:
        assert client.recv(1) == b"", "unexpected response"
    except ConnectionResetError:
        pass


def expect_response(client, body):
    wire = bytearray()
    while part := client.recv(256):
        wire.extend(part)
        assert len(wire) <= 256
    assert wire == (b"HTTP/1.0 200 OK\r\nConnection: close\r\nContent-Length: "
                    + str(len(body)).encode() + b"\r\n\r\n" + body), wire


def expect_listener_closed(port):
    end = time.monotonic() + TIMEOUT
    while time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                pass
        except ConnectionRefusedError:
            return
        except TimeoutError:
            pass
        time.sleep(0.01)
    raise AssertionError("listener still accepts new TCP connections")


def run_case(drain):
    with subprocess.Popen(["bazel-bin/sigterm_example"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, bufsize=0) as process:
        try:
            process.stdin.write(b"D" if drain else b"X")
            ready = line(process)
            assert ready.startswith(b"READY "), ready
            port = int(ready.split()[1])
            with ExitStack() as stack:
                active = stack.enter_context(request(port, b"/held"))
                assert line(process) == b"ENTERED"
                queued = stack.enter_context(request(port, b"/queued"))
                # The only worker is inside /held. Closure of the next socket
                # witnesses admission of /queued into the last free slot.
                # The fixture's 30 s idle timeout exceeds this 5 s probe.
                with connect(port) as overflow:
                    expect_closed(overflow)
                process.send_signal(signal.SIGTERM)
                assert line(process) == b"STOP"
                expect_listener_closed(port)
                assert process.poll() is None, "active handler was interrupted"
                # Send only after the first was consumed; standard signals may coalesce.
                process.send_signal(signal.SIGTERM)
                assert line(process) == b"SECOND"
                assert process.poll() is None
                if not drain:
                    expect_closed(queued)
                process.stdin.write(b"R")
                expect_response(active, b"active")
                if drain:
                    expect_response(queued, b"queued")
                assert line(process) == (b"DONE 1" if drain else b"DONE 0")
            assert process.wait(timeout=TIMEOUT) == 0
            print(f"SIGTERM {'drain' if drain else 'discard'}: passed", flush=True)
        finally:
            if process.poll() is None:
                # The fixture's active handler is intentionally blocked on stdin.
                process.kill()
                process.wait(timeout=TIMEOUT)


if __name__ == "__main__":
    run_case(drain=True)
    run_case(drain=False)
