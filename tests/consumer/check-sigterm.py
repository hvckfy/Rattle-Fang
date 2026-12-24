"""Exercise scoped SIGTERM delivery to the consumer process, not the test runner."""

import os
import select
import signal
import socket
import subprocess
import time
from contextlib import ExitStack, nullcontext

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


def expect_listener_closed(port, *, dial=socket.create_connection,
                           clock=time.monotonic, pause=time.sleep):
    end = clock() + TIMEOUT
    while (left := end - clock()) > 0:
        try:
            with dial(("127.0.0.1", port), timeout=min(0.2, left)):
                pass
        except ConnectionRefusedError:
            if clock() <= end:
                return
            break
        except (ConnectionResetError, TimeoutError):
            # A connection in the listen backlog may reset during teardown.
            # Neither a reset nor a timeout establishes listener closure.
            pass
        left = end - clock()
        if left > 0:
            pause(min(0.01, left))
    raise AssertionError("listener closure not observed before deadline (no TCP refusal)")


def test_listener_close_observer():
    """Deterministic observer cases, independent of kernel scheduling."""
    class FakeClock:
        now = 0.0

        def read(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    clock = FakeClock()
    outcomes = iter((ConnectionResetError(), ConnectionRefusedError()))
    observed = []

    def reset_then_refused(address, *, timeout):
        assert address == ("127.0.0.1", 12345)
        assert 0 < timeout <= 0.2
        error = next(outcomes)
        observed.append(type(error))
        raise error

    expect_listener_closed(12345, dial=reset_then_refused,
                           clock=clock.read, pause=clock.sleep)
    assert observed == [ConnectionResetError, ConnectionRefusedError]

    for outcome in ("accept", "reset", "timeout"):
        clock = FakeClock()
        calls = []

        def no_refusal(address, *, timeout):
            assert 0 < timeout <= min(0.2, TIMEOUT - clock.now)
            calls.append(timeout)
            if outcome == "reset":
                raise ConnectionResetError()
            if outcome == "timeout":
                raise TimeoutError()
            return nullcontext()

        try:
            expect_listener_closed(12345, dial=no_refusal,
                                   clock=clock.read, pause=clock.sleep)
        except AssertionError as error:
            assert str(error) == "listener closure not observed before deadline (no TCP refusal)"
        else:
            raise AssertionError(f"{outcome} incorrectly established closure")
        assert len(calls) > 1 and clock.now == TIMEOUT, (outcome, len(calls), clock.now)

    clock = FakeClock()
    unrelated = OSError("unrelated connection failure")

    def unexpected(address, *, timeout):
        raise unrelated

    try:
        expect_listener_closed(12345, dial=unexpected,
                               clock=clock.read, pause=clock.sleep)
    except OSError as error:
        assert error is unrelated
    else:
        raise AssertionError("unrelated socket failure was suppressed")

    clock = FakeClock()

    def late_refusal(address, *, timeout):
        clock.sleep(TIMEOUT + 0.01)
        raise ConnectionRefusedError()

    try:
        expect_listener_closed(12345, dial=late_refusal,
                               clock=clock.read, pause=clock.sleep)
    except AssertionError as error:
        assert str(error) == "listener closure not observed before deadline (no TCP refusal)"
    else:
        raise AssertionError("refusal after deadline established closure")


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
    test_listener_close_observer()
    print("SIGTERM listener observer regression: passed", flush=True)
    run_case(drain=True)
    run_case(drain=False)
