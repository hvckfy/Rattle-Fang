#!/usr/bin/env python3
"""Compare matched WebSocket routes on the exact same hosted Linux runner."""
import argparse
import contextlib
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
MAX_READY_BYTES = 128
SAMPLE_TIMEOUT = 150
HTTP_PROBES = 4096
PHASE_MESSAGES = 65536
REPORT_LIMIT = 16 * 2**20  # The largest matched report holds about 202,000 latencies in about 2 MiB.
EXCERPT_LIMIT = 4096
INDEX = "progress.jsonl"


def phase_operations(sessions):
    """Return the operations that the client expects in each phase, in its phase order."""
    return {"upgrade": sessions, "idle": 0, "mixed_http": HTTP_PROBES,
            "text": PHASE_MESSAGES, "binary": PHASE_MESSAGES, "ping": PHASE_MESSAGES}


def is_text(value):
    # JSON can escape a lone surrogate, which no output encoding accepts.
    return type(value) is str and re.search("[\ud800-\udfff]", value) is None


def is_flag(value):
    return type(value) is bool


def is_count(value):
    return type(value) is int and 0 <= value < 2**64


def is_exit_code(value):
    return type(value) is int


def is_number(value):
    # Go writes a whole float without a fraction.
    return is_count(value) or type(value) is float and math.isfinite(value) and value >= 0


def is_affinity(value):
    return is_text(value) and re.fullmatch(r"(\d{1,4}(-\d{1,4})?(,\d{1,4}(-\d{1,4})?)*)?", value) is not None


def is_object(value):
    return type(value) is dict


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
    "Phases": items(is_object), "OriginStatus": is_count, "MaximumEcho": is_flag,
    "OversizeCloseCode": is_count, "OversizeResult": is_text, "OverflowStatus": is_count,
    "ShutdownObserved": is_flag, "ShutdownGoingAway": is_count, "ShutdownAbrupt": is_count,
    "ShutdownInvalid": is_count, "ShutdownSeconds": is_number,
    "SlowReaderFrames": is_count, "SlowReaderOutcome": is_text, "SlowReaderHTTPNS": is_count,
}
# What a sample records besides its scheduled identity. `conclude` derives the rest.
EVIDENCE = {
    "ListenerSendQ": is_count, "ServerExitCode": is_exit_code, "ClientExitCode": is_exit_code,
    "ShutdownWallSeconds": is_number, "RunnerError": is_text, "ReportError": is_text, "RawReport": is_text,
    "Metrics": is_object,
}
INDEX_ENTRY = {"Sample": is_text, "Bytes": is_count, "SHA256": is_text}


def check_shape(value, shape, where):
    """Require exactly the fields of `shape`, each with a valid value."""
    if type(value) is not dict or value.keys() != shape.keys():
        raise ValueError(f"{where} does not have exactly the expected fields")
    for name, expected in shape.items():
        if isinstance(expected, dict):
            check_shape(value[name], expected, f"{where}.{name}")
        elif not expected(value[name]):
            raise ValueError(f"{where}.{name} has an invalid value")


def decode(raw):
    try:
        return json.loads(raw.decode())
    except RecursionError:
        raise ValueError("JSON is nested too deeply") from None


def check_timing(phase, final_failure):
    """Match timed() in client/main.go, including a failed last process observation."""
    name = phase["Name"]
    latencies = sorted(phase["LatencyNS"] or [])
    wall = phase["WallSeconds"]
    # A failed observation can return before the client computes any aggregates.
    if not phase["CPUStatus"]:
        if not final_failure or any(phase[key] for key in ("RPS", "P50NS", "P95NS", "P99NS")):
            raise ValueError(f"report phase {name} has incomplete timing")
        return
    if phase["CPUStatus"] not in ("measured", "insufficient_window", "implausible_tick_window"):
        raise ValueError(f"report phase {name} has invalid CPU status")
    if wall <= 0 or phase["RPS"] != len(latencies) / wall:
        raise ValueError(f"report phase {name} has inconsistent rate")
    for percentile in (50, 95, 99):
        rank = (len(latencies) * percentile + 99) // 100
        expected = latencies[rank - 1] if rank else 0
        if phase[f"P{percentile}NS"] != expected:
            raise ValueError(f"report phase {name} has inconsistent P{percentile}")


