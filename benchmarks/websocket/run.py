#!/usr/bin/env python3
"""Compare matched WebSocket routes on the exact same hosted Linux runner."""
import argparse
import functools
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import time

FRAMEWORKS = ("fang", "gin", "axum")
CLIENTS = (64, 256, 1024)
REPETITIONS = 3
SERVER_TIMEOUT = 15
SAMPLE_TIMEOUT = 150
PHASES = ("upgrade", "idle", "mixed_http", "text", "binary", "ping")
REPORT_LIMIT = 16 * 2**20  # The largest matched report holds about 202,000 latencies in about 2 MiB.
EXCERPT_LIMIT = 4096
INDEX = "progress.jsonl"


def is_text(value):
    # JSON can escape a lone surrogate, which no output encoding accepts.
    return type(value) is str and re.search("[\ud800-\udfff]", value) is None


def is_flag(value):
    return type(value) is bool


def is_count(value):
    return type(value) is int and 0 <= value < 2**64


def is_number(value):
    # Go writes a whole float without a fraction.
    return is_count(value) or type(value) is float and math.isfinite(value) and value >= 0


def is_affinity(value):
    return is_text(value) and re.fullmatch(r"(\d{1,4}(-\d{1,4})?(,\d{1,4}(-\d{1,4})?)*)?", value) is not None


def optional(valid):
    return lambda value: value is None or valid(value)


def items(valid):
    """Accept an array of valid values, or null: Go writes a nil slice as null."""
    return lambda value: value is None or (type(value) is list and all(map(valid, value)))


# The exact fields of the client's Go structs.
PROCESS = {"Ticks": is_count, "RSS": is_count, "PeakRSS": is_count, "Threads": is_count, "Affinity": is_affinity}
PHASE = {
    "Name": is_text, "Expected": is_count, "Success": is_count, "WallSeconds": is_number, "RPS": is_number,
    "P50NS": is_count, "P95NS": is_count, "P99NS": is_count,
    "LatencyNS": items(is_count), "Errors": items(is_text),
    "ServerBefore": PROCESS, "ServerAfter": PROCESS, "ClientBefore": PROCESS, "ClientAfter": PROCESS,
    "ServerCPUSeconds": is_number, "ClientCPUSeconds": is_number, "CPUStatus": is_text,
    "ServerCPUFraction": optional(is_number), "ClientCPUFraction": optional(is_number),
    "ClientNearBudget": optional(is_flag),
}
REPORT = {
    "Status": is_text, "Error": is_text, "Sessions": is_count, "ReadyServer": PROCESS, "ReadyClient": PROCESS,
    "Phases": items(lambda value: type(value) is dict), "OriginStatus": is_count, "MaximumEcho": is_flag,
    "OversizeCloseCode": is_count, "OversizeResult": is_text, "OverflowStatus": is_count,
    "ShutdownObserved": is_flag, "ShutdownGoingAway": is_count, "ShutdownAbrupt": is_count,
    "ShutdownInvalid": is_count, "ShutdownSeconds": is_number,
    "SlowReaderFrames": is_count, "SlowReaderOutcome": is_text, "SlowReaderHTTPNS": is_count,
}


def check_shape(value, shape, where):
    """Require exactly the fields of `shape`, each with a valid value."""
    if type(value) is not dict or value.keys() != shape.keys():
        raise ValueError(f"{where} does not have exactly the expected fields")
    for name, expected in shape.items():
        if isinstance(expected, dict):
            check_shape(value[name], expected, f"{where}.{name}")
        elif not expected(value[name]):
            raise ValueError(f"{where}.{name} has an invalid value")


def parse_report(raw, sessions):
    """Return the client's report, or raise ValueError unless it is complete and consistent."""
    if len(raw) > REPORT_LIMIT:
        raise ValueError(f"report exceeds {REPORT_LIMIT} bytes")
    try:
        report = json.loads(raw.decode())
    except RecursionError:
        raise ValueError("report is nested too deeply") from None
    check_shape(report, REPORT, "report")
    phases = report["Phases"] or []
    for position, phase in enumerate(phases):
        check_shape(phase, PHASE, f"report.Phases[{position}]")
        if phase["Success"] != len(phase["LatencyNS"] or []):
            raise ValueError(f"report.Phases[{position}] does not have one latency for each success")
    names = tuple(phase["Name"] for phase in phases)
    if names != PHASES[:len(names)]:
        raise ValueError("report has unexpected phases")
    if report["Sessions"] != sessions:
        raise ValueError("report has a different session count")
    ended = report["ShutdownGoingAway"] + report["ShutdownAbrupt"] + report["ShutdownInvalid"]
    if ended != (sessions if report["ShutdownObserved"] else 0):
        raise ValueError("report does not count each observed shutdown once")
    if report["Status"] == "passed":
        if report["Error"] or names != PHASES or not report["ShutdownObserved"] or report["ShutdownInvalid"]:
            raise ValueError("passed report is incomplete or has a failure")
    elif report["Status"] != "failed" or not report["Error"]:
        raise ValueError("report has no valid outcome")
    return report


