#!/usr/bin/env python3
"""Pinned official gRPC Python client against the native proof-enabled fixture."""
import importlib.metadata
import json
import select
import subprocess
import sys
import time

import grpc
from google.protobuf.empty_pb2 import Empty
from google.protobuf.wrappers_pb2 import UInt32Value

PREFIX = "/demo.Greeter/"
OPTIONS = (("grpc.enable_retries", 0), ("grpc.enable_http_proxy", 0),
           ("grpc.max_send_message_length", 65536), ("grpc.max_receive_message_length", 65536))
TIMEOUT = 5


def unary(channel, method):
    return channel.unary_unary(PREFIX + method)


def typed_echo(channel, method="Echo"):
    return channel.unary_unary(PREFIX + method,
                               request_serializer=UInt32Value.SerializeToString,
                               response_deserializer=UInt32Value.FromString)


def expect_error(invoke, code, details=None):
    try:
        invoke()
    except grpc.RpcError as error:
        assert error.code() == code, (error.code(), error.details())
        if details is not None:
            assert error.details() == details, error.details()
        assert "private exception" not in error.details()
        return
    raise AssertionError(("expected gRPC error", code))


def await_bytes(channel, method, expected):
    until = time.monotonic() + TIMEOUT
    while time.monotonic() < until:
        result = unary(channel, method)(b"", timeout=1)
        if result == expected:
            return
        time.sleep(0.01)
    raise AssertionError(("server witness timeout", method, expected, result))


def successful_calls(channel):
    echo = typed_echo(channel)
    for value in (0, 42, 0xFFFFFFFF):
        response, call = echo.with_call(UInt32Value(value=value), timeout=TIMEOUT)
        assert response.value == value and call.code() == grpc.StatusCode.OK
    empty = channel.unary_unary(PREFIX + "Empty",
                                request_serializer=Empty.SerializeToString,
                                response_deserializer=Empty.FromString)
    response, call = empty.with_call(Empty(), timeout=TIMEOUT)
    assert response == Empty() and call.code() == grpc.StatusCode.OK
    metadata = (("trace-bin", b"f"), ("trace-bin", b"fo"), ("x-id", "value"),
                ("trace-bin", b"\x00\xff"), ("trace-bin", b""))
    assert typed_echo(channel, "Metadata")(UInt32Value(value=42), metadata=metadata,
                                           timeout=TIMEOUT).value == 42


def errors_and_bounds(channel, port):
    expect_error(lambda: unary(channel, "PublicError")(b"", timeout=TIMEOUT),
                 grpc.StatusCode.INVALID_ARGUMENT, " bad%\n雪 ")
    expect_error(lambda: unary(channel, "Internal")(b"", timeout=TIMEOUT),
                 grpc.StatusCode.INTERNAL)
    expect_error(lambda: unary(channel, "Missing")(b"", timeout=TIMEOUT),
                 grpc.StatusCode.UNIMPLEMENTED)
    expect_error(lambda: unary(channel, "echo")(b"", timeout=TIMEOUT),
                 grpc.StatusCode.UNIMPLEMENTED)
    expect_error(lambda: unary(channel, "TooLarge")(b"", timeout=TIMEOUT),
                 grpc.StatusCode.RESOURCE_EXHAUSTED)
    # Both messages occupy the exact complete buffered unary body cap.
    payload = (bytes(range(256)) * 256)[:65531]
    assert unary(channel, "Reflect")(payload, timeout=TIMEOUT) == payload
    assert unary(channel, "Large")(b"", timeout=TIMEOUT) == b"x" * 32768
    expect_error(lambda: unary(channel, "Echo")(b"\x08\x2a", timeout=TIMEOUT,
                 metadata=(("x-oversized", "a" * 8100),)),
                 grpc.StatusCode.RESOURCE_EXHAUSTED)
    # A fresh channel cannot have learned the server's identity-only encoding.
    with grpc.insecure_channel(f"127.0.0.1:{port}", options=OPTIONS) as compressed:
        expect_error(lambda: unary(compressed, "Reflect")(b"x" * 4096,
                     compression=grpc.Compression.Gzip, timeout=TIMEOUT),
                     grpc.StatusCode.UNIMPLEMENTED)
    assert typed_echo(channel)(UInt32Value(value=7), timeout=TIMEOUT).value == 7


