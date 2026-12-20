#!/usr/bin/env python3
"""Run the pinned loopback benchmark executables on a GitHub-hosted Linux runner."""

import argparse
import json
import math
import os
from pathlib import Path
import platform
import resource
import statistics
import subprocess
import sys
import time


REQUESTS = 4096
REPETITIONS = 2
ROUTINE_CLIENTS = (1, 16)
EXTENDED_CLIENTS = (64, 256, 1024)
WORKLOADS = ("plaintext", "json")
SERVER_TIMEOUT = 10
CLIENT_TIMEOUT = 120


def unavailable(reason):
    return {"value": None, "status": "unavailable", "reason": reason}


def observed(value):
    return {"value": value, "status": "measured"}


def cpu_ticks(pid):
    # The parenthesized comm field can contain spaces and closing parentheses.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])


def cpu_snapshot(pid):
    try:
        return (cpu_ticks(pid), time.monotonic())
    except (OSError, ValueError, IndexError):
        return None


def cpu_percent(before, after):
    if before is None or after is None:
        return unavailable("server CPU counters were not readable")
    ticks = after[0] - before[0]
    if ticks <= 0:
        return unavailable("server CPU delta is below the procfs clock-tick resolution")
    return observed(100 * ticks / os.sysconf("SC_CLK_TCK") / (after[1] - before[1]))


def peak_rss(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                _, value, unit = line.split()
                if unit == "kB" and int(value) > 0:
                    return observed(int(value) * 1024)
    except (OSError, ValueError):
        pass
    return unavailable("server VmHWM was not readable or not reported")


def await_port(server, stdout):
    deadline = time.monotonic() + SERVER_TIMEOUT
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"server exited before readiness: {server.returncode}")
        for line in stdout.read_text().splitlines():
            if line.startswith("READY ") and line[6:].isascii() and line[6:].isdecimal():
                port = int(line[6:])
                if 1 <= port <= 65535:
                    return port
        time.sleep(0.05)
    raise RuntimeError("server did not announce its loopback port")


def tcp_snapshot(root=Path("/proc/net")):
    counters = {}
    for file, group, names in (
        ("netstat", "TcpExt:", ("ListenOverflows", "ListenDrops", "TCPSynRetrans")),
        ("snmp", "Tcp:", ("RetransSegs",)),
    ):
        try:
            header, values = (line.split()[1:] for line in (root / file).read_text().splitlines()
                              if line.startswith(group + " "))
            fields = dict(zip(header, values, strict=True))
            for name in names:
                counters[name] = observed(int(fields[name])) if name in fields else unavailable("field absent")
        except (OSError, ValueError) as error:
            counters.update({name: unavailable(f"{file} unreadable or malformed: {error}") for name in names})
    return counters


def request_phase(client, port, workload, clients, per_client, batch, logs, phase, env, pid=None, diagnostic=None):
    stdout = logs / f"{phase}.json"
    command = [client, "-port", str(port), "-workload", workload, "-clients", str(clients),
               "-requests", str(per_client), "-batch", str(batch)]
    if diagnostic:
        if diagnostic["trace"]:
            command.append("-trace")
        command.extend(["-stagger", f"{diagnostic['stagger_ms']}ms"])
        tcp_before = tcp_snapshot()
    with stdout.open("w") as out, (logs / f"{phase}.stderr.log").open("w") as err:
        before = cpu_snapshot(pid) if pid is not None else None
        completed = subprocess.run(
            command,
            stdout=out, stderr=err, env=env, timeout=CLIENT_TIMEOUT,
        )
        after = cpu_snapshot(pid) if pid is not None else None
    if diagnostic:
        tcp_after = tcp_snapshot()
    raw = json.loads(stdout.read_text())
    times = sorted(raw["latency_ns"])
    expected = clients * per_client
    expected_connections = clients * math.ceil(per_client / batch)
    correct = (
        completed.returncode == 0 and not raw["errors"]
        and len(times) == expected and raw["connections"] == expected_connections
        and raw["elapsed_ns"] > 0
    )
    result = {
        "status": "passed" if correct else "failed",
        "expected_requests": expected,
        "successes": len(times),
        "errors": len(raw["errors"]),
        "unattempted": expected - len(times) - len(raw["errors"]),
        "connections": raw["connections"],
        "expected_connections": expected_connections,
        "client_exit_code": completed.returncode,
        "elapsed_seconds": raw["elapsed_ns"] / 1e9,
        "requests_per_second": len(times) * 1e9 / raw["elapsed_ns"] if correct else None,
        "latency_ms": {
            "average": statistics.mean(times) / 1e6,
            **{f"p{p}": times[math.ceil(len(times) * p / 100) - 1] / 1e6 for p in (50, 95, 99)},
        } if correct else None,
    }
    if diagnostic:
        result.update(
            max_latency_ms=max(times) / 1e6 if times else None,
            requests_ge_100ms=sum(t >= 100_000_000 for t in times),
            requests_ge_1s=sum(t >= 1_000_000_000 for t in times),
            server_cpu_window={
                "scope": "server process across entire client subprocess, including startup and JSON output",
                "seconds": after[1] - before[1] if before and after else None,
                "delta_ticks": after[0] - before[0] if before and after else None,
                "ticks_per_second": os.sysconf("SC_CLK_TCK"),
            },
            tcp={"scope": "runner network namespace, not per listener", "before": tcp_before, "after": tcp_after},
        )
    return result, cpu_percent(before, after)


