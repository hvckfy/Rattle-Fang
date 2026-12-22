#!/usr/bin/env python3
"""Exercise the optional profiler on a proof-enabled Fang fixture in hosted Linux CI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import selectors
import statistics
import subprocess
import sys
import time

CLIENTS = 4
PER_CLIENT = 256
REPS = 3
WORKLOADS = ("wait", "cpu", "buffer")


def expected(workload):
    if workload == "wait":
        return b"wait"
    if workload == "buffer":
        return b"x" * 65536
    value = len("/cpu")
    mask = (1 << 64) - 1
    for _ in range(100_000):
        value = ((((value << 7) | (value >> 57)) & mask) * 3 + 1) & mask
    return value.to_bytes(8, "little")


def load(port, workload):
    payload = expected(workload)
    def client():
        durations = []
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            for index in range(PER_CLIENT):
                begin = time.monotonic_ns()
                connection.request("GET", "/" + workload,
                                   headers={"Connection": "close" if (index + 1) % 16 == 0 else "keep-alive"})
                response = connection.getresponse()
                if response.status != 200 or response.read() != payload:
                    raise RuntimeError("incorrect response")
                durations.append(time.monotonic_ns() - begin)
        finally:
            connection.close()
        return durations
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=CLIENTS) as executor:
        futures = [executor.submit(client) for _ in range(CLIENTS)]
        durations = sorted(n for future in futures for n in future.result())
    elapsed = time.monotonic() - start
    return {"requests": len(durations), "elapsed_seconds": elapsed,
            "requests_per_second": len(durations) / elapsed,
            "p99_ns": durations[(len(durations) * 99 + 99) // 100 - 1]}


def parse_stages(stdout):
    stages = {}
    for line in stdout.splitlines():
        if line.startswith("STAGE "):
            _, name, *numbers = line.split()
            if name not in ("wait_handler", "cpu_handler", "response_buffer_handler") or name in stages:
                raise RuntimeError("invalid stage")
            stages[name] = dict(zip(("calls", "selected", "measured", "missing_clock",
                                     "total_ns", "max_ns", "observed_bytes"), map(int, numbers), strict=True))
    return stages


def one(binary, workload, instrumented, mode, directory):
    directory.mkdir()
    with (directory / "stderr.log").open("w") as err:
        server = subprocess.Popen([str(binary)] + (["--instrument"] if instrumented else []),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True)
        observer = None
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(server.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=10):
                    raise RuntimeError("server failed to announce readiness")
                ready = server.stdout.readline().strip().split()
            if len(ready) != 2 or ready[0] != "READY":
                raise RuntimeError("invalid readiness line")
            port = int(ready[1])
            if mode is not None:
                observer = subprocess.Popen([sys.executable, str(Path(__file__).with_name("fang_prof.py")),
                                             "--pid", str(server.pid), "--seconds", "0.5",
                                             "--interval", "0.1", "--perf", mode,
                                             "--output", str(directory / "process")])
                # The observer also sees startup and idle; not a pure workload-only interval.
                time.sleep(0.1)
            result = load(port, workload)
            if observer is not None and observer.wait(timeout=10):
                raise RuntimeError("external profiler failed")
            server.stdin.close()
            server.stdin = None
            stdout, _ = server.communicate(timeout=10)
            if server.returncode:
                raise RuntimeError("server failed")
        finally:
            if observer is not None and observer.poll() is None:
                observer.kill()
                observer.wait()
            if server.poll() is None:
                server.kill()
                server.wait()
    stages = parse_stages(stdout)
    if instrumented:
        stage = stages[{"wait": "wait_handler", "cpu": "cpu_handler", "buffer": "response_buffer_handler"}[workload]]
        assert stage["calls"] == CLIENTS * PER_CLIENT, stage
        assert stage["selected"] == stage["calls"] // 16, stage
        assert stage["measured"] + stage["missing_clock"] == stage["selected"], stage
        assert stage["measured"] > 0 and stage["total_ns"] >= stage["max_ns"], stage
        assert stage["observed_bytes"] == (65536 * stage["measured"] if workload == "buffer" else 0), stage
        for other in stages.values():
            if other is not stage:
                assert other["calls"] == 0, stages
    else:
        assert not stages, stages
    result.update(workload=workload, arm="instrumented" if instrumented else "baseline",
                  external_mode=mode, stages=stages)
    if mode is not None:
        report = json.loads((directory / "process" / "profile.json").read_text())
        assert report["status"] == "complete"
        assert report["cpu"]["status"] == "measured"
        assert report["samples"][-1]["status_memory_bytes"]["value"]["VmRSS"]["status"] == "measured"
        result["external_profile"] = str(directory.name + "/process/profile.json")
    return result


def elf_capabilities(binary):
    def run(option):
        try:
            return subprocess.check_output(["readelf", option, str(binary)],
                                           text=True, timeout=5, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
    sections = run("-SW")
    symbols = run("-Ws")
    return {"section_presence": {section: section in sections if sections is not None else None
                                 for section in (".debug_info", ".debug_line", ".eh_frame", ".symtab", ".dynsym")},
            "function_symbol_entries": sum(" FUNC " in line for line in symbols.splitlines()) if symbols is not None else None,
            "call_stack_fidelity": "not established; section presence is not an unwind verification",
            "source_line_or_inlining_fidelity": "not established; no source-level attribution"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir()
    binary = args.binary.resolve()
    rows = []
    for workload in WORKLOADS:
        for rep in range(REPS):
            for instrumented in ((False, True) if rep % 2 == 0 else (True, False)):
                rows.append(one(binary, workload, instrumented, None,
                                args.output / f"{workload}-{rep}-{int(instrumented)}"))
        rows.append(one(binary, workload, False, "none", args.output / f"{workload}-external"))
    for mode in ("stat", "flat"):
        rows.append(one(binary, "cpu", False, mode, args.output / f"cpu-{mode}"))
    try:
        paranoid = Path("/proc/sys/kernel/perf_event_paranoid").read_text().strip()
    except OSError:
        paranoid = None
    summary = {"schema_version": 1, "clients": CLIENTS, "requests_per_client": PER_CLIENT,
               "repetitions": REPS, "perf_event_paranoid": paranoid, "elf": elf_capabilities(binary),
               "samples": rows, "comparison": {}}
    for workload in WORKLOADS:
        med = {}
        for arm in ("baseline", "instrumented"):
            group = [r for r in rows if r["workload"] == workload and r["arm"] == arm and r["external_mode"] is None]
            med[arm] = {"rps": statistics.median(r["requests_per_second"] for r in group),
                        "p99_ns": statistics.median(r["p99_ns"] for r in group)}
        summary["comparison"][workload] = med
    (args.output / "comparison.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"comparison": summary["comparison"], "elf": summary["elf"],
                      "perf_event_paranoid": paranoid}, indent=2))


if __name__ == "__main__":
    main()