def check_probes(report, sessions):
    """Require the probes that precede each reached measurement checkpoint."""
    phases = report["Phases"] or []
    if phases:
        oversized = report["OversizeResult"], report["OversizeCloseCode"]
        if (report["OriginStatus"] != 403 or not report["MaximumEcho"] or
                oversized not in (("1009", 1009), ("abrupt", 0))):
            raise ValueError("report did not pass the opening probes")
    if sessions == 1024:
        if len(phases) > 1 and report["OverflowStatus"] != 503:
            raise ValueError("report did not reject the extra session")
    elif report["OverflowStatus"]:
        raise ValueError("unexpected overflow probe")
    frames, outcome = report["SlowReaderFrames"], report["SlowReaderOutcome"]
    if sessions != 64:
        if frames or outcome or report["SlowReaderHTTPNS"]:
            raise ValueError("unexpected slow reader probe")
    elif report["ShutdownObserved"]:
        sent_all = outcome == "all_frames_sent" and frames == 64
        stopped = outcome in ("client_write_timeout", "transport_closed_or_error") and frames < 64
        if not (sent_all or stopped) or not report["SlowReaderHTTPNS"]:
            raise ValueError("inconsistent slow reader probe")


def check_phases(phases, sessions, observed):
    """Check the operation counts, and return whether the client completed all phases.

    The client stops at its first incomplete phase, so only the last one can be incomplete. Each error costs at least
    one expected operation. A failed process observation can leave a phase without either."""
    operations = list(phase_operations(sessions).items())
    if len(phases) > len(operations):
        raise ValueError("report has too many phases")
    complete = True
    for phase, (name, expected) in zip(phases, operations):
        check_shape(phase, PHASE, f"report phase {name}")
        if not complete:
            raise ValueError(f"report continues with {name} after an incomplete phase")
        if (phase["Name"], phase["Expected"]) != (name, expected):
            raise ValueError(f"report does not have the expected {name} phase")
        errors = len(phase["Errors"] or [])
        if phase["Success"] != len(phase["LatencyNS"] or []) or phase["Success"] + errors > expected:
            raise ValueError(f"report phase {name} has inconsistent operation counts")
        check_timing(phase, not observed and phase is phases[-1])
        complete = phase["Success"] == expected
    return complete and len(phases) == len(operations)


def check_report(report, sessions):
    """Check the structure, checkpoints and retained measurements for this session count."""
    check_shape(report, REPORT, "report")
    if report["Sessions"] != sessions:
        raise ValueError("report has a different session count")
    observed = report["ShutdownObserved"]
    completed = check_phases(report["Phases"] or [], sessions, observed)
    check_probes(report, sessions)
    if observed and not completed:
        raise ValueError("report observed shutdown before all phases were complete")
    ended = report["ShutdownGoingAway"] + report["ShutdownAbrupt"] + report["ShutdownInvalid"]
    if ended != (sessions if observed else 0):
        raise ValueError("report does not count each observed shutdown once")
    passed = observed and report["ShutdownInvalid"] == 0
    if report["Status"] != ("passed" if passed else "failed") or passed == bool(report["Error"]):
        raise ValueError("report status does not match its outcome")


def parse_report(raw, sessions):
    """Return the client's report, or raise ValueError unless it is complete and consistent."""
    if len(raw) > REPORT_LIMIT:
        raise ValueError(f"report exceeds {REPORT_LIMIT} bytes")
    report = decode(raw)
    check_report(report, sessions)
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


def conclude(row):
    """Return the sample with the outcome that follows from its evidence.

    A failure has a category and its first known cause. The client's own reason explains its nonzero exit, so it comes
    before the runner's error."""
    metrics = row.get("Metrics")
    if metrics and metrics["Status"] == "failed":
        category = "shutdown" if metrics["ShutdownInvalid"] else "client"
        error = metrics["Error"][:EXCERPT_LIMIT]
    elif "RunnerError" in row:
        category, error = "runner", row["RunnerError"]
    elif not metrics:
        category, error = "report", row["ReportError"]
    else:
        category, error = "runner", affinity_failure(row)
        if error is None:
            return {**row, "Status": "passed"}
    return {**row, "Status": "failed", "FailureCategory": category, "Error": error}


