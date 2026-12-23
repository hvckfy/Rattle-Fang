#!/usr/bin/env python3
"""Independent stdlib HTTP/2 wire fixture for the bounded unary gRPC pilot.

The reused HTTP/2 wire helpers do not call Fang or a Protobuf implementation.
This is not an official gRPC client or a full conformance test.
"""
import json
from pathlib import Path
import struct
import subprocess
import sys
import time
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests"))
from http2_wire import (ACK, CONT, DATA, END, END_HEADERS, GOAWAY, HEADERS, PING,
                        RST, WINDOW, connect, literal, read_int, read_string,
                        receive, request, send, trailer_fields)

ECHO = b"/demo.Greeter/Echo"
PREFIX = b"/demo.Greeter/"
VALUE = b"\x08\x2a"


def framed(payload=b"", flag=0):
    return bytes([flag]) + struct.pack("!I", len(payload)) + payload


def initial(path, headers=(), content=b"application/grpc+proto", method=b"POST", te=True):
    block = request(path, method)
    if content is not None:
        block += literal(0, content, b"content-type")
    if te:
        block += literal(0, b"trailers", b"te")
    for name, value in headers:
        block += literal(0, value, name)
    return block


def rpc_send(sock, sid, path=ECHO, body=framed(VALUE), headers=(), content=b"application/grpc+proto",
             method=b"POST", te=True):
    block = initial(path, headers, content, method, te)
    send(sock, HEADERS, END_HEADERS | (END if not body else 0), sid, block)
    if body:
        send(sock, DATA, END, sid, body)


def initial_fields(block):
    # The existing server emits table-size zero, static indexed fields and
    # literal raw HPACK strings; no dynamic table or Huffman is used here.
    assert block and block[0] == 0x20
    static = {8: (b":status", b"200"), 9: (b":status", b"204"),
              10: (b":status", b"206"), 11: (b":status", b"304"),
              12: (b":status", b"400"), 13: (b":status", b"404"),
              14: (b":status", b"500")}
    names = {8: b":status", 28: b"content-length", 31: b"content-type"}
    pos, fields = 1, []
    while pos < len(block):
        first = block[pos]
        if first & 0x80:
            index, pos = read_int(block, pos, 7)
            assert index in static, ("unexpected indexed header", index)
            fields.append(static[index])
        else:
            assert first & 0xe0 != 0x20, "unexpected size update"
            index, pos = read_int(block, pos, 6 if first & 0x40 else 4)
            if index:
                name = names.get(index, b"other")
            else:
                name, pos = read_string(block, pos)
            value, pos = read_string(block, pos)
            fields.append((name, value))
    return fields


def rpc_collect(sock, sid):
    initial_block = None
    trailers = None
    body = bytearray()
    block = bytearray()
    header_end = False
    for _ in range(200):
        k, f, stream, payload = receive(sock)
        if k == WINDOW or (k == PING and f & ACK):
            continue
        assert stream == sid, (k, stream, sid)
        if k in (HEADERS, CONT):
            if k == HEADERS:
                assert not block
                header_end = bool(f & END)
            block.extend(payload)
            if f & END_HEADERS:
                if initial_block is None:
                    initial_block = initial_fields(bytes(block))
                else:
                    trailers = trailer_fields(bytes(block))
                    assert header_end, "trailer must be terminal"
                block.clear()
                if header_end:
                    return initial_block, bytes(body), trailers
        elif k == DATA:
            assert initial_block is not None and trailers is None and not block and not (f & END)
            body.extend(payload)
            assert len(body) <= 65536
        else:
            raise AssertionError((k, f, stream, payload))
    raise AssertionError("bounded receive work exhausted")


def assert_rpc(result, code, body=b"", message=None):
    headers, payload, trailers = result
    assert (b":status", b"200") in headers, headers
    assert (b"content-type", b"application/grpc+proto") in headers, headers
    assert (b"grpc-accept-encoding", b"identity") in headers, headers
    assert not any(name == b"content-length" for name, _ in headers), headers
    assert payload == body, (len(payload), len(body), payload[:100])
    expected = [(b"grpc-status", str(code).encode())]
    if message is not None:
        expected.append((b"grpc-message", message))
    assert trailers == expected, trailers


def success_and_metadata(port):
    with connect(port, table_zero=True) as sock:
        wire = framed(VALUE)
        send(sock, HEADERS, END_HEADERS, 1, initial(ECHO))
        send(sock, DATA, 0, 1, wire[:2])
        send(sock, DATA, 0, 1, wire[2:6])
        send(sock, DATA, END, 1, wire[6:])
        assert_rpc(rpc_collect(sock, 1), 0, wire)
        rpc_send(sock, 3, PREFIX + b"Metadata",
                 headers=[(b"trace-bin", b"Zg==, Zm8"), (b"x-id", b"value"),
                          (b"trace-bin", b"AP8,")])
        assert_rpc(rpc_collect(sock, 3), 0, wire)
        rpc_send(sock, 5, PREFIX + b"Empty")
        assert_rpc(rpc_collect(sock, 5), 0, framed())
        rpc_send(sock, 7, PREFIX + b"Metadata", headers=[(b"trace-bin", b"Zh==")])
        assert_rpc(rpc_collect(sock, 7), 3)