def attach_report(row, path):
    """Read and parse the client's report once. Keep bounded evidence of an unusable one."""
    try:
        with path.open("rb") as source:
            raw = source.read(REPORT_LIMIT + 1)
    except OSError as error:
        row["ReportError"] = f"no client report: {error.strerror}"
        return
    try:
        row["Metrics"] = parse_report(raw, row["Sessions"])
    except ValueError as error:
        row["ReportError"] = f"malformed client report: {error}"
        row["RawReport"] = raw[:EXCERPT_LIMIT].decode(errors="backslashreplace")
        if len(raw) > REPORT_LIMIT:
            os.truncate(path, REPORT_LIMIT)


def affinity_failure(row):
    for process in ("Server", "Client"):
        observed = row["Metrics"]["Ready" + process]["Affinity"]
        if not observed or parse_affinity(observed) != set(row[f"Requested{process}CPUs"]):
            return f"{process.lower()} affinity changed"
    return None


def settle(row, runner_error):
    """Set the status, and for a failure its category and first known cause.

    The client's own reason explains its nonzero exit, so it comes before the runner's error."""
    metrics = row.get("Metrics")
    if metrics and metrics["Status"] == "failed":
        row["FailureCategory"] = "shutdown" if metrics["ShutdownInvalid"] else "client"
        row["Error"] = metrics["Error"][:EXCERPT_LIMIT]
        if runner_error:
            row["RunnerError"] = runner_error
        return
    if metrics and not runner_error:
        runner_error = affinity_failure(row)
    if runner_error:
        row["FailureCategory"], row["Error"] = "runner", runner_error
    elif not metrics:
        row["FailureCategory"], row["Error"] = "report", row["ReportError"]
    else:
        row["Status"] = "passed"


def wait_ready(process, stdout):
    end = time.monotonic() + SERVER_TIMEOUT
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f"server exited before ready: {process.returncode}")
        text = stdout.read_text()
        match = re.fullmatch(r"READY (\d+)\s*", text)
        if match and 1 <= int(match.group(1)) <= 65535:
            return int(match.group(1))
        time.sleep(0.02)
    raise RuntimeError("no valid server readiness line")


def affinity_string(cpus):
    return ",".join(str(cpu) for cpu in cpus)


def parse_affinity(raw):
    cpus = set()
    for part in raw.split(","):
        if "-" in part:
            first, last = map(int, part.split("-"))
            cpus.update(range(first, last + 1))
        else:
            cpus.add(int(part))
    return cpus


def placement(cpus):
    if len(cpus) != 4:
        raise RuntimeError("matched policy requires four runner CPUs")
    return {"shared": (cpus, cpus), "split_2_2": (cpus[:2], cpus[2:])}


def listener_backlog(port):
    command = ["ss", "-H", "-ltn", f"sport = :{port}"]
    text = subprocess.check_output(command, text=True, timeout=5).strip().splitlines()
    if len(text) != 1:
        raise RuntimeError("could not identify unique listening socket")
    fields = text[0].split()
    if len(fields) < 4 or fields[0] != "LISTEN":
        raise RuntimeError("unexpected listener observation")
    return int(fields[2])