def parse_sample(raw, identity):
    """Return a saved sample, or raise ValueError unless it is the scheduled one and its outcome follows from its evidence."""
    row = decode(raw)
    if type(row) is not dict or {key: row.get(key) for key in identity} != identity:
        raise ValueError("not the scheduled sample")
    evidence = {key: row[key] for key in EVIDENCE if key in row}
    check_shape(evidence, {key: EVIDENCE[key] for key in evidence}, "sample")
    if "Metrics" in evidence:
        check_report(evidence["Metrics"], identity["Sessions"])
    if "RunnerError" not in evidence:
        # Without a runner error, both processes ended normally and the client's report was read.
        finished = {"ListenerSendQ", "ShutdownWallSeconds", "ServerExitCode", "ClientExitCode"} <= evidence.keys()
        if not finished or evidence["ServerExitCode"] or evidence["ClientExitCode"] or not {"Metrics", "ReportError"} & evidence.keys():
            raise ValueError("sample has incomplete evidence")
    if row != conclude({**identity, **evidence}):
        raise ValueError("sample outcome does not follow from its evidence")
    return row


def wait_ready(process, stdout):
    end = time.monotonic() + SERVER_TIMEOUT
    record = b""
    with stdout.open("rb") as stream:
        while time.monotonic() < end:
            if process.poll() is not None:
                raise RuntimeError(f"server exited before ready: {process.returncode}")
            record += stream.read(MAX_READY_BYTES + 1 - len(record))
            if len(record) > MAX_READY_BYTES or (len(record) == MAX_READY_BYTES and b"\n" not in record):
                raise RuntimeError("server readiness record exceeds byte limit")
            if b"\n" not in record:
                time.sleep(max(0, min(0.02, end - time.monotonic())))
                continue
            match = re.fullmatch(rb"READY ([0-9]+)[ \t]*\r?\n[ \t\r\n]*", record)
            port = int(match[1]) if match else 0
            if not 1 <= port <= 65535:
                raise RuntimeError("invalid server readiness record")
            if process.poll() is not None:
                raise RuntimeError(f"server exited before ready: {process.returncode}")
            if time.monotonic() < end:
                return port
            break
    raise RuntimeError("server readiness timed out")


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