def errors(port):
    with connect(port, table_zero=True) as sock:
        cases = [
            (PREFIX + b"PublicError", framed(), (), 3, b"%20bad%25%0A%E9%9B%AA%20"),
            (PREFIX + b"Internal", framed(), (), 13, None),
            (PREFIX + b"Missing", framed(), (), 12, None),
            (PREFIX + b"echo", framed(), (), 12, None),
            (ECHO + b"?x", framed(), (), 12, None),
            (ECHO, b"", (), 12, None),
            (ECHO, framed() + framed(), (), 12, None),
            (ECHO, framed() + b"x", (), 13, None),
            (ECHO, b"\x00\xff\xff\xff\xff", (), 8, None),
            (ECHO, framed(flag=1), ((b"grpc-encoding", b"gzip"),), 12, None),
            (ECHO, framed(flag=1), (), 13, None),
            (ECHO, framed(flag=2), (), 13, None),
            (ECHO, framed(VALUE), ((b"grpc-timeout", b"1n"), (b"grpc-timeout", b"1S")), 3, None),
            (ECHO, framed(VALUE), ((b"grpc-encoding", b"identity"), (b"grpc-encoding", b"identity")), 3, None),
            (ECHO, framed(VALUE), ((b"te", b"trailers"),), 3, None),
            (PREFIX + b"TooLarge", framed(), (), 8, None),
            (ECHO, framed(VALUE), ((b"x-oversized", b"a" * 8100),), 8, None),
        ]
        for number, (path, body, headers, code, message) in enumerate(cases):
            sid = 1 + 2 * number
            rpc_send(sock, sid, path, body, headers)
            assert_rpc(rpc_collect(sock, sid), code, message=message)
        sid += 2
        rpc_send(sock, sid, ECHO, framed(), content=b"application/grpc-web")
        headers, body, trailers = rpc_collect(sock, sid)
        assert (b":status", b"415") in headers and body == b"" and trailers is None
        sid += 2
        rpc_send(sock, sid, ECHO, framed(), content=None)
        headers, body, trailers = rpc_collect(sock, sid)
        assert (b":status", b"415") in headers and body == b"" and trailers is None
        sid += 2
        rpc_send(sock, sid, ECHO, framed(), headers=((b"content-type", b"application/grpc+proto"),))
        headers, body, trailers = rpc_collect(sock, sid)
        assert (b":status", b"415") in headers and body == b"" and trailers is None
        sid += 2
        rpc_send(sock, sid, ECHO, framed(), te=False)
        assert_rpc(rpc_collect(sock, sid), 3)
        # The ordinary router owns non-POST method misses, never RPC dispatch.
        sid += 2
        rpc_send(sock, sid, ECHO, b"", method=b"GET")
        # Ordinary 405 may end with DATA, unlike the unary gRPC response.
        k, f, stream, data = receive(sock)
        assert k == HEADERS and stream == sid and (b":status", b"405") in initial_fields(data)


def deadlines(port):
    with connect(port, table_zero=True) as sock:
        rpc_send(sock, 1, ECHO, framed(VALUE), ((b"grpc-timeout", b"0n"),))
        assert_rpc(rpc_collect(sock, 1), 4)
        rpc_send(sock, 3, ECHO, framed(VALUE), ((b"grpc-timeout", b"xS"),))
        assert_rpc(rpc_collect(sock, 3), 3)
        # Admission precedes body completion: the short budget must not reset
        # when END_STREAM or the callback mailbox is reached.
        send(sock, HEADERS, END_HEADERS, 5, initial(ECHO, ((b"grpc-timeout", b"20m"),)))
        send(sock, PING, 0, 0, b"admitted")
        for _ in range(8):
            k, f, sid, data = receive(sock)
            if (k, f, sid, data) == (PING, ACK, 0, b"admitted"):
                break
        else:
            raise AssertionError("initial metadata admission not observed")
        time.sleep(0.15)
        send(sock, DATA, END, 5, framed(VALUE))
        assert_rpc(rpc_collect(sock, 5), 4)
        rpc_send(sock, 7, PREFIX + b"Overrun", framed(), ((b"grpc-timeout", b"500m"),))
        assert_rpc(rpc_collect(sock, 7), 4)
        rpc_send(sock, 9, PREFIX + b"OverrunCount", framed())
        assert_rpc(rpc_collect(sock, 9), 0, framed(b"\x01"))
        rpc_send(sock, 11, ECHO)
        assert_rpc(rpc_collect(sock, 11), 0, framed(VALUE))