def sample(framework, workload, clients, mode, repetition, binaries, output, env, diagnostic=None):
    prefix = f"{diagnostic['variant']}-" if diagnostic else ""
    logs = output / f"{prefix}{workload}-{mode}-{clients}-{repetition}-{framework}"
    logs.mkdir()
    batch = 1 if mode == "new-tcp" else 16
    report = {
        "framework": framework, "workload": workload, "clients": clients, "mode": mode, "repetition": repetition,
        "max_requests_per_connection": batch, "logs": logs.name,
        "status": "failed", "reason": None, "server_exit_code": None,
        "readiness": None, "warmup": None, "measurement": None,
        "server_cpu_percent": unavailable("measurement did not complete"),
        "server_peak_rss_bytes": unavailable("measurement did not complete"),
        "executable_bytes": binaries[framework].stat().st_size,
    }
    stdout = logs / "server.stdout.log"
    if diagnostic:
        report["diagnostic"] = diagnostic
    try:
        with stdout.open("w") as out, (logs / "server.stderr.log").open("w") as err:
            server = subprocess.Popen([binaries[framework]], stdin=subprocess.PIPE, stdout=out, stderr=err, env=env)
            try:
                port = await_port(server, stdout)
                for phase, count in (("readiness", 1), ("warmup", max(4, 1024 // clients))):
                    report[phase], _ = request_phase(
                        binaries["client"], port, workload, 1 if phase == "readiness" else clients,
                        count, 1 if phase == "readiness" else batch, logs, phase, env,
                    )
                    if report[phase]["status"] != "passed":
                        raise RuntimeError(f"{phase} workload failed")

                report["measurement"], report["server_cpu_percent"] = request_phase(
                    binaries["client"], port, workload, clients,
                    (diagnostic["requests"] if diagnostic else REQUESTS) // clients, batch, logs, "measurement", env,
                    server.pid, diagnostic,
                )
                report["server_peak_rss_bytes"] = peak_rss(server.pid)
                if report["measurement"]["status"] != "passed":
                    raise RuntimeError("measured workload failed")
            finally:
                # EOF requests cooperative shutdown; never leave a stuck server running.
                server.stdin.close()
                try:
                    report["server_exit_code"] = server.wait(timeout=SERVER_TIMEOUT)
                except subprocess.TimeoutExpired:
                    server.kill()
                    report["server_exit_code"] = server.wait()
        if report["server_exit_code"] != 0:
            raise RuntimeError(f"server did not shut down cleanly: {report['server_exit_code']}")
        report["status"] = "passed"
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
        report["reason"] = str(error)
    return report


def summary(report):
    def show(value):
        return "n/a" if value is None else f"{value:.2f}"

    if report["matrix"] == "diagnostic":
        return (f"## Manual batch diagnostics: {report['status']}\n\n"
                f"{len(report['samples'])} sample records. See `diagnostic-results.json` and the "
                "per-sample timelines; this is not a routine or extended comparison.\n")

    lines = [
        "## Fang vs. Gin loopback benchmark",
        "",
        f"Status: **{report['status']}** · `{report['matrix']}` · Fang `{report['metadata']['fang_commit']}`",
        "",
        "| Payload | Mode | Clients | Rep | Server | Req/s | Avg ms | P50 ms | P95 ms | P99 ms | OK / errors | CPU % | Peak MiB | Binary bytes |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for row in report["samples"]:
        m = row["measurement"] or {}
        latency = m.get("latency_ms") or {}
        rss = row["server_peak_rss_bytes"]["value"]
        lines.append(
            f"| {row['workload']} | {row['mode']} | {row['clients']} | {row['repetition']} | {row['framework']} | "
            f"{show(m.get('requests_per_second'))} | {show(latency.get('average'))} | "
            f"{show(latency.get('p50'))} | {show(latency.get('p95'))} | {show(latency.get('p99'))} | "
            f"{m.get('successes', 'n/a')} / {m.get('errors', 'n/a')} | {show(row['server_cpu_percent']['value'])} | "
            f"{show(rss / 2**20 if rss is not None else None)} | {row['executable_bytes']} |"
        )
    if report["status"] == "passed":
        lines += [
            "", "### Fang relative to Gin (per-framework medians)", "",
            "| Payload | Mode | Clients | Fang req/s | Gin req/s | Req/s delta | P99 delta |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for comparison in report["comparisons"]:
            lines.append(
                f"| {comparison['workload']} | {comparison['mode']} | {comparison['clients']} | "
                f"{show(comparison['fang_rps_median'])} | {show(comparison['gin_rps_median'])} | "
                f"{comparison['rps_delta_percent']:+.2f}% | {comparison['p99_delta_percent']:+.2f}% |"
            )
    else:
        lines += ["", "The matrix did not complete; do not treat these rows as a comparison."]
    lines += ["", "See `results.json` and the per-sample logs for metadata, raw latency, and unavailable metric reasons."]
    return "\n".join(lines) + "\n"


def compare(workload, mode, clients, samples):
    def medians(framework):
        rows = [r["measurement"] for r in samples if r["framework"] == framework]
        return (statistics.median(r["requests_per_second"] for r in rows),
                statistics.median(r["latency_ms"]["p99"] for r in rows))

    fang_rps, fang_p99 = medians("fang")
    gin_rps, gin_p99 = medians("gin")
    return {
        "workload": workload, "mode": mode, "clients": clients,
        "fang_rps_median": fang_rps, "gin_rps_median": gin_rps,
        "fang_p99_ms_median": fang_p99, "gin_p99_ms_median": gin_p99,
        "rps_delta_percent": 100 * (fang_rps / gin_rps - 1),
        "p99_delta_percent": 100 * (fang_p99 / gin_p99 - 1),
    }


def metadata(cpus, binaries, output):
    with (output / "go-build-info.log").open("w") as log:
        subprocess.run(["go", "version", "-m", binaries["gin"], binaries["client"]], stdout=log, check=True)
    cpu_info = Path("/proc/cpuinfo").read_text().splitlines()
    quota = Path("/sys/fs/cgroup/cpu.max")
    return {
        "fang_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "rattle_commit": os.environ["RATTLE_COMMIT"],
        "bazel_version": subprocess.check_output(["bazel", "--version"], text=True).strip(),
        "go_version": subprocess.check_output(["go", "version"], text=True).strip(),
        "gin_version": "v1.12.0",
        "gin_commit": "73726dc606796a025971fe451f0aa6f1b9b847f6",
        "go_build_info": "go-build-info.log",
        "python_version": platform.python_version(),
        "runner": "ubuntu-24.04",
        "runner_image": os.getenv("ImageVersion"),
        "run_id": os.getenv("GITHUB_RUN_ID"),
        "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
        "uname": platform.uname()._asdict(),
        "cpu_model": next((line.split(":", 1)[1].strip() for line in cpu_info if line.startswith("model name")), None),
        "cpu_affinity": cpus,
        "root_cgroup_cpu_max": quota.read_text().strip() if quota.is_file() else None,
        "open_file_limit": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
        "go_max_procs": len(cpus),
        "fang_optimization": "rattle_binary o3 = True",
        "fang_workers": 64,
        "fang_queue_capacity": 1024,
        "fang_server_connection_request_cap": 100,
    }


def diagnostic_cases():
    for workload in WORKLOADS:
        for clients in EXTENDED_CLIENTS:
            for mode in ("keep-alive", "new-tcp"):
                variants = [("baseline", REQUESTS, 0, True)]
                if (workload, clients, mode) in (("json", 256, "keep-alive"), ("json", 1024, "new-tcp")):
                    variants += [("long", 16384, 0, True), ("spread", REQUESTS, 50, True),
                                 ("untraced", REQUESTS, 0, False)]
                for repetition in range(1, REPETITIONS + 1):
                    for variant, requests, stagger_ms, trace in (variants if repetition % 2 else reversed(variants)):
                        for framework in (("fang", "gin") if repetition % 2 else ("gin", "fang")):
                            yield (framework, workload, clients, mode, repetition,
                                   dict(variant=variant, requests=requests, stagger_ms=stagger_ms, trace=trace))


def trace_overhead(samples):
    elapsed = {}
    for row in samples:
        key = tuple(row[name] for name in ("framework", "workload", "clients", "mode", "repetition"))
        elapsed.setdefault(key, {})[row["diagnostic"]["variant"]] = row["measurement"]["elapsed_seconds"]
    return [
        {"framework": framework, "workload": workload, "clients": clients, "mode": mode, "repetition": rep,
         "traced_seconds": pair["baseline"], "untraced_seconds": pair["untraced"],
         "batch_elapsed_delta_percent": 100 * (pair["baseline"] / pair["untraced"] - 1)}
        for (framework, workload, clients, mode, rep), pair in elapsed.items()
        if "baseline" in pair and "untraced" in pair
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", choices=("routine", "extended", "diagnostic"), required=True)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    binaries = {name: args.bin_dir.resolve() / name for name in ("fang", "gin", "client")}
    cpus = sorted(os.sched_getaffinity(0))
    env = dict(os.environ, GOMAXPROCS=str(len(cpus)))
    report = {
        "schema_version": 1, "matrix": args.matrix, "status": "incomplete",
        "metadata": metadata(cpus, binaries, args.output), "samples": [], "comparisons": [],
    }
    levels = ROUTINE_CLIENTS + EXTENDED_CLIENTS if args.matrix == "extended" else ROUTINE_CLIENTS

    def publish():
        filename = "diagnostic-results.json" if args.matrix == "diagnostic" else "results.json"
        (args.output / filename).write_text(json.dumps(report, indent=2) + "\n")
        (args.output / "summary.md").write_text(summary(report))

    if args.matrix == "diagnostic":
        for framework, workload, clients, mode, repetition, diagnostic in diagnostic_cases():
            row = sample(framework, workload, clients, mode, repetition, binaries, args.output, env, diagnostic)
            report["samples"].append(row)
            if row["status"] != "passed":
                report["status"] = "failed"
                publish()
                print(f"{row['logs']}: {row['reason']}", file=sys.stderr)
                return 1
            publish()
        report["trace_overhead_pairs"] = trace_overhead(report["samples"])
        report["status"] = "passed"
        publish()
        return 0

    for workload in WORKLOADS:
        for clients in levels:
            for mode in ("keep-alive", "new-tcp"):
                first = len(report["samples"])
                for repetition in range(1, REPETITIONS + 1):
                    order = ("fang", "gin") if repetition % 2 else ("gin", "fang")
                    for framework in order:
                        row = sample(framework, workload, clients, mode, repetition, binaries, args.output, env)
                        report["samples"].append(row)
                        if row["status"] != "passed":
                            report["status"] = "failed"
                            publish()
                            print(f"{row['logs']}: {row['reason']}", file=sys.stderr)
                            return 1
                        publish()
                report["comparisons"].append(compare(workload, mode, clients, report["samples"][first:]))
    report["status"] = "passed"
    publish()
    return 0


if __name__ == "__main__":
    sys.exit(main())
