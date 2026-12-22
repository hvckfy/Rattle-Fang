#!/usr/bin/env python3
"""Hosted WebSocket conformance and bounded idle-session diagnostics."""

import argparse
import base64
import collections
import concurrent.futures
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import time


IMAGE = "crossbario/autobahn-testsuite@sha256:519915fb568b04c9383f70a1c405ae3ff44ab9e35835b085239c258b6fac3074"
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
LIMIT = 65536
AGENT = "Fang"


class Fixture:
    def __init__(self, binary, output):
        self.binary = str(binary)
        self.output = output
        self.output.mkdir(parents=True, exist_ok=True)
        self.process = None

    def start(self):
        with (self.output / "stdout.log").open("w") as out, (self.output / "stderr.log").open("w") as err:
            self.process = subprocess.Popen([self.binary], stdin=subprocess.PIPE, stdout=out, stderr=err)
        deadline = time.monotonic() + 15
        try:
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError(f"fixture exited: {self.process.returncode}")
                line = (self.output / "stdout.log").read_text()
                match = re.fullmatch(r"READY (\d+)\s*", line)
                if match:
                    self.port = int(match.group(1))
                    if not 1 <= self.port <= 65535:
                        raise RuntimeError("invalid fixture port")
                    return self
                time.sleep(0.01)
            raise RuntimeError("fixture did not become ready")
        except Exception:
            self.stop()
            raise

    def stop(self):
        if self.process is None:
            return
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            code = self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise RuntimeError("fixture did not stop")
        if code != 0:
            raise RuntimeError(f"fixture exited with {code}")

    def memory(self):
        fields = {}
        for line in Path(f"/proc/{self.process.pid}/status").read_text().splitlines():
            key, _, tail = line.partition(":")
            if key in ("VmRSS", "VmHWM", "Threads"):
                value = tail.split()
                fields[key] = int(value[0]) * (1024 if key != "Threads" else 1)
        if set(fields) != {"VmRSS", "VmHWM", "Threads"}:
            raise RuntimeError("fixture process metrics unavailable")
        return fields


def read_exact(sock, length):
    result = bytearray()
    while len(result) < length:
        data = sock.recv(length - len(result))
        if not data:
            raise EOFError("connection closed before complete frame")
        result.extend(data)
    return bytes(result)


def upgrade(port):
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        key = base64.b64encode(os.urandom(16))
        sock.sendall(b"GET /echo HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade\r\n"
                     b"Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
                     + key + b"\r\n\r\n")
        head = bytearray()
        while not head.endswith(b"\r\n\r\n"):
            head.extend(read_exact(sock, 1))
            if len(head) > 8192:
                raise RuntimeError("oversized upgrade response")
        lines = bytes(head).split(b"\r\n")
        fields = {}
        for line in lines[1:]:
            if line:
                name, value = line.split(b":", 1)
                if name.lower() in fields:
                    raise RuntimeError("duplicate response field")
                fields[name.lower()] = value.strip()
        expected = base64.b64encode(hashlib.sha1(key + GUID).digest())
        if (lines[0] != b"HTTP/1.1 101 Switching Protocols" or fields.get(b"upgrade", b"").lower() != b"websocket"
                or fields.get(b"connection", b"").lower() != b"upgrade"
                or fields.get(b"sec-websocket-accept") != expected):
            raise RuntimeError(f"bad upgrade response: {head!r}")
        return sock
    except Exception:
        sock.close()
        raise


def send_frame(sock, opcode, data):
    if len(data) > LIMIT:
        raise ValueError("fixture frame exceeds limit")
    key = os.urandom(4)
    if len(data) <= 125:
        header = bytes((0x80 | opcode, 0x80 | len(data)))
    elif len(data) <= 65535:
        header = bytes((0x80 | opcode, 0xfe)) + struct.pack("!H", len(data))
    else:
        header = bytes((0x80 | opcode, 0xff)) + struct.pack("!Q", len(data))
    sock.sendall(header + key + bytes(byte ^ key[i % 4] for i, byte in enumerate(data)))


def receive_frame(sock):
    first, second = read_exact(sock, 2)
    if first & 0x70 or not first & 0x80 or second & 0x80:
        raise RuntimeError("unexpected server frame flags")
    length = second
    if length == 126:
        length = struct.unpack("!H", read_exact(sock, 2))[0]
        if length < 126:
            raise RuntimeError("nonminimal server frame length")
    elif length == 127:
        length = struct.unpack("!Q", read_exact(sock, 8))[0]
        if length < 65536:
            raise RuntimeError("nonminimal server frame length")
    if length > LIMIT:
        raise RuntimeError("oversized server frame")
    return first & 15, read_exact(sock, length)


def http_probe(port):
    start = time.monotonic_ns()
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        wire = bytearray()
        while True:
            data = sock.recv(4096)
            if not data:
                break
            wire.extend(data)
            if len(wire) > 8192:
                raise RuntimeError("oversized health response")
    if not wire.startswith(b"HTTP/1.1 200 OK\r\n") or not wire.endswith(b"\r\n\r\nok"):
        raise RuntimeError("invalid health response")
    return (time.monotonic_ns() - start) / 1e6


def p99(values):
    return sorted(values)[math.ceil(len(values) * 0.99) - 1]