def observe(port, expected):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        with connect(port, table_zero=True) as sock:
            rpc_send(sock, 1, PREFIX + b"Observe", framed())
            result = rpc_collect(sock, 1)
            assert result[2] == [(b"grpc-status", b"0")]
            if result[1] == framed(expected):
                return
        time.sleep(0.01)
    raise AssertionError(("cooperative callback observation timeout", expected))


def cancellation(port):
    with connect(port, table_zero=True) as sock:
        rpc_send(sock, 1, PREFIX + b"Cooperative", framed())
        observe(port, b"\x01\x00")
        send(sock, RST, 0, 1, struct.pack("!I", 8))
        observe(port, b"\x01\x01")
        rpc_send(sock, 3, ECHO)
        assert_rpc(rpc_collect(sock, 3), 0, framed(VALUE))
    with connect(port, table_zero=True) as sock:
        rpc_send(sock, 1, PREFIX + b"Cooperative", framed())
        observe(port, b"\x02\x01")
    observe(port, b"\x02\x02")
    with connect(port, table_zero=True) as sock:
        rpc_send(sock, 1, PREFIX + b"Cooperative", framed(), ((b"grpc-timeout", b"500m"),))
        assert_rpc(rpc_collect(sock, 1), 4)
    observe(port, b"\x03\x03")


def curl_probe(port):
    version = subprocess.run(["curl", "--version"], check=True, text=True, capture_output=True).stdout
    print(version, flush=True)
    features = next((line for line in version.splitlines() if line.startswith("Features:")), "")
    if "HTTP2" not in features.split():
        return "unavailable"
    with tempfile.TemporaryDirectory(prefix="fang-grpc-curl-") as directory:
        headers = Path(directory) / "headers"
        result = subprocess.run(
            ["curl", "--http2-prior-knowledge", "--fail", "--silent", "--show-error",
             "--dump-header", str(headers), "--max-time", "5",
             "--write-out", "|%{http_version}|%{http_code}", "-H", "content-type: application/grpc+proto",
             "-H", "te: trailers", "--data-binary", "@-",
             f"http://127.0.0.1:{port}/demo.Greeter/Echo"],
            check=True, input=framed(VALUE), capture_output=True)
        wire_headers = headers.read_bytes()
        assert result.stdout in (framed(VALUE) + b"|2|200", framed(VALUE) + b"|2.0|200"), result.stdout
        initial, separator, terminal = wire_headers.partition(b"\r\n\r\n")
        assert separator and initial.startswith(b"HTTP/2 200"), wire_headers
        assert b"grpc-status:" not in initial.lower() and b"content-length:" not in initial.lower(), wire_headers
        assert terminal.splitlines() == [b"grpc-status: 0"], wire_headers
    return "verified HTTP/2 wire message and grpc-status trailer"


def drain(port, process):
    with connect(port, initial_window=0, table_zero=True) as sock:
        rpc_send(sock, 1, PREFIX + b"Large", framed())
        for _ in range(8):
            k, f, sid, data = receive(sock)
            if k == WINDOW:
                continue
            assert k == HEADERS and sid == 1 and f == END_HEADERS
            assert (b":status", b"200") in initial_fields(data)
            break
        else:
            raise AssertionError("missing initial headers before drain")
        process.stdin.write(b"\n")
        process.stdin.flush()
        k, _, sid, payload = receive(sock)
        assert (k, sid) == (GOAWAY, 0)
        assert struct.unpack("!II", payload[:8]) == (1, 0)
        send(sock, WINDOW, 0, 1, struct.pack("!I", 32773))
        body = bytearray()
        for _ in range(8):
            k, f, sid, payload = receive(sock)
            assert sid == 1
            if k == DATA:
                assert not (f & END)
                body.extend(payload)
            else:
                assert k == HEADERS and f == END | END_HEADERS
                assert trailer_fields(payload) == [(b"grpc-status", b"0")]
                assert body == framed(b"x" * 32768)
                return
        raise AssertionError("drain did not send terminal status")


def main(binary):
    process = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    results = {}
    try:
        ready = process.stdout.readline().decode().strip()
        assert ready.startswith("READY "), ready
        port = int(ready.split()[1])
        for case in (success_and_metadata, errors, deadlines, cancellation):
            case(port)
            results[case.__name__] = "passed"
            print(case.__name__ + ": passed", flush=True)
        results["curl"] = curl_probe(port)
        drain(port, process)
        results["drain"] = "passed"
        assert process.wait(timeout=10) == 0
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
