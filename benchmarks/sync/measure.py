"""Paired, serial Linux measurements of the reference and both candidate API paths."""
import argparse
import ctypes
import http.client
import itertools
import json
import math
from pathlib import Path
import re
import signal
import subprocess
import time

CASES = {
    "json": (1, 100, 1000),
    "http": (1024, 65536, 1048576),
    "pool": (1,),
    "prepared": (1,),
    "decode": (1, 100, 1000),
    "batch": (1, 10, 100),
}


def process_clock(pid):
    # Ubuntu glibc exposes the POSIX process clock for the child, including
    # its HTTP workers. procfs ticks cannot resolve small warmed operations.
    clock = ctypes.c_int()
    get_clock = ctypes.CDLL(None).clock_getcpuclockid
    get_clock.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    error = get_clock(pid, ctypes.byref(clock))
    if error:
        raise OSError(error, "clock_getcpuclockid")
    return clock.value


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


def debugger(command):
    return ["gdb", "-nx", "-q", "--batch", "-iex", "set debuginfod enabled off",
            "-x", str(Path(__file__).with_name("allocations.py")), "--args", *command]


def event(proc, name, profile):
    # GDB also writes stop and exit notifications to stdout in batch mode.
    for line in proc.stdout:
        fields = line.split()
        if fields[:1] == [name]:
            return fields
        if not profile:
            break
    raise ValueError(f"missing {name!r} from {proc.args}")


def counts(output):
    rows = [line for line in output.splitlines() if line.startswith(b"COUNTS ")]
    if len(rows) != 1 or not re.fullmatch(rb"COUNTS(?: [0-9]+){6}", rows[0]):
        raise ValueError("incomplete allocation counters")
    return list(map(int, rows[0].split()[1:]))


def calibrate(binary):
    output = subprocess.check_output(debugger([binary, "calibrate"]), timeout=60)
    if counts(output) != [1, 257, 1, 4096, 1, 513]:
        raise ValueError("unexpected allocate, allocate_zeroed or reallocate counters")


def sample(binary, kind, size, mode, count, profile=False):
    command = [binary, kind, mode, str(size), str(count)]
    if profile:
        command = debugger([*command, "--counters"])
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        signal.alarm(300)
        try:
            ready = event(proc, b"READY", profile)
            if kind == "http":
                port = int(ready[1])
                expected = b"x" * size
                for _ in range(16):
                    exchange(port, expected)
                if profile:
                    proc.stdin.write(b"G")
                    proc.stdin.flush()
                    if event(proc, b"ARMED", True) != [b"ARMED"]:
                        raise ValueError("counter synchronization failed")
            clock = process_clock(proc.pid)
            before = time.clock_gettime_ns(clock)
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
                done = event(proc, b"DONE", profile)
                if len(done) != 2 or done[0] != b"DONE":
                    raise ValueError(f"{kind} measurement failed")
                elapsed = int(done[1])
            cpu = time.clock_gettime_ns(clock) - before
            rss = peak_kib(proc.pid)
            raw, _ = proc.communicate(b"S", timeout=60)
            if proc.returncode:
                raise RuntimeError(f"{kind} exited with {proc.returncode}")
            if profile:
                requests = counts(raw)
                calls, allocated = sum(requests[::2]), sum(requests[1::2])
                if (kind != "pool" or mode != "fast") and (calls == 0 or allocated == 0):
                    raise ValueError("missing allocation activity")
                return dict(allocations_per_op=calls / count, allocated_bytes_per_op=allocated / count,
                            allocation_calls=calls, requested_bytes=allocated, requests=requests)
            if kind != "http":
                samples = [int(x) for x in raw.splitlines()]
            if len(samples) != count or elapsed <= 0:
                raise ValueError("incomplete sample")
        finally:
            signal.alarm(0)
            if proc.poll() is None:
                proc.kill()
    ordered = sorted(samples)
    return {
        "ops_per_s": count * 1e9 / elapsed,
        **{f"p{q}_ns": ordered[math.ceil(count * q / 100) - 1] for q in (50, 55, 95, 99)},
        "cpu_ns_per_op": cpu / count if cpu > 0 else None,
        "cpu_ns": cpu,
        "peak_rss_kib": rss,
        "latencies_ns": samples,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--operations", type=int, default=512)
    parser.add_argument("--pairs", type=int, default=4)
    parser.add_argument("--allocations-only", action="store_true")
    args = parser.parse_args()
    if not 100 <= args.operations <= 100000 or not 1 <= args.pairs <= 100:
        parser.error("use 100..100000 operations and 1..100 pairs")
    binary = str(args.binary.resolve(strict=True))
    arms = {"base": (binary, "base"), "fast": (binary, "fast")}
    if args.reference:
        arms["master"] = (str(args.reference.resolve(strict=True)), "base")
    orders = list(itertools.permutations(arms))
    signal.signal(signal.SIGALRM, timeout)
    if args.allocations_only:
        for path in sorted({path for path, _ in arms.values()}):
            calibrate(path)
    for kind in args.case or CASES:
        for size in CASES[kind]:
            if args.allocations_only:
                for arm, (path, mode) in arms.items():
                    result = sample(path, kind, size, mode, 2, profile=True)
                    print(json.dumps(dict(result, case=kind, size=size, mode=arm, profiler="rattle-heap",
                                          operations=2)), flush=True)
                continue
            for pair in range(args.pairs):
                for arm in orders[pair % len(orders)]:
                    path, mode = arms[arm]
                    result = sample(path, kind, size, mode, args.operations)
                    print(json.dumps(dict(result, case=kind, size=size, pair=pair, mode=arm,
                                          operations=args.operations)), flush=True)


if __name__ == "__main__":
    main()