def scale_sample(binary, output, clients):
    fixture = Fixture(binary, output).start()
    http_probe(fixture.port)
    sockets = []
    result = {"clients": clients, "ready": fixture.memory(), "status": "incomplete"}
    try:
        start = time.monotonic()
        for _ in range(clients):
            sockets.append(upgrade(fixture.port))
        result["open_ms"] = (time.monotonic() - start) * 1000
        result["idle"] = fixture.memory()
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            probes = list(pool.map(lambda _: http_probe(fixture.port), range(16)))
        result["http_probe_ms"] = probes
        result["http_p99_ms"] = p99(probes)

        start = time.monotonic()
        sent = []
        for i, sock in enumerate(sockets):
            payload = f"message-{i}".encode()
            sent.append((time.monotonic_ns(), payload))
            send_frame(sock, 1, payload)
        times = []
        for sock, (at, payload) in zip(sockets, sent):
            if receive_frame(sock) != (1, payload):
                raise RuntimeError("incorrect echo")
            times.append((time.monotonic_ns() - at) / 1e6)
        result["echo_ms"] = times
        result["echo_batch_rps"] = clients / (time.monotonic() - start)
        result["echo_p99_ms"] = p99(times)
        result["after"] = fixture.memory()

        if clients == 64:
            slow = upgrade(fixture.port)
            try:
                slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                slow.settimeout(0.1)
                frames = 0
                pressured = False
                try:
                    for _ in range(64):
                        send_frame(slow, 2, b"x" * LIMIT)
                        frames += 1
                except socket.timeout:
                    pressured = True
                result["slow_reader"] = {"complete_client_frames": frames, "client_send_blocked": pressured,
                                         "http_probe_ms": http_probe(fixture.port)}
            finally:
                slow.close()

        fixture.stop()
        closed = 0
        going_away = 0
        for sock in sockets:
            try:
                opcode, payload = receive_frame(sock)
                if opcode != 8 or payload != b"\x03\xe9":
                    raise RuntimeError("unexpected frame during server shutdown")
                going_away += 1
                if sock.recv(1):
                    raise RuntimeError("bytes after shutdown close")
            except (EOFError, ConnectionResetError):
                pass
            closed += 1
        result["closed"] = closed
        result["going_away"] = going_away
        result["status"] = "passed"
    finally:
        try:
            fixture.stop()
        finally:
            for sock in sockets:
                sock.close()
            (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def conformance(binary, output):
    fixture = Fixture(binary, output / "fixture").start()
    config = output / "config"
    reports = output / "reports"
    config.mkdir(parents=True, exist_ok=True)
    reports.mkdir(parents=True, exist_ok=True)
    spec = {"servers": [{"agent": AGENT, "url": f"ws://127.0.0.1:{fixture.port}/echo", "origin": None}],
            "outdir": "/reports", "cases": [f"{n}.*" for n in range(1, 8)],
            "exclude-cases": [], "exclude-agent-cases": {}}
    (config / "fuzzingclient.json").write_text(json.dumps(spec, indent=2) + "\n")
    name = f"fang-autobahn-{os.getpid()}-{time.monotonic_ns()}"
    try:
        with (output / "autobahn.log").open("w") as log:
            try:
                # Match the owner of the host-created output directory. The image
                # declares its own unprivileged user, which cannot write that mount.
                subprocess.run(["docker", "run", "--rm", "--name", name,
                                "--user", f"{os.getuid()}:{os.getgid()}",
                                "--network", "host", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                                "-e", "HOME=/tmp", "-e", "PYTHONUNBUFFERED=1", "-e", "PYPY_GC_NURSERY=4MB",
                                "-v", f"{config.resolve()}:/config:ro", "-v", f"{reports.resolve()}:/reports",
                                IMAGE, "wstest", "--mode", "fuzzingclient", "--spec", "/config/fuzzingclient.json"],
                               stdout=log, stderr=subprocess.STDOUT, timeout=1800, check=True)
            finally:
                # A timed-out Docker client must not leave the suite container running.
                subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15, check=False)
        log = (output / "autobahn.log").read_text(errors="replace")
        match = re.search(r"will run (\d+) test cases against 1 servers", log)
        cases = json.loads((reports / "index.json").read_text())[AGENT]
        if not match or len(cases) != int(match.group(1)) or not cases:
            raise RuntimeError("incomplete Autobahn case report")
        behavior = collections.Counter(row["behavior"] for row in cases.values())
        close = collections.Counter(row["behaviorClose"] for row in cases.values())
        accepted = {"OK", "INFORMATIONAL"}
        failures = {name: row for name, row in cases.items()
                    if row["behavior"] not in accepted or row["behaviorClose"] not in accepted}
        summary = {"image": IMAGE, "selected_cases": len(cases), "behavior": dict(behavior),
                   "close_behavior": dict(close), "non_strict_or_failed": failures}
        (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps({key: value for key, value in summary.items() if key != "non_strict_or_failed"}))
        if failures:
            raise RuntimeError(f"{len(failures)} non-strict or failed cases; see the independent reports")
    finally:
        fixture.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("scale", "conformance"), required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    binary = args.binary.resolve()
    if args.mode == "conformance":
        conformance(binary, args.output)
    else:
        results = []
        failed = False
        for clients in (64, 256, 1024):
            try:
                results.append(scale_sample(binary, args.output / f"clients-{clients}", clients))
            except Exception as error:
                failed = True
                results.append(dict(clients=clients, status="failed", reason=str(error)))
        (args.output / "summary.json").write_text(json.dumps(results, indent=2) + "\n")
        for row in results:
            print({key: value for key, value in row.items() if key not in ("http_probe_ms", "echo_ms")})
        if failed:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
