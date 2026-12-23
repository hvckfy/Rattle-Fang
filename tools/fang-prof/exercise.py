#!/usr/bin/env python3
"""Exercise the optional profiler on a proof-enabled Fang fixture in hosted Linux CI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import hashlib
import os
import platform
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
                connection.request("POST" if workload == "buffer" else "GET", "/" + workload,
                                   body=b"b" * 16384 if workload == "buffer" else None,
                                   headers={"Connection": "close" if (index + 1) % 16 == 0 else "keep-alive"})
                response = connection.getresponse()
                if response.status != 200 or response.getheader("X-Profile-Fixture") != "yes" or response.read() != payload:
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


def parse_stages(stdout, prefix, names):
    stages = {}
    for line in stdout.splitlines():
        if line.startswith(prefix + " "):
            _, name, *numbers = line.split()
            if name not in names or name in stages:
                raise RuntimeError("invalid stage")
            stages[name] = dict(zip(("calls", "selected", "measured", "missing_clock",
                                     "total_ns", "max_ns", "observed_bytes"), map(int, numbers), strict=True))
    return stages


CORE_NAMES = ('head_buffer', 'body_read', 'socket_fill', 'socket_write', 'route_lookup', 'dispatch',
              'pre_middleware', 'post_middleware', 'context_pre', 'handler', 'serialize', 'readiness',
              'socket_receive', 'socket_body_read', 'worker_wait', 'admission', 'slot_claim', 'body_reservation',
              'park', 'release', 'finish', 'suspend', 'resume', 'exchange',
              'accept_call', 'watch_join', 'watch_leave')


MAX_TRACE = 65536
MAX_U64 = (1 << 64) - 1


def trace_distribution(events):
    values = sorted(event["duration_ns"] for event in events)
    count = len(values)
    result = {"count": count, "total_ns": sum(values),
              "correlated_count": sum(event["correlation"] is not None for event in events)}
    for label, per_mille in (("p50_ns", 500), ("p95_ns", 950), ("p99_ns", 990), ("p999_ns", 999)):
        result[label] = values[(count * per_mille + 999) // 1000 - 1] if count else None
    return result


def numeric_fields(line, count):
    parts = line.split()
    if len(parts) != count or any(not part.isascii() or not part.isdecimal() or len(part) > 20 for part in parts):
        raise RuntimeError("invalid timeline numeric fields")
    values = [int(part) for part in parts]
    if any(v > MAX_U64 for v in values):
        raise RuntimeError("timeline number exceeds u64")
    return values


def parse_timeline(stdout):
    names = {}
    meta = None
    events = []
    for line in stdout.splitlines():
        if line.startswith("TRACE_STAGE "):
            parts = line.split()
            if len(parts) != 3:
                raise RuntimeError("invalid timeline vocabulary")
            stage, = numeric_fields(parts[1], 1)
            name = parts[2]
            if stage >= len(CORE_NAMES) or stage in names or name in names.values() or name not in CORE_NAMES:
                raise RuntimeError("invalid timeline stage")
            names[stage] = name
        elif line.startswith("TRACE_META "):
            if meta is not None:
                raise RuntimeError("duplicate timeline metadata")
            values = numeric_fields(line[len("TRACE_META "):], 8)
            meta = dict(zip(("sample_rate", "capacity", "recorded", "capacity_dropped", "missing_clock",
                             "contended_dropped", "counter_overflow", "generation_exhausted"), values, strict=True))
            if not (1 <= meta["sample_rate"] <= MAX_TRACE and 1 <= meta["capacity"] <= MAX_TRACE
                    and meta["recorded"] <= meta["capacity"] and meta["counter_overflow"] in (0, 1)
                    and meta["generation_exhausted"] in (0, 1)):
                raise RuntimeError("invalid timeline bounds")
        elif line.startswith("TRACE_EVENT "):
            if meta is None or len(events) >= meta["capacity"]:
                raise RuntimeError("timeline exceeds capacity or lacks metadata")
            stage, slot, generation, ordinal, start, duration, logical_bytes = numeric_fields(line[len("TRACE_EVENT "):], 7)
            if stage not in names or (generation == 0 and (slot != 0 or ordinal != 0)) or (generation != 0 and ordinal == 0):
                raise RuntimeError("invalid timeline correlation")
            events.append({"stage": names[stage], "correlation": None if generation == 0 else
                           {"slot": slot, "generation": generation, "ordinal": ordinal},
                           "start_ns": start, "duration_ns": duration, "logical_bytes": logical_bytes})
    if meta is None:
        if names or events:
            raise RuntimeError("timeline lacks metadata")
        return None
    if set(names.values()) != set(CORE_NAMES) or len(events) != meta["recorded"]:
        raise RuntimeError("incomplete timeline")
    meta["selected_outcomes"] = None if meta["counter_overflow"] else sum(meta[key] for key in
        ("recorded", "capacity_dropped", "missing_clock", "contended_dropped"))
    groups = {name: [] for name in CORE_NAMES}
    for event in events:
        groups[event["stage"]].append(event)
    return {"metadata": meta, "clock": "process-local monotonic ns relative to trace initialization",
            "events": events, "stages": {name: trace_distribution(group) for name, group in groups.items()}}


def validate_fixture_correlation(timeline):
    # The fixed synchronous fixture has no deferred/upgrade dispatch. When both
    # spans were retained, handler work must lie inside its exchange.
    by_id = {}
    for event in timeline["events"]:
        correlation = event["correlation"]
        if correlation is not None:
            key = (correlation["slot"], correlation["generation"], correlation["ordinal"])
            by_id.setdefault(key, []).append(event)
    compared = 0
    for events in by_id.values():
        exchanges = [e for e in events if e["stage"] == "exchange"]
        handlers = [e for e in events if e["stage"] == "handler"]
        for handler in handlers:
            if exchanges:
                assert any(exchange["start_ns"] <= handler["start_ns"] and
                           handler["start_ns"] + handler["duration_ns"] <= exchange["start_ns"] + exchange["duration_ns"]
                           for exchange in exchanges), events
                compared += 1
    assert compared > 0, "no retained correlated handler/exchange pairs"


def one(binary, workload, instrumented, mode, directory, core=False):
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
    stages = parse_stages(stdout, "STAGE", ("wait_handler", "cpu_handler", "response_buffer_handler"))
    core_stages = parse_stages(stdout, "CORE_STAGE", CORE_NAMES)
    timeline = parse_timeline(stdout)
    if core:
        assert timeline is not None
        assert timeline["metadata"]["recorded"] > 0 and not timeline["metadata"]["counter_overflow"]
        assert not timeline["metadata"]["generation_exhausted"]
        validate_fixture_correlation(timeline)
        assert set(core_stages) == set(CORE_NAMES), core_stages
        for stage in core_stages.values():
            assert stage["selected"] == (stage["calls"] + 15) // 16, stage
            assert stage["measured"] + stage["missing_clock"] == stage["selected"], stage
            assert stage["total_ns"] >= stage["max_ns"], stage
        for name in ("head_buffer", "dispatch", "handler", "serialize", "post_middleware", "socket_write"):
            assert core_stages[name]["calls"] >= CLIENTS * PER_CLIENT, (name, core_stages[name])
            assert core_stages[name]["measured"] > 0, (name, core_stages[name])
        # Fixed localhost fixture sends short whole headers; this guards against
        # accidental per-byte span placement, not arbitrary TCP fragmentation.
        assert core_stages["head_buffer"]["calls"] <= CLIENTS * PER_CLIENT * 16, core_stages["head_buffer"]
        if workload == "buffer":
            assert core_stages["socket_body_read"]["measured"] > 0
            assert core_stages["serialize"]["observed_bytes"] > 0
            assert core_stages["body_reservation"]["observed_bytes"] > 0
    else:
        assert not core_stages, core_stages
        assert timeline is None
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
    result.update(workload=workload, arm="core_instrumented" if core else "instrumented" if instrumented else "baseline",
                  external_mode=mode, stages=stages, core_stages=core_stages, timeline=timeline)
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


def comparison_markdown(report):
    lines = ["# Matched Fang profiling workloads", "",
             f"Revision: {report['revision']}", "",
             "Elapsed spans overlap and are not exclusive CPU. Offered bytes are logical sizes, "
             "not allocation or resident memory.", "",
             "| Workload | Arm | Median req/s | Median P99 (ms) |",
             "| --- | --- | ---: | ---: |"]
    for workload, arms in report["comparison"].items():
        for arm, metrics in arms.items():
            lines.append(f"| {workload} | {arm} | {metrics['rps']:.2f} | {metrics['p99_ns']/1e6:.3f} |")
    for workload in WORKLOADS:
        core = [row["core_stages"] for row in report["samples"]
                if row["workload"] == workload and row["core_stages"]]
        if not core:
            continue
        lines += ["", f"## {workload}: isolated core spans", "",
                  "Totals over the matched repetitions; mean uses measured spans only.", "",
                  "| Stage | Calls | Selected | Measured | Missing clock | Mean elapsed (µs) | Offered bytes |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for name in CORE_NAMES:
            totals = {key: sum(row[name][key] for row in core)
                      for key in ("calls", "selected", "measured", "missing_clock", "total_ns", "observed_bytes")}
            mean = f"{totals['total_ns'] / totals['measured'] / 1000:.3f}" if totals["measured"] else "n/a"
            lines.append(f"| {name} | {totals['calls']} | {totals['selected']} | {totals['measured']} | "
                         f"{totals['missing_clock']} | {mean} | {totals['observed_bytes']} |")
        traces = [row["timeline"] for row in report["samples"]
                  if row["workload"] == workload and row["timeline"] is not None]
        if traces:
            lines += ["", "### Retained timeline distribution", "",
                      "Nearest-rank percentiles across retained spans, not exclusive CPU. "
                      "Drops and missing clocks may bias this distribution.", "",
                      "| Stage | Retained | Correlated | Total (µs) | P50 (µs) | P95 (µs) | P99 (µs) | P99.9 (µs) |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
            grouped = {name: [] for name in CORE_NAMES}
            for trace in traces:
                for event in trace["events"]:
                    grouped[event["stage"]].append(event)
            for name in CORE_NAMES:
                distribution = trace_distribution(grouped[name])
                metrics = [f"{distribution[key] / 1000:.3f}" if distribution[key] is not None else "n/a"
                           for key in ("total_ns", "p50_ns", "p95_ns", "p99_ns", "p999_ns")]
                lines.append(f"| {name} | {distribution['count']} | {distribution['correlated_count']} | "
                             + " | ".join(metrics) + " |")
            labels = ("recorded", "capacity_dropped", "contended_dropped", "missing_clock")
            counts = {key: sum(trace["metadata"][key] for trace in traces) for key in labels}
            lines += ["", "; ".join(f"{key}: {value}" for key, value in counts.items()) + "."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--core-binary", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir()
    binary = args.binary.resolve()
    core_binary = args.core_binary.resolve() if args.core_binary else None
    rows = []
    for workload in WORKLOADS:
        for rep in range(REPS):
            arms = ["baseline", "instrumented", "core_instrumented"] if core_binary else ["baseline", "instrumented"]
            # Each arm occupies each position once over three repetitions.
            order = arms[rep % len(arms):] + arms[:rep % len(arms)]
            for arm in order:
                core = arm == "core_instrumented"
                rows.append(one(core_binary if core else binary, workload, arm == "instrumented", None,
                                args.output / f"{workload}-{rep}-{arm}", core=core))
        rows.append(one(binary, workload, False, "none", args.output / f"{workload}-external"))
    for mode in ("stat", "flat"):
        rows.append(one(binary, "cpu", False, mode, args.output / f"cpu-{mode}"))
    try:
        paranoid = Path("/proc/sys/kernel/perf_event_paranoid").read_text().strip()
    except OSError:
        paranoid = None
    summary = {"schema_version": 2, "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
               "toolchain": os.environ.get("RATTLE_COMMIT"), "runner": platform.machine(),
               "cpu_affinity": sorted(os.sched_getaffinity(0)),
               "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
               "core_binary_sha256": hashlib.sha256(core_binary.read_bytes()).hexdigest() if core_binary else None,
               "clients": CLIENTS, "requests_per_client": PER_CLIENT,
               "repetitions": REPS, "perf_event_paranoid": paranoid, "elf": elf_capabilities(binary),
               "samples": rows, "comparison": {}}
    for workload in WORKLOADS:
        med = {}
        for arm in (("baseline", "instrumented", "core_instrumented") if core_binary else ("baseline", "instrumented")):
            group = [r for r in rows if r["workload"] == workload and r["arm"] == arm and r["external_mode"] is None]
            med[arm] = {"rps": statistics.median(r["requests_per_second"] for r in group),
                        "p99_ns": statistics.median(r["p99_ns"] for r in group)}
        summary["comparison"][workload] = med
    (args.output / "comparison.json").write_text(json.dumps(summary, indent=2) + "\n")
    (args.output / "comparison.md").write_text(comparison_markdown(summary))
    print(json.dumps({"comparison": summary["comparison"], "elf": summary["elf"],
                      "perf_event_paranoid": paranoid}, indent=2))


if __name__ == "__main__":
    main()