def stop(process, name):
    if process.stdin and not process.stdin.closed:
        process.stdin.close()
    try:
        code = process.wait(timeout=SERVER_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise RuntimeError(f"{name} did not terminate")
    if code != 0:
        raise RuntimeError(f"{name} exited with {code}")


def sample(binary, client, output, framework, budget, repetition, clients, server_cpus, client_cpus, ticks, backlog):
    output.mkdir()
    ready = output / "shutdown.ready"
    report_file = output / "report.json"
    server_output = output / "server.stdout.log"
    env = {**os.environ, "GOMAXPROCS": str(len(server_cpus)), "TOKIO_WORKER_THREADS": str(len(server_cpus))}
    row = {
        "Framework": framework, "Budget": budget, "Repetition": repetition,
        "Sessions": clients, "RequestedServerCPUs": list(server_cpus),
        "RequestedClientCPUs": list(client_cpus), "Status": "failed",
    }
    server = None
    load = None
    runner_error = None
    try:
        with server_output.open("wb") as out, (output / "server.stderr.log").open("wb") as log:
            server = subprocess.Popen(["taskset", "-c", affinity_string(server_cpus), str(binary)],
                                      stdout=out, stderr=log, stdin=subprocess.PIPE, env=env)
        port = wait_ready(server, server_output)
        observed = listener_backlog(port)
        row["ListenerSendQ"] = observed
        if observed != backlog:
            raise RuntimeError(f"listener Send-Q {observed}, expected {backlog}")
        env["GOMAXPROCS"] = str(len(client_cpus))
        with (output / "client.stdout.log").open("wb") as out, (output / "client.stderr.log").open("wb") as log:
            load = subprocess.Popen(["taskset", "-c", affinity_string(client_cpus), str(client),
                                     "-port", str(port), "-pid", str(server.pid), "-clients", str(clients),
                                     "-ticks", str(ticks), "-server-cpus", str(len(server_cpus)),
                                     "-client-cpus", str(len(client_cpus)), "-output", str(report_file),
                                     "-ready", str(ready)], stdout=out, stderr=log, stdin=subprocess.PIPE, env=env)
        deadline = time.monotonic() + SAMPLE_TIMEOUT
        while not ready.exists() and load.poll() is None:
            if time.monotonic() >= deadline:
                raise RuntimeError("client did not reach shutdown checkpoint")
            if server.poll() is not None:
                raise RuntimeError("server exited before shutdown checkpoint")
            time.sleep(0.05)
        if not ready.exists():
            raise RuntimeError("client failed before shutdown checkpoint")
        # Initiate the server stop and allow the same client to observe every session.
        shutdown = time.monotonic()
        server.stdin.close()
        load.stdin.write(b"\n")
        load.stdin.flush()
        stop(load, "client")
        stop(server, "server")
        row["ShutdownWallSeconds"] = time.monotonic() - shutdown
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        runner_error = str(error)
    finally:
        if load is not None and load.poll() is None:
            load.kill()
            load.wait()
        if server is not None and server.poll() is None:
            try:
                stop(server, "server")
            except (OSError, RuntimeError, subprocess.SubprocessError):
                if server.poll() is None:
                    server.kill()
                    server.wait()
    if server is not None:
        row["ServerExitCode"] = server.returncode
    if load is not None:
        row["ClientExitCode"] = load.returncode
        attach_report(row, report_file)
    settle(row, runner_error)
    return row


def encode(value):
    return json.dumps(value, separators=(",", ":")).encode()


def replace_file(path, parts):
    """Write `parts` next to `path` and rename, so that `path` is never incomplete."""
    partial = path.with_name(path.name + ".partial")
    with partial.open("wb") as out:
        out.writelines(parts)
    partial.replace(path)


def commit_sample(directory, row):
    """Write a finished sample, the only file with its latencies, and return its index entry."""
    raw = encode(row)
    replace_file(directory / "sample.json", [raw])
    if "Metrics" in row:
        # sample.json now holds every value of the valid report.
        (directory / "report.json").unlink(missing_ok=True)
    return index_entry(directory.name, raw, row)


def index_entry(name, raw, row):
    """Identify the sample's file and repeat its row without the per-operation arrays."""
    if "Metrics" in row:
        phases = [{key: value for key, value in phase.items() if key not in ("LatencyNS", "Errors")}
                  for phase in row["Metrics"]["Phases"] or []]
        row = {**row, "Metrics": {**row["Metrics"], "Error": row["Metrics"]["Error"][:EXCERPT_LIMIT], "Phases": phases}}
    return {"Sample": name, "Bytes": len(raw), "SHA256": hashlib.sha256(raw).hexdigest(), "Row": row}


def read_sample(output, entry):
    raw = (output / entry["Sample"] / "sample.json").read_bytes()
    if len(raw) != entry["Bytes"] or hashlib.sha256(raw).hexdigest() != entry["SHA256"]:
        raise RuntimeError(f"{entry['Sample']}/sample.json differs from its index entry")
    return raw


def append_index(output, value):
    with (output / INDEX).open("ab") as index:
        index.write(encode(value) + b"\n")


def resume_index(output, metadata, names):
    """Return the entries of an interrupted series and clear its unfinished sample.

    The metadata, the order of the samples and the identity of every sample file must match."""
    path = output / INDEX
    raw = path.read_bytes()
    complete = raw[:raw.rfind(b"\n") + 1]
    if not complete:
        raise RuntimeError("the interrupted series has no complete index entry")
    header, *entries = map(json.loads, complete.splitlines())
    if header != json.loads(encode(metadata)):
        raise RuntimeError("the interrupted series has different metadata")
    if [entry["Sample"] for entry in entries] != names[:len(entries)]:
        raise RuntimeError("the interrupted series has a different sample order")
    for entry in entries:
        read_sample(output, entry)
    if len(complete) != len(raw):
        os.truncate(path, len(complete))
    if len(entries) < len(names):
        directory = output / names[len(entries)]
        committed = directory / "sample.json"
        if committed.exists():
            # The interruption came between the sample's file and its index entry.
            raw = committed.read_bytes()
            entry = index_entry(directory.name, raw, json.loads(raw))
            append_index(output, entry)
            entries.append(entry)
        elif directory.exists():
            shutil.rmtree(directory)
    return entries


def run_series(output, metadata, schedule, resume=False):
    """Run the samples that have no index entry yet. Return all entries and how many were replayed.

    `schedule` maps each sample name to a function that runs it in a given new directory."""
    names = list(schedule)
    if resume:
        entries = resume_index(output, metadata, names)
    else:
        output.mkdir()
        append_index(output, metadata)
        entries = []
    replayed = len(entries)
    for name in names[replayed:]:
        directory = output / name
        entry = commit_sample(directory, schedule[name](directory))
        append_index(output, entry)
        entries.append(entry)
        print({key: value for key, value in entry["Row"].items() if key != "Metrics"}, flush=True)
    return entries, replayed


def write_results(output, metadata, entries):
    """Join the verified sample files into results.json without decoding their arrays again."""
    def parts():
        yield b'{"metadata":' + encode(metadata) + b',"samples":['
        for position, entry in enumerate(entries):
            if position:
                yield b","
            yield read_sample(output, entry)
        yield b"]}\n"
    replace_file(output / "results.json", parts())


def median(values):
    return statistics.median(values)


def summarize(rows, metadata):
    lines = [
        "# Matched WebSocket diagnostics",
        "",
        f"Commit: {metadata['commit']}; CPU: {metadata['cpu_model']}.",
        "",
        "Median of three fresh process pairs. P99 is the median of per-sample nearest-rank P99 values.",
        "CPU percentages are utilization relative to each process's assigned logical CPUs, not total machine CPU.",
        "The one-second idle phase uses current process RSS; peak RSS includes all earlier phases.",
        "Client CPU near-budget is a diagnostic flag (>=90%), not proof of saturation. No throughput threshold.",
        "A failed sample has no phase values here. The rows follow the fixed matrix order and are not a ranking.",
        "",
        "| Budget | Sessions | Server | Phase | Valid samples | Median ops/s | P50 ms | P95 ms | P99 ms | Server CPU % | Client CPU % | Client near-budget/measured runs | Server RSS MiB | Server peak RSS MiB | Threads |",
        "| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for budget, clients, framework in itertools.product(metadata["placement"], CLIENTS, FRAMEWORKS):
        group = [r for r in rows if r["Budget"] == budget and r["Sessions"] == clients and r["Framework"] == framework and r["Status"] == "passed"]
        for name in PHASES:
            phases = [p for r in group for p in r["Metrics"]["Phases"] if p["Name"] == name]
            if not phases:
                lines.append(f"| {budget} | {clients} | {framework} | {name} | 0 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |")
                continue
            value = lambda key: median([p[key] for p in phases])
            def cpu_pct(key):
                values = [p[key] for p in phases if p[key] is not None]
                return f'{median(values)*100:.1f}' if values else 'n/a'
            rss = median([p["ServerAfter"]["RSS"] for p in phases]) / 2**20
            peak = median([p["ServerAfter"]["PeakRSS"] for p in phases]) / 2**20
            threads = median([p["ServerAfter"]["Threads"] for p in phases])
            timings = "n/a | n/a | n/a | n/a" if name == "idle" else f"{value('RPS'):.1f} | {value('P50NS')/1e6:.3f} | {value('P95NS')/1e6:.3f} | {value('P99NS')/1e6:.3f}"
            lines.append(f"| {budget} | {clients} | {framework} | {name} | {len(phases)} | {timings} | {cpu_pct('ServerCPUFraction')} | {cpu_pct('ClientCPUFraction')} | {sum(p['ClientNearBudget'] is True for p in phases)}/{sum(p['ClientNearBudget'] is not None for p in phases)} | {rss:.3f} | {peak:.3f} | {threads:g} |")
    lines += ["", "## Lifecycle", "",
              "Close counts cover every attempt that reached shutdown, also a failed one; n/a means that no attempt did.",
              "The stop time is the median of passed samples only.",
              "",
              "| Budget | Sessions | Server | Attempts | Shutdown observed | Going-away close frames | Abrupt closes | Invalid/timeout | Stop time samples | Median stop wall ms |",
              "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for budget, clients, framework in itertools.product(metadata["placement"], CLIENTS, FRAMEWORKS):
        attempts = [r for r in rows if r["Budget"] == budget and r["Sessions"] == clients and r["Framework"] == framework]
        observed = [r["Metrics"] for r in attempts if "Metrics" in r and r["Metrics"]["ShutdownObserved"]]
        stops = [r["ShutdownWallSeconds"] for r in attempts if r["Status"] == "passed"]
        counts = " | ".join(str(sum(m[key] for m in observed)) if observed else "n/a"
                            for key in ("ShutdownGoingAway", "ShutdownAbrupt", "ShutdownInvalid"))
        stop_ms = f"{median(stops)*1000:.2f}" if stops else "n/a"
        lines.append(f"| {budget} | {clients} | {framework} | {len(attempts)} | {len(observed)} | {counts} | {len(stops)} | {stop_ms} |")
    failures = [r for r in rows if r["Status"] != "passed"]
    lines += ["", f"Passed {len(rows)-len(failures)}/{len(rows)} samples.", ""]
    if metadata["replayed_samples"]:
        lines += [f"The series was interrupted and resumed. {metadata['replayed_samples']} samples come from before the last interruption.", ""]
    for row in failures:
        reason = " ".join(row["Error"].split())
        lines.append(f"- Failed ({row['FailureCategory']}) {row['Framework']} / {row['Budget']} / {row['Sessions']} / repetition {row['Repetition']}: {reason}")
    return "\n".join(lines)+"\n"


def plan(policy, binaries, ticks, backlog):
    """Map each sample name to the function that runs it, in measurement order."""
    schedule = {}
    for budget, (server, client) in policy.items():
        for clients in CLIENTS:
            for repetition in range(REPETITIONS):
                for name in FRAMEWORKS[repetition:] + FRAMEWORKS[:repetition]:
                    schedule[f"{budget}-{clients}-{repetition}-{name}"] = functools.partial(
                        sample, binaries[name], binaries["client"], framework=name, budget=budget, repetition=repetition,
                        clients=clients, server_cpus=server, client_cpus=client, ticks=ticks, backlog=backlog)
    return schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in FRAMEWORKS + ("client", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--resume", action="store_true",
                        help="continue an interrupted series in --output on the same host and binaries")
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    policy = placement(cpus)
    ticks = os.sysconf("SC_CLK_TCK")
    backlog = min(4096, int(Path("/proc/sys/net/core/somaxconn").read_text()))
    sources = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    model = next((line.split(":",1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")), "unknown")
    binaries = {name: getattr(args,name).resolve() for name in FRAMEWORKS+("client",)}
    metadata = {
        "commit": sources, "cpu_model": model, "placement": policy, "clock_ticks": ticks,
        "expected_listener_send_q": backlog, "kernel": os.uname().release, "runner_image": os.environ.get("ImageVersion"),
        "binaries_sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name,path in binaries.items()},
        "go_version": subprocess.check_output(["go","version"],text=True).strip(),
        "rust_version": subprocess.check_output(["rustc","+1.100.1","--version"],text=True).strip(),
        "rattle_commit": os.environ["RATTLE_COMMIT"],
        "toolchain_bazel": subprocess.check_output(["bazel","--version"],text=True).strip(),
        "go_checksums": (Path(__file__).parent/"gin"/"go.sum").read_text(),
        "cargo_lock_sha256": hashlib.sha256((Path(__file__).parent/"axum"/"Cargo.lock").read_bytes()).hexdigest(),
    }
    entries, replayed = run_series(args.output, metadata, plan(policy, binaries, ticks, backlog), args.resume)
    metadata["replayed_samples"] = replayed
    write_results(args.output, metadata, entries)
    rows = [entry["Row"] for entry in entries]
    summary = summarize(rows,metadata)
    (args.output/"comparison.md").write_text(summary)
    print(summary)
    return 0 if all(row["Status"]=="passed" for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