def sample(identity, output, binaries, ticks, backlog):
    """Run one fresh process pair in the new directory `output` and return its row."""
    output.mkdir()
    clients = identity["Sessions"]
    server_cpus = identity["RequestedServerCPUs"]
    client_cpus = identity["RequestedClientCPUs"]
    ready = output / "shutdown.ready"
    report_file = output / "report.json"
    server_output = output / "server.stdout.log"
    env = {**os.environ, "GOMAXPROCS": str(len(server_cpus)), "TOKIO_WORKER_THREADS": str(len(server_cpus))}
    row = dict(identity)
    server = None
    load = None
    try:
        with server_output.open("wb") as out, (output / "server.stderr.log").open("wb") as log:
            server = subprocess.Popen(["taskset", "-c", affinity_string(server_cpus), str(binaries[identity["Framework"]])],
                                      stdout=out, stderr=log, stdin=subprocess.PIPE, env=env)
        port = wait_ready(server, server_output)
        observed = listener_backlog(port)
        row["ListenerSendQ"] = observed
        if observed != backlog:
            raise RuntimeError(f"listener Send-Q {observed}, expected {backlog}")
        env["GOMAXPROCS"] = str(len(client_cpus))
        with (output / "client.stdout.log").open("wb") as out, (output / "client.stderr.log").open("wb") as log:
            load = subprocess.Popen(["taskset", "-c", affinity_string(client_cpus), str(binaries["client"]),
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
        row["RunnerError"] = str(error)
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
        # A child can exit before the shutdown handshake closes its pipe.
        for child in (load, server):
            if child is not None and child.stdin is not None and not child.stdin.closed:
                with contextlib.suppress(BrokenPipeError):
                    child.stdin.close()
    if server is not None:
        row["ServerExitCode"] = server.returncode
    if load is not None:
        row["ClientExitCode"] = load.returncode
        attach_report(row, report_file)
    return conclude(row)


def encode(value):
    return json.dumps(value, separators=(",", ":")).encode()


def replace_file(path, parts):
    """Write `parts` next to `path` and rename, so that `path` is never incomplete."""
    partial = path.with_name(path.name + ".partial")
    with partial.open("wb") as out:
        out.writelines(parts)
    partial.replace(path)


def index_entry(name, raw):
    return {"Sample": name, "Bytes": len(raw), "SHA256": hashlib.sha256(raw).hexdigest()}


def append_index(output, value):
    with (output / INDEX).open("ab") as index:
        index.write(encode(value) + b"\n")


def commit_sample(output, name, row):
    """Save a finished sample, drop the report that it now contains, and index it. Return its index entry."""
    raw = encode(row)
    replace_file(output / name / "sample.json", [raw])
    if "Metrics" in row:
        (output / name / "report.json").unlink()
    entry = index_entry(name, raw)
    append_index(output, entry)
    return entry


def read_sample(output, entry):
    raw = (output / entry["Sample"] / "sample.json").read_bytes()
    if index_entry(entry["Sample"], raw) != entry:
        raise ValueError(f"{entry['Sample']}/sample.json differs from its index entry")
    return raw


def replay_sample(name, raw, identity, directory, duplicates):
    """Return the row of a saved sample. Defer cleanup until every sample has passed validation."""
    try:
        row = parse_sample(raw, identity)
        report = directory / "report.json"
        if "Metrics" in row and report.exists():
            if parse_report(report.read_bytes(), identity["Sessions"]) != row["Metrics"]:
                raise ValueError("report.json differs from the saved report")
            duplicates.append(report)
    except ValueError as error:
        raise ValueError(f"{name}: {error}") from error
    return row


def summary_row(row):
    """Return the row without its per-operation arrays, which the summary does not need."""
    if "Metrics" not in row:
        return row
    phases = [{key: value for key, value in phase.items() if key not in ("LatencyNS", "Errors")}
              for phase in row["Metrics"]["Phases"] or []]
    return {**row, "Metrics": {**row["Metrics"], "Phases": phases}}


def resume_series(output, metadata, schedule):
    """Return the index entries and summary rows of an interrupted series, and clear its unfinished sample.

    The index only names and identifies the saved samples. Every row comes from its verified file."""
    path = output / INDEX
    raw = path.read_bytes()
    complete = raw[:raw.rfind(b"\n") + 1]
    if not complete:
        raise ValueError("the interrupted series has no complete index entry")
    header, *entries = map(decode, complete.splitlines())
    if header != decode(encode(metadata)):
        raise ValueError("the interrupted series has different metadata")
    for entry in entries:
        check_shape(entry, INDEX_ENTRY, "index entry")
    names = list(schedule)
    if [entry["Sample"] for entry in entries] != names[:len(entries)]:
        raise ValueError("the interrupted series has a different sample order")
    # Validate the entire saved prefix before editing any file. Keep only the
    # compact rows and the paths of verified duplicate reports.
    rows, duplicates = [], []

    def recover(name, data):
        directory = output / name
        row = replay_sample(name, data, schedule[name], directory, duplicates)
        rows.append(summary_row(row))

    for entry in entries:
        recover(entry["Sample"], read_sample(output, entry))
    unfinished = None
    indexed = len(entries)
    remainder = names[indexed:]
    if any((output / name).exists() for name in remainder[1:]):
        raise ValueError("unexpected sample after the interrupted sample")
    if remainder:
        name = remainder[0]
        directory = output / name
        if (directory / "sample.json").exists():
            # The interruption came between the saved sample and its index entry.
            data = (directory / "sample.json").read_bytes()
            recover(name, data)
            entries.append(index_entry(name, data))
        elif directory.exists():
            unfinished = directory

    if len(complete) != len(raw) or len(entries) != indexed:
        replace_file(path, (encode(item) + b"\n" for item in [header, *entries]))
    for report in duplicates:
        report.unlink()
    if unfinished is not None:
        shutil.rmtree(unfinished)
    return entries, rows


def run_series(output, metadata, schedule, execute, resume=False):
    """Run the scheduled samples that are not saved yet. Return all index entries and rows, and how many were replayed.

    `schedule` maps each sample name to its identity. `execute` runs an identity in a given new directory."""
    if resume:
        entries, rows = resume_series(output, metadata, schedule)
    else:
        output.mkdir()
        append_index(output, metadata)
        entries, rows = [], []
    replayed = len(entries)
    for name, identity in list(schedule.items())[replayed:]:
        row = execute(identity, output / name)
        entries.append(commit_sample(output, name, row))
        rows.append(summary_row(row))
        print({key: value for key, value in row.items() if key != "Metrics"}, flush=True)
    return entries, rows, replayed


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
        for name in phase_operations(clients):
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
              "Close counts cover every attempt whose usable report observed the shutdown, also a failed one; n/a means that no report did.",
              "An attempt without a usable report can have reached shutdown. Its close outcomes are unknown and not counted.",
              "The stop time is the median of passed samples only.",
              "",
              "| Budget | Sessions | Server | Attempts | No usable report | Shutdown observed | Going-away close frames | Abrupt closes | Invalid/timeout | Stop time samples | Median stop wall ms |",
              "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for budget, clients, framework in itertools.product(metadata["placement"], CLIENTS, FRAMEWORKS):
        attempts = [r for r in rows if r["Budget"] == budget and r["Sessions"] == clients and r["Framework"] == framework]
        reports = [r["Metrics"] for r in attempts if "Metrics" in r]
        observed = [m for m in reports if m["ShutdownObserved"]]
        stops = [r["ShutdownWallSeconds"] for r in attempts if r["Status"] == "passed"]
        counts = " | ".join(str(sum(m[key] for m in observed)) if observed else "n/a"
                            for key in ("ShutdownGoingAway", "ShutdownAbrupt", "ShutdownInvalid"))
        stop_ms = f"{median(stops)*1000:.2f}" if stops else "n/a"
        lines.append(f"| {budget} | {clients} | {framework} | {len(attempts)} | {len(attempts)-len(reports)} | {len(observed)} | {counts} | {len(stops)} | {stop_ms} |")
    failures = [r for r in rows if r["Status"] != "passed"]
    lines += ["", f"Passed {len(rows)-len(failures)}/{len(rows)} samples.", ""]
    if metadata["replayed_samples"]:
        lines += [f"The series was resumed. The last command did not run {metadata['replayed_samples']} of the samples.", ""]
    for row in failures:
        reason = " ".join(row["Error"].split())
        lines.append(f"- Failed ({row['FailureCategory']}) {row['Framework']} / {row['Budget']} / {row['Sessions']} / repetition {row['Repetition']}: {reason}")
    return "\n".join(lines)+"\n"


def write_outputs(output, metadata, entries, rows):
    """Write results.json and comparison.md, and return the comparison.

    The verified sample files are joined as they are, without decoding their arrays again."""
    def results():
        yield b'{"metadata":' + encode(metadata) + b',"samples":['
        for position, entry in enumerate(entries):
            if position:
                yield b","
            yield read_sample(output, entry)
        yield b"]}\n"
    replace_file(output / "results.json", results())
    summary = summarize(rows, metadata)
    replace_file(output / "comparison.md", [summary.encode()])
    return summary


def plan(policy):
    """Map each sample name to its identity, in measurement order."""
    schedule = {}
    for budget, (server, client) in policy.items():
        for clients in CLIENTS:
            for repetition in range(REPETITIONS):
                for name in FRAMEWORKS[repetition:] + FRAMEWORKS[:repetition]:
                    schedule[f"{budget}-{clients}-{repetition}-{name}"] = {
                        "Framework": name, "Budget": budget, "Repetition": repetition, "Sessions": clients,
                        "RequestedServerCPUs": server, "RequestedClientCPUs": client,
                    }
    return schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in FRAMEWORKS + ("client", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--resume", action="store_true",
                        help="continue an interrupted series in --output with matching metadata")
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
    execute = functools.partial(sample, binaries=binaries, ticks=ticks, backlog=backlog)
    entries, rows, replayed = run_series(args.output, metadata, plan(policy), execute, args.resume)
    metadata["replayed_samples"] = replayed
    summary = write_outputs(args.output, metadata, entries, rows)
    print(summary)
    return 0 if all(row["Status"]=="passed" for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
