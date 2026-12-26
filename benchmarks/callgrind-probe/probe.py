#!/usr/bin/env python3
"""Count executed instructions per keep-alive request under Callgrind. Research only."""
import json
import re
import socket
import subprocess
import sys
from pathlib import Path

LOW, HIGH, PER_CONNECTION, REPETITIONS = 500, 5500, 100, 3
BODIES = {"plaintext": b"Hello, World!", "json": b'{"message":"Hello, World!"}'}
NUMBER = re.compile(r"([\d,]+) \(\s*[\d.]+%\)")


def request(connection, name):
    connection.sendall(b"GET /%s HTTP/1.1\r\nHost: localhost\r\n\r\n" % name.encode())
    data = b""
    while not (b"\r\n\r\n" in data and data.endswith(BODIES[name])):
        part = connection.recv(4096)
        if not part:
            raise RuntimeError(f"connection closed after {data!r}")
        data += part
    if not data.startswith(b"HTTP/1.1 200 "):
        raise RuntimeError(f"unexpected response {data!r}")


def run(binary, name, requests, output):
    command = ["valgrind", "--tool=callgrind", "--cache-sim=yes", "--branch-sim=yes",
               # Valgrind copies the cache of the host by default, and hosted runners differ.
               "--I1=32768,8,64", "--D1=32768,8,64", "--LL=33554432,16,64",
               # Costs per address show which cache lines of code one request touches.
               "--dump-instr=yes",
               f"--callgrind-out-file={output}", str(Path(sys.argv[3]).resolve()), str(binary), "fang_server"]
    log = output.with_suffix(".log")
    with log.open("wb") as errors:
        server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
        try:
            ready = server.stdout.readline().split()
            if len(ready) != 2 or ready[0] != b"READY":
                raise RuntimeError(f"server did not start: {ready!r}\n{log.read_text()}")
            for start in range(0, requests, PER_CONNECTION):
                with socket.create_connection(("127.0.0.1", int(ready[1])), timeout=60) as connection:
                    for _ in range(min(PER_CONNECTION, requests - start)):
                        request(connection, name)
            server.stdin.close()
            if server.wait(timeout=120) != 0:
                raise RuntimeError(log.read_text())
        finally:
            if server.poll() is None:
                server.kill()
                server.wait()


def annotate(output, *options):
    return subprocess.check_output(["callgrind_annotate", "--threshold=100", "--auto=no", *options, str(output)], text=True)


def rows(text):
    """Event names, totals, and exclusive counts per function."""
    events = re.search(r"^Events shown:\s+(.+)$", text, re.M).group(1).split()
    totals, functions = None, {}
    for line in text.splitlines():
        head = re.match(r"\s*(?:(?:[\d,]+ \(\s*[\d.]+%\)|\.)\s+)+", line)
        if head is None:
            continue
        cells = re.findall(r"([\d,]+) \(\s*[\d.]+%\)|(?<=\s)(\.)(?=\s)|^(\.)", head.group())
        values = [int(a.replace(",", "")) if a else 0 for a, _, _ in cells]
        if len(values) != len(events):
            continue
        label = line[head.end():].strip()
        if label == "PROGRAM TOTALS":
            totals = dict(zip(events, values))
        else:
            label = re.sub(r"^\?+:", "", re.sub(r" \[.*\]$", "", label))
            label = re.sub(r"'\d+$", "", label)
            entry = functions.setdefault(label, dict.fromkeys(events, 0))
            for event, value in zip(events, values):
                entry[event] += value
    if totals is None or not functions:
        raise RuntimeError("callgrind_annotate output was not understood")
    return totals, functions


def main():
    binary, directory = Path(sys.argv[1]), Path(sys.argv[2])
    directory.mkdir(parents=True, exist_ok=True)
    result = {}
    for name in BODIES:
        repetitions = []
        for repetition in range(REPETITIONS):
            measured = []
            for requests in (LOW, HIGH):
                output = directory / f"{name}-{requests}-{repetition}.callgrind"
                run(binary, name, requests, output)
                text = annotate(output)
                output.with_suffix(".txt").write_text(text)
                measured.append(rows(text))
            (low, low_functions), (high, high_functions) = measured
            span = HIGH - LOW
            repetitions.append({
                "total": {event: (high[event] - low[event]) / span for event in high},
                "functions": {label: (value["Ir"] - low_functions.get(label, {}).get("Ir", 0)) / span
                              for label, value in high_functions.items()},
            })
        result[name] = repetitions
        for event in repetitions[0]["total"]:
            print(name, event, "per request:", " ".join(f"{r['total'][event]:.2f}" for r in repetitions), flush=True)
        first = repetitions[0]["functions"]
        for label, value in sorted(first.items(), key=lambda item: -item[1])[:45]:
            print(f"  {value:10.1f} {label}", flush=True)
    (directory / "result.json").write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