def deadlines_and_cancellation(channel, observer):
    # The local grpcio timeout is not evidence that Fang observed its own
    # deadline. A separate successful RPC reads fixture-owned counters.
    await_bytes(observer, "Witness", b"\x00\x00\x00")
    future = unary(channel, "DeadlineWitness").future(b"", timeout=2)
    await_bytes(observer, "Witness", b"\x01\x00\x00")
    expect_error(lambda: future.result(timeout=TIMEOUT), grpc.StatusCode.DEADLINE_EXCEEDED)
    await_bytes(observer, "Witness", b"\x01\x01\x00")

    await_bytes(observer, "Observe", b"\x00\x00")
    await_bytes(observer, "ObserveEarlyCancel", b"\x00")
    future = unary(channel, "Cooperative").future(b"", timeout=30)
    await_bytes(observer, "Observe", b"\x01\x00")
    assert future.cancel()
    try:
        future.result(timeout=TIMEOUT)
    except grpc.FutureCancelledError:
        pass
    else:
        raise AssertionError("cancelled future returned success")
    # The callback observed cancellation and returned; not just a local
    # FutureCancelledError. Raw wire test also independently observes RST.
    await_bytes(observer, "Observe", b"\x01\x01")
    # The server clock was still before its call deadline when cancellation was observed.
    await_bytes(observer, "ObserveEarlyCancel", b"\x01")
    assert typed_echo(channel)(UInt32Value(value=9), timeout=TIMEOUT).value == 9


def drain(channel, observer, process):
    pending = unary(channel, "DrainWitness").future(b"admitted", timeout=TIMEOUT)
    await_bytes(observer, "Witness", b"\x01\x01\x01")
    assert not pending.done(), "admitted call completed before stop"
    process.stdin.write(b"\n")
    process.stdin.flush()
    # The fixture returns this success only after observing the published stop flag.
    assert pending.result(timeout=TIMEOUT) == b"admitted"
    assert pending.code() == grpc.StatusCode.OK
    assert process.wait(timeout=10) == 0


def main(binary):
    versions = {name: importlib.metadata.version(name)
                for name in ("grpcio", "typing-extensions", "protobuf")}
    assert versions == {"grpcio": "1.84.5", "typing-extensions": "4.15.0", "protobuf": "7.37.1"}
    print(json.dumps(versions, sort_keys=True), flush=True)
    results = {}
    process = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    try:
        ready, _, _ = select.select([process.stdout], [], [], TIMEOUT)
        assert ready, "fixture did not report readiness"
        line = process.stdout.readline().decode().strip()
        assert line.startswith("READY "), line
        port = int(line.split()[1])
        with grpc.insecure_channel(f"127.0.0.1:{port}", options=OPTIONS) as channel, \
             grpc.insecure_channel(f"127.0.0.1:{port}", options=OPTIONS) as observer:
            grpc.channel_ready_future(channel).result(timeout=TIMEOUT)
            grpc.channel_ready_future(observer).result(timeout=TIMEOUT)
            successful_calls(channel)
            results["success_and_metadata"] = "passed"
            errors_and_bounds(channel, port)
            results["errors_and_bounds"] = "passed"
            deadlines_and_cancellation(channel, observer)
            results["deadlines_and_cancellation_witness"] = "passed"
            drain(channel, observer, process)
            results["admitted_shutdown"] = "passed"
    finally:
        if process.poll() is None:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        diagnostics = process.stderr.read().decode()
        if diagnostics:
            print(diagnostics, file=sys.stderr)
        print(json.dumps(results, sort_keys=True), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
