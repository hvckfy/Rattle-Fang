"""Paired, serial Linux measurements of the same candidate's two API paths."""
import argparse
import http.client
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time

CASES = {
    "json": (1, 100, 1000),
    "http": (1024, 65536, 1048576),
    "pool": (1,),
    "prepared": (1,),
    "decode": (1, 100, 1000),
    "batch": (1, 10, 100),
}


def cpu_ticks(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])


def peak_kib(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    return int(re.search(r"^VmHWM:\s*(\d+) kB", status, re.M)[1])


def exchange(port, expected):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        client.request("GET", "/body", headers={"Connection": "close"})
        response = client.getresponse()
        if response.status != 200 or response.read(len(expected) + 1) != expected:
            raise ValueError("unexpected HTTP response")
    finally:
        client.close()


def timeout(*_):
    raise TimeoutError("sync benchmark deadline exceeded")


def sample(binary, kind, size, mode, count, profile=None):
    command = [binary, kind, mode, str(size), str(count)]
    if profile:
        command = ["valgrind", "--tool=memcheck", "--leak-check=no", "--error-exitcode=91",
                   f"--log-file={profile}", *command, "--counters"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        signal.alarm(300)
        try:
            ready = proc.stdout.readline().split()
            if not ready or ready[0] != b"READY":
                raise ValueError(f"{kind} startup failed")
            if kind == "http":
                port = int(ready[1])
                expected = b"x" * size
                for _ in range(16):
                    exchange(port, expected)
            before = cpu_ticks(proc.pid)
            if kind == "http":
                samples = []
                start = time.monotonic_ns()
                for _ in range(count):
                    tick = time.monotonic_ns()
                    exchange(port, expected)
                    samples.append(time.monotonic_ns() - tick)
                elapsed = time.monotonic_ns() - start
            else:
                proc.stdin.write(b"G")
                proc.stdin.flush()
                done = proc.stdout.readline().split()
                if len(done) != 2 or done[0] != b"DONE":
                    raise ValueError(f"{kind} measurement failed")
                elapsed = int(done[1])
            ticks = cpu_ticks(proc.pid) - before
            rss = peak_kib(proc.pid)
            raw, _ = proc.communicate(b"S", timeout=60)
            if proc.returncode:
                raise RuntimeError(f"{kind} exited with {proc.returncode}")
            if profile:
                return {}
            if kind != "http":
                samples = [int(x) for x in raw.splitlines()]
            if len(samples) != count or elapsed <= 0:
                raise ValueError("incomplete sample")
        finally:
            signal.alarm(0)
            if proc.poll() is None:
                proc.kill()
    return {
        "ops_per_s": count * 1e9 / elapsed,
        "p99_ns": sorted(samples)[math.ceil(count * .99) - 1],
        "cpu_ns_per_op": ticks * 1e9 / os.sysconf("SC_CLK_TCK") / count if ticks else None,
        "cpu_ticks": ticks,
        "peak_rss_kib": rss,
        "latencies_ns": samples,
    }


def allocation_totals(binary, kind, size, mode, count):
    # Instrument a different process. Never include profiler cost in timing.
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "memcheck"
        sample(binary, kind, size, mode, count, log)
        match = re.search(r"total heap usage: ([\d,]+) allocs, [\d,]+ frees, ([\d,]+) bytes allocated",
                          log.read_text())
        if not match:
            raise ValueError("no allocator counters")
        return tuple(int(value.replace(",", "")) for value in match.groups())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--operations", type=int, default=512)
    parser.add_argument("--pairs", type=int, default=4)
    parser.add_argument("--allocations", action="store_true")
    args = parser.parse_args()
    if not 100 <= args.operations <= 100000 or not 1 <= args.pairs <= 100:
        parser.error("use 100..100000 operations and 1..100 pairs")
    binary = str(args.binary.resolve(strict=True))
    signal.signal(signal.SIGALRM, timeout)
    for kind in args.case or CASES:
        for size in CASES[kind]:
            for pair in range(args.pairs):
                modes = ("base", "fast") if pair % 2 == 0 else ("fast", "base")
                for mode in modes:
                    result = sample(binary, kind, size, mode, args.operations)
                    print(json.dumps(dict(result, case=kind, size=size, pair=pair, mode=mode,
                                          operations=args.operations)), flush=True)
            if args.allocations:
                for mode in ("base", "fast"):
                    low, high = [allocation_totals(binary, kind, size, mode, k) for k in (16, 48)]
                    if min(low) == 0 or high[0] < low[0] or high[1] < low[1]:
                        raise ValueError("allocator counters missing or inconclusive")
                    print(json.dumps(dict(case=kind, size=size, mode=mode, profiler="memcheck",
                                          allocations_per_op=(high[0] - low[0]) / 32,
                                          allocated_bytes_per_op=(high[1] - low[1]) / 32,
                                          totals_16=low, totals_48=high)), flush=True)


if __name__ == "__main__":
    main()
