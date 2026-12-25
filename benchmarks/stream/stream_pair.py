#!/usr/bin/env python3
"""Compare the chunked responses and event streams of two Fang builds with balanced A/A and A/B samples on one runner."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import secrets
import select
import shutil
import statistics
import subprocess
import sys
import time

# The hosted interpreter uses -I. Import only the harnesses next to this one.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import controlled
import h2_pair
from controlled import ARMS, CONTRASTS, SQUARE, agrees, build_of, estimate, percent, revision
from h2_pair import Failure


SCHEMA = 1
UNITS = 512
CLIENTS = 16
REPETITIONS = (8, 16)
# Requests of the warm-up and of the measurement, on how many connections in a row, and the bytes of one unit on the wire
# and of the last response of a connection. The client and the server each have their own definition of them.
WORKLOADS = {
    "raw": dict(warm_up=64, requests=1024, batch=1, units=UNITS, unit_bytes=70, response_bytes=66 + 512 * 70 + 5),
    "lines": dict(warm_up=64, requests=1024, batch=1, units=UNITS, unit_bytes=59, response_bytes=99 + 512 * 59 + 5),
    "long": dict(warm_up=64, requests=1024, batch=1, units=UNITS, unit_bytes=1039, response_bytes=99 + 512 * 1039 + 5),
    "plaintext": dict(warm_up=1024, requests=65536, batch=16, units=0, unit_bytes=0, response_bytes=0),
}
TITLES = {"raw": "raw 64-byte chunks", "lines": "events of three short lines", "long": "events of one 1,024-byte line",
          "plaintext": "plain keep-alive (control)"}
SERVER = dict(workers=64, queue=1024, requests_per_connection=100, configuration="default")
PERCENTILES = {"p50_ms": 0.5, "p95_ms": 0.95, "p99_ms": 0.99, "p999_ms": 0.999}
BEYOND = 10  # So many observations must lie beyond a percentile.
METRICS = {"requests_per_second": "Requests/s", "server_cpu_us_per_request": "Server CPU/request", "p50_ms": "P50", "p95_ms": "P95",
           "p99_ms": "P99", "p999_ms": "P99.9", "peak_rss_mib": "Peak memory"}
# What the pace of the load decides. Every client waits for its answer, so a latency is a rate seen from the other side.
PACED = ("requests_per_second", *PERCENTILES)
BUSY = 0.85  # Below this share of all CPUs, something other than the server's cost set the rate.
PHASE_SECONDS = 120
TRACE = dict(clients=4, requests={"raw": 64, "lines": 64, "long": 64, "plaintext": 1024})
VERDICT = ("//stream:stream_server", "RattleVerdict")
HERE = Path(__file__).resolve().parent
HARNESS = ("stream/stream_pair.py", "controlled.py", "h2_pair.py", "run.py")
FIXTURE = ("stream/stream_server.rt", "stream/BUILD.bazel", "stream/client/main.go")


def settings(repetitions, seed):
    """The design, as every report states it."""
    return dict(arms=list(ARMS), square=[list(row) for row in SQUARE], workloads=WORKLOADS, clients=CLIENTS, server=SERVER,
                repetitions=repetitions, seed=seed, percentiles=PERCENTILES, observations_beyond_a_percentile=BEYOND, busy=BUSY)


def shuffled(seed, label, items):
    """An order that depends on the seed and the label only, on every version of Python."""
    return sorted(items, key=lambda item: hashlib.sha256(f"{seed}/{label}/{item!r}".encode()).digest())


def schedule(repetitions, seed):
    """Yield every sample in run order.

    Every row of the square is one build, the other twice, and the first again, so that a steady drift cancels. For each
    block of four repetitions the seed decides which build takes which two letters, which copy takes which of them, and
    the order of the rows. Within a workload and block every arm then takes each position once and directly follows each
    other arm once. The order of the workloads is random and not balanced."""
    for block in range(repetitions // len(SQUARE)):
        letters = {}
        for pair, build in zip(((0, 2), (1, 3)), shuffled(seed, f"{block}/builds", ("base", "head"))):
            letters.update(zip(pair, shuffled(seed, f"{block}/copies", (f"{build}-1", f"{build}-2"))))
        for index, row in enumerate(shuffled(seed, f"{block}/rows", SQUARE), 1):
            repetition = block * len(SQUARE) + index
            for workload in shuffled(seed, f"{repetition}/workloads", WORKLOADS):
                for letter in row:
                    yield repetition, workload, letters[letter]


# One sample.

def line_of(process, wanted, seconds):
    """The rest of the next line of a process, which must begin with the wanted word."""
    if not select.select([process.stdout], [], [], seconds)[0]:
        raise Failure(f"no {wanted} within {seconds} seconds")
    line = process.stdout.readline().decode(errors="replace").rstrip("\n")
    word, _, rest = line.partition(" ")
    if word != wanted:
        raise Failure(f"{line!r} instead of {wanted}")
    return rest


def run_client(binary, port, workload, clients, requests, errors, before=lambda: None, after=lambda: None):
    """Let the client send its requests. `before` runs right before its first one, and `after` right after its last."""
    batch = WORKLOADS[workload]["batch"]
    command = [str(binary), f"-port={port}", f"-workload={workload}", f"-clients={clients}", f"-requests={requests // clients}", f"-batch={batch}"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, bufsize=0) as client:
        try:
            line_of(client, "READY", 10)
            before()
            client.stdin.write(b"\n")
            line_of(client, "DONE", PHASE_SECONDS)
            after()
            text, _ = client.communicate(timeout=30)
        finally:
            client.kill()
    return json.loads(text)


def server_state(pid):
    return dict(ticks=h2_pair.cpu_ticks(Path(f"/proc/{pid}/stat").read_text()), seconds=time.monotonic())


def sample(binaries, arm, workload, log, plan=None, clients=CLIENTS, tracer=()):
    """Run one workload against a fresh server. `log` receives the standard error of the server and of the client."""
    plan = plan or dict(warm_up=WORKLOADS[workload]["warm_up"], measurement=WORKLOADS[workload]["requests"])
    row = dict(server={}, error=None, **dict.fromkeys(plan))
    kernel = h2_pair.kernel_counters()
    with log.open("wb") as errors, subprocess.Popen(
            [*tracer, str(binaries[arm])], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, bufsize=0) as server:
        state = row["server"]
        try:
            port = int(line_of(server, "READY", 30))
            state["listen_queue"] = h2_pair.observed_queue(port)
            for phase, requests in plan.items():
                row[phase] = run_client(
                    binaries["client"], port, workload, clients, requests, errors,
                    lambda: state.update(before=server_state(server.pid)), lambda: state.update(after=server_state(server.pid)))
            state.update(h2_pair.memory_kib(Path(f"/proc/{server.pid}/status").read_text()))
            server.stdin.write(b"\n")
            state["submitted_units"] = int(line_of(server, "SUBMITTED", 30))
            state["exit_code"] = server.wait(timeout=30)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError, Failure) as error:
            row["error"] = f"{type(error).__name__}: {error}"
        finally:
            server.kill()
    row["kernel"] = h2_pair.kernel_change(kernel, h2_pair.kernel_counters())
    return row


# What a sample says.

def whole(value, least=0):
    return type(value) is int and value >= least


def check_client(record, workload, requests, clients=CLIENTS):
    """Require an exact and complete record of one phase."""
    design = WORKLOADS[workload]
    if not isinstance(record, dict):
        raise ValueError("the client left no record")
    if record.get("errors") != {}:
        raise ValueError(f"client errors {record.get('errors')}: {(record.get('details') or ['no details'])[0]}")
    expected = dict(
        workload=workload, clients=clients, requests_per_connection=design["batch"], units_per_request=design["units"],
        wire_bytes_per_unit=design["unit_bytes"], offered_requests=requests, offered_units=requests * design["units"],
        completed_requests=requests, received_units=requests * design["units"], unattempted_requests=0,
        connections=requests // design["batch"], details=[])
    if design["units"]:
        expected["wire_bytes_per_response"] = design["response_bytes"]
    for name, value in expected.items():
        if type(record.get(name)) is not type(value) or record[name] != value:
            raise ValueError(f"{name} is {record.get(name)!r} and not {value!r}")
    latency = record.get("latency_ns")
    if not isinstance(latency, list) or len(latency) != requests or not all(whole(value, 1) for value in latency):
        raise ValueError("the latencies are not one positive number for each request")
    if not whole(record.get("elapsed_ns"), max(latency)) or not whole(record.get("client_cpu_ns"), 1):
        raise ValueError("the client's elapsed time or processor time is impossible")
    # Each client sends one request at a time, so its latencies fit into the elapsed time.
    if sum(latency) > clients * record["elapsed_ns"]:
        raise ValueError("the latencies do not fit into the elapsed time")


def check_sample(row):
    """Require everything that a valid primary sample records. The message is the reason of an invalid one."""
    if row["error"]:
        raise ValueError(row["error"])
    design, server = WORKLOADS[row["workload"]], row["server"]
    check_client(row["warm_up"], row["workload"], design["warm_up"])
    check_client(row["measurement"], row["workload"], design["requests"])
    if server.get("exit_code") != 0 or type(server["exit_code"]) is not int:
        raise ValueError(f"the server ended with {server.get('exit_code')!r}")
    offered = (design["warm_up"] + design["requests"]) * design["units"]
    if not whole(server.get("submitted_units")) or server["submitted_units"] != offered:
        raise ValueError(f"the server submitted {server.get('submitted_units')!r} units of {offered}")
    if not whole(server["after"]["ticks"] - server["before"]["ticks"], 1):
        raise ValueError("the server used no measurable processor time")
    if not whole(server.get("peak_rss_kib"), 1):
        raise ValueError("the server's peak memory is unknown")
    window = server["after"]["seconds"] - server["before"]["seconds"]
    if not row["measurement"]["elapsed_ns"] / 1e9 <= window <= row["finished_seconds"] - row["started_seconds"]:
        raise ValueError("the processor time window does not hold the requests")


def rank(values, share):
    """The nearest-rank percentile of sorted values, or None with too few observations beyond it."""
    index = math.ceil(len(values) * share)
    return None if len(values) - index < BEYOND else values[index - 1] / 1e6


def metrics(row, cpus, ticks_per_second):
    """The metrics of a valid sample. One that its data does not support is None and never zero."""
    record, server, units = row["measurement"], row["server"], WORKLOADS[row["workload"]]["units"]
    seconds, requests, latency = record["elapsed_ns"] / 1e9, record["completed_requests"], sorted(record["latency_ns"])
    server_cpu = (server["after"]["ticks"] - server["before"]["ticks"]) / ticks_per_second
    client_cpu = record["client_cpu_ns"] / 1e9
    return dict(
        requests_per_second=requests / seconds, units_per_second=requests * units / seconds if units else None,
        **{name: rank(latency, share) for name, share in PERCENTILES.items()},
        server_cpu_us_per_request=1e6 * server_cpu / requests, server_cpu_us_per_unit=1e6 * server_cpu / requests / units if units else None,
        client_cpu_us_per_request=1e6 * client_cpu / requests, peak_rss_mib=server["peak_rss_kib"] / 1024,
        server_cpu_share=server_cpu / seconds / cpus, client_cpu_share=client_cpu / seconds / cpus,
        client_limited=client_cpu > server_cpu or (client_cpu + server_cpu) / seconds / cpus < BUSY)


def contrast(block, metric):
    """The log ratios of one workload and repetition: head against base, and each build against its own copy."""
    logs = {arm: math.log(block[arm][metric]) for arm in ARMS}
    return dict(head_base=(logs["head-1"] + logs["head-2"] - logs["base-1"] - logs["base-2"]) / 2,
                base_copies=logs["base-2"] - logs["base-1"], head_copies=logs["head-2"] - logs["head-1"])


def compare(rows, repetitions):
    """Compare only within one workload and repetition. Every value follows from the raw samples."""
    result = {}
    for workload in WORKLOADS:
        chosen = [row for row in rows if row["workload"] == workload]
        blocks = {}
        for row in chosen:
            blocks.setdefault(row["repetition"], {})[row["arm"]] = row["metrics"]
        if sorted(blocks) != list(range(1, repetitions + 1)) or any(set(block) != set(ARMS) for block in blocks.values()):
            raise ValueError(f"{workload}: samples are missing")
        values = {}
        for build in ("base", "head"):
            own = [row for row in chosen if build_of(row["arm"]) == build]
            names = own[0]["metrics"].keys() - {"client_limited"}
            values[build] = {name: None if None in (found := [row["metrics"][name] for row in own]) else dict(
                median=statistics.median(found), minimum=min(found), maximum=max(found)) for name in sorted(names)}
            pooled = sorted(value for row in own for value in row["measurement"]["latency_ns"])
            values[build]["pooled_p999_ms"] = rank(pooled, PERCENTILES["p999_ms"])
        changes = {}
        for metric in METRICS:
            if any(row["metrics"][metric] is None for row in chosen):
                continue
            ratios = [contrast(blocks[repetition], metric) for repetition in sorted(blocks)]
            changes[metric] = {name: estimate([ratio[name] for ratio in ratios]) for name in CONTRASTS}
            change = changes[metric]["head_base"]
            # The half-width, as a change in percent. A smaller change than this one would likely not be noticed.
            changes[metric]["resolution_percent"] = percent((math.log1p(change["high"] / 100) - math.log1p(change["low"] / 100)) / 2)
        result[workload] = dict(values=values, changes=changes, client_limited_samples=sum(row["metrics"]["client_limited"] for row in chosen))
    return result


# System calls, in a separate run after the primary samples.

def traced_result(workload, build, requests, once, twice, traced_ns, untraced_ns):
    """What follows from two traced runs, of which the second has twice as many requests, and an untraced one of its size."""
    return dict(workload=workload, build=build, requests=requests, once=once, twice=twice, traced_ns=traced_ns, untraced_ns=untraced_ns,
                calls_per_request={name: (twice.get(name, 0) - once.get(name, 0)) / requests for name in sorted(once.keys() | twice.keys())},
                elapsed_factor=traced_ns / untraced_ns)


def strace_calls(text):
    """The number of calls of each system call in the table of `strace -c`."""
    found = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) in (5, 6) and re.fullmatch(r"[\d.]+", fields[0]) and fields[-1] != "total":
            if fields[-1] in found:
                raise ValueError(f"{fields[-1]} is listed twice")
            found[fields[-1]] = int(fields[3])
    if not found:
        raise ValueError("no table of system calls")
    return found


def trace(binaries, output, sampler=sample, tool=None):
    """Count system calls for each build and workload, or say why that is not possible. The table holds a whole server
    process, so the cost of a request is the difference of two runs, of which one has twice as many requests."""
    tool = tool or shutil.which("strace")
    if not tool:
        return dict(available=False, reason="strace is not installed")
    try:
        version = subprocess.run([tool, "--version"], capture_output=True, text=True, timeout=10, check=True).stdout.splitlines()[0]
        results = []
        for workload, requests in TRACE["requests"].items():
            for arm in ("base-1", "head-1"):
                runs, table = [], output / f"trace-{workload}-{arm}.txt"
                for count, tracer in ((requests, True), (2 * requests, True), (2 * requests, False)):
                    row = sampler(binaries, arm, workload, output / f"trace-{workload}-{arm}.stderr.log", dict(measurement=count), TRACE["clients"],
                                  (tool, "-f", "-c", "-o", str(table)) if tracer else ())
                    if row["error"]:
                        raise ValueError(row["error"])
                    check_client(row["measurement"], workload, count, TRACE["clients"])
                    ended = [row["server"].get(name) for name in ("exit_code", "submitted_units")]
                    if ended != [0, count * WORKLOADS[workload]["units"]]:
                        raise ValueError(f"the server ended with exit code and submitted units {ended}")
                    runs.append((strace_calls(table.read_text()) if tracer else None, row["measurement"]["elapsed_ns"]))
                (once, _), (twice, traced), (_, untraced) = runs
                results.append(traced_result(workload, build_of(arm), requests, once, twice, traced, untraced))
        return dict(available=True, tool=version, clients=TRACE["clients"], results=results)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as error:
        return dict(available=False, reason=f"{type(error).__name__}: {error}")


# The report.

def show(value, digits=3):
    return "n/a" if value is None else f"{value:,.0f}" if value >= 1000 else f"{value:.1f}" if value >= 100 else f"{value:.{digits}f}"


def missed(change):
    return change["low"] > 0 or change["high"] < 0


def summary(report):
    metadata, design = report["metadata"], report["settings"]
    lines = ["## Chunked responses and event streams", "",
             f"Base `{metadata['revisions']['base']}`, head `{metadata['revisions']['head']}`. Status: **{report['status']}**.", ""]
    if report["reason"]:
        lines += [f"Reason: {report['reason']}", ""]
    if metadata["identical_builds"]:
        lines += ["**Base and head are the same executable, byte for byte.** Every comparison below is an A/A control.", ""]
    if not report["comparison"]:
        return "\n".join([*lines, f"{len(report['samples'])} samples were recorded. There is no comparison."]) + "\n"
    for workload, found in report["comparison"].items():
        shape = WORKLOADS[workload]
        lines += [f"### {TITLES[workload].capitalize()}", "",
                  f"{shape['requests']:,} requests in each sample, " + (
                      f"each a stream of {shape['units']} units of {shape['unit_bytes']:,} bytes on the wire, on a connection of its own."
                      if shape["units"] else f"{shape['batch']} on each connection."), ""]
        limited = found["client_limited_samples"]
        if limited:
            lines += [f"**The load client limited {limited} of {design['repetitions'] * len(ARMS)} samples**, so neither rates nor latencies are compared.", ""]
        lines += ["| Metric | " + " | ".join(CONTRASTS.values()) + " | Resolution |", "| --- |" + " ---: |" * (len(CONTRASTS) + 1)]
        for metric, changes in found["changes"].items():
            if metric in PACED and limited:
                lines.append(f"| {METRICS[metric]} |" + " not compared |" * (len(CONTRASTS) + 1))
                continue
            lines.append(f"| {METRICS[metric]} | " + " | ".join(controlled.show(changes[name]) for name in CONTRASTS)
                         + f" | ±{changes['resolution_percent']:.2f}% |")
        bad = [f"{METRICS[metric]}, {CONTRASTS[name]}" for metric, changes in found["changes"].items() if not (metric in PACED and limited)
               for name in (CONTRASTS if metadata["identical_builds"] else ("base_copies", "head_copies")) if missed(changes[name])]
        if bad:
            lines += ["", f"Controls whose interval misses zero, although their executables are identical: {'; '.join(bad)}."]
        lines += ["", "| Median | Requests/s | Units/s | P50 ms | P95 ms | P99 ms | P99.9 ms, all samples | Server CPU µs/request "
                  "| Server CPU µs/unit | Peak MiB | Server CPU | Client CPU |", "| --- |" + " ---: |" * 11]
        for build, values in found["values"].items():
            middle = {name: value["median"] if isinstance(value, dict) else value for name, value in values.items()}
            lines.append(f"| {build} | " + " | ".join(show(middle[name]) for name in (
                "requests_per_second", "units_per_second", "p50_ms", "p95_ms", "p99_ms", "pooled_p999_ms", "server_cpu_us_per_request",
                "server_cpu_us_per_unit", "peak_rss_mib")) + f" | {middle['server_cpu_share']:.0%} | {middle['client_cpu_share']:.0%} |")
        lines.append("")
    lines += ["### System calls, in a separate run", ""]
    traced = report["tracing"]
    if not traced or not traced["available"]:
        lines += [f"Unavailable: {traced['reason'] if traced else 'not run'}.", ""]
    else:
        lines += [f"{traced['tool']}, {traced['clients']} clients. Tracing slows the server, so nothing above comes from these runs. "
                  "Calls that wait or look for connections, such as accept4, poll and futex, grow with the time and not only with the requests.", "",
                  "| Workload | Build | Calls per request | Calls per unit | Most frequent, per request | Elapsed, traced / untraced |",
                  "| --- | --- | ---: | ---: | --- | ---: |"]
        for row in traced["results"]:
            calls, units = row["calls_per_request"], WORKLOADS[row["workload"]]["units"]
            most = ", ".join(f"{name} {calls[name]:,.1f}" for name in sorted(calls, key=calls.get, reverse=True)[:4])
            total = sum(calls.values())
            unit = f"{total / units:.2f}" if units else "n/a"
            lines.append(f"| {row['workload']} | {row['build']} | {total:,.1f} | {unit} | {most} | {row['elapsed_factor']:.1f} |")
        lines.append("")
    machine, queues = metadata.get("processor") or {}, [row["server"].get("listen_queue") or {} for row in report["samples"]]
    limits = sorted({queue.get("limit") for queue in queues} - {None})
    lines += [
        "### Machine and builds", "",
        f"- Processor: {machine.get('model') or 'unknown'}, {len(metadata['cpu_affinity'])} CPUs for this run.",
        f"- Accept queue of the listener, as the kernel reports it: {', '.join(map(str, limits)) or 'unknown'} connections. The clients open {CLIENTS} at a time.",
        *(f"- {name}: `{value}`" for name, value in metadata.get("provenance", {}).items()), "",
        "### How to read this", "",
        f"- Each interval is a 95% interval over {design['repetitions']} repetitions on one runner. It describes the spread within this run and says "
        "nothing about other runs or processors. About one in twenty misses zero by chance, even between identical executables.",
        "- **Resolution** is half the width of the A/B interval. A real change smaller than that would likely not be noticed.",
        "- Client and server share all CPUs over loopback. A change of the server's cost therefore moves rates and latencies by less than its own size.",
        "- Fang ends the connection after a stream. Every stream result therefore includes opening and ending one.",
        "- Latency is that of a whole response, up to the end of its connection for a stream. When single units arrive is not measured, because one read "
        "returns many of them.",
        "- Server CPU per unit is that of a whole stream divided by its units, with the head and the connection.",
        "- A unit counts as submitted when the writer returned success, and as received when the client compared its bytes. Every sample above has as many "
        "of both as the workload offers.",
        f"- P99.9 needs {BEYOND} observations beyond it. One sample of streams is too small for that, so the table shows it over all samples of a build, "
        "without an interval.",
        "- Within a workload the order is balanced and shuffled from the recorded seed. The order of the workloads is only shuffled.",
        "", f"Seed `{design['seed']}`. `results.json` holds every raw latency, and `stream_pair.py replay` computes everything here again from it."]
    return "\n".join(lines) + "\n"


# Measure, and replay.

def renew(originals, directory, identities):
    """Give every arm a new file with the bytes of its own build. Two equal files can differ a little in speed for as long as both
    exist, for example by where they lie in memory, and no interval over repetitions would show that."""
    for arm in ARMS:
        # Write the new file before the old one goes, so that it cannot take the same place.
        fresh = directory / f"{arm}.new"
        shutil.copy(originals[arm], fresh)
        with fresh.open("rb") as copied:
            os.fsync(copied.fileno())
        os.replace(fresh, directory / arm)
    binaries = {arm: directory / arm for arm in ARMS}
    if controlled.run.binary_identity(binaries) != {arm: identities[arm] for arm in ARMS}:
        raise ValueError("a copy differs from its build")
    if len({(path.stat().st_dev, path.stat().st_ino) for path in binaries.values()}) != len(ARMS):
        raise ValueError("two arms share a file")
    return binaries | {"client": originals["client"]}


def same_builds(images):
    """Require that the two independent builds of each commit are identical, and say whether base and head are."""
    for build in ("base", "head"):
        first, second = (images[f"{build}-{copy}"]["sha256"] for copy in (1, 2))
        if first != second:
            raise ValueError(f"two builds of the {build} commit differ: {first} and {second}")
    return images["base-1"]["sha256"] == images["head-1"]["sha256"]


def publish(report, output):
    (output / "results.json").write_text(json.dumps(report) + "\n")
    (output / "summary.md").write_text(summary(report))
    (output / "hashes.txt").write_text("".join(
        f"{hashlib.sha256((output / name).read_bytes()).hexdigest()}  {name}\n" for name in ("results.json", "summary.md")))


def measure(report, output, fresh, sampler=sample, tracer=trace, clock=time.monotonic):
    """Run the whole schedule. The first invalid sample ends the run, because the rest could not be balanced."""
    metadata, design = report["metadata"], report["settings"]

    def fail(reason):
        report.update(status="failed", reason=reason, comparison=None)
        publish(report, output)
        print(reason, file=sys.stderr)
        return 1

    begin, repetition, binaries = clock(), 0, None
    for sequence, (number, workload, arm) in enumerate(schedule(design["repetitions"], design["seed"]), 1):
        if number != repetition:
            try:
                repetition, binaries = number, fresh()
            except (OSError, ValueError) as error:
                return fail(f"repetition {number}: {error}")
        logs = f"{workload}-{number:02}-{arm}"
        row = dict(sequence=sequence, repetition=number, workload=workload, arm=arm, logs=logs, started_seconds=clock() - begin)
        row.update(sampler(binaries, arm, workload, output / f"{logs}.stderr.log"))
        row["finished_seconds"] = clock() - begin
        report["samples"].append(row)
        # Append each sample. Rewriting the growing report would lengthen the pause before every next one.
        with (output / "progress.jsonl").open("a") as stream:
            print(json.dumps(row), file=stream)
        try:
            check_sample(row)
        except (KeyError, TypeError, ValueError) as error:
            return fail(f"{logs}: {error if type(error) is ValueError else repr(error)}")
        row["metrics"] = metrics(row, len(metadata["cpu_affinity"]), metadata["ticks_per_second"])
    report["comparison"] = compare(report["samples"], design["repetitions"])
    report["status"] = "passed"
    report["tracing"] = tracer(binaries, output)
    publish(report, output)
    return 0


def recompute(report):
    """Check a saved run again from its raw samples. Whatever the file derives from them must agree."""
    if report["schema_version"] != SCHEMA:
        raise ValueError("another report format. Use the harness that wrote it")
    if (report["status"], report["reason"]) != ("passed", None):
        raise ValueError("the run did not pass")
    metadata, design = report["metadata"], report["settings"]
    if design["repetitions"] not in REPETITIONS or not agrees(design, json.loads(json.dumps(settings(design["repetitions"], design["seed"])))):
        raise ValueError("the run has another design than this harness")
    if metadata["identical_builds"] is not same_builds(metadata["binaries"]):
        raise ValueError("the run says wrongly whether its builds are identical")
    rows, finished, seen = [], 0, set()
    planned = list(schedule(design["repetitions"], design["seed"]))
    if [(row["repetition"], row["workload"], row["arm"]) for row in report["samples"]] != planned:
        raise ValueError("the samples are not the whole schedule in its order")
    for sequence, saved in enumerate(report["samples"], 1):
        row = {name: value for name, value in saved.items() if name != "metrics"}
        try:
            check_sample(row)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{row['logs']}: {error}") from None
        if row["sequence"] != sequence or not finished <= row["started_seconds"] < row["finished_seconds"] < math.inf:
            raise ValueError(f"{row['logs']}: the recorded times are not in the order of the samples")
        finished = row["finished_seconds"]
        digest = hashlib.sha256(json.dumps(row["measurement"]["latency_ns"]).encode()).digest()
        if digest in seen:
            raise ValueError(f"{row['logs']} is a copy: another sample has the same latencies")
        seen.add(digest)
        row["metrics"] = metrics(row, len(metadata["cpu_affinity"]), metadata["ticks_per_second"])
        if not agrees(saved["metrics"], row["metrics"]):
            raise ValueError(f"{row['logs']}: the saved metrics do not follow from the sample")
        rows.append(row)
    comparison = compare(rows, design["repetitions"])
    if not agrees(report["comparison"], comparison):
        raise ValueError("the saved comparison does not follow from the samples")
    if report["tracing"]["available"]:
        results = report["tracing"]["results"]
        planned = [(workload, build, requests) for workload, requests in TRACE["requests"].items() for build in ("base", "head")]
        if [(row["workload"], row["build"], row["requests"]) for row in results] != planned:
            raise ValueError("the system calls are not those of every workload and build")
        if not all(agrees(row, traced_result(**{name: value for name, value in row.items() if name not in ("calls_per_request", "elapsed_factor")}))
                   for row in results):
            raise ValueError("the saved system calls do not follow from their two traces")
    return comparison


def replay(directory, identical=False):
    """Check the hashes of a saved run and compute it again. With `identical` it must also be an A/A run."""
    wanted = dict(reversed(line.split("  ", 1)) for line in (directory / "hashes.txt").read_text().splitlines())
    if set(wanted) != {"results.json", "summary.md"}:
        raise ValueError("hashes.txt does not name the two results")
    for name, digest in wanted.items():
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} does not have its recorded hash")
    report = json.loads((directory / "results.json").read_text())
    try:
        recompute(report)
        if summary(report) != (directory / "summary.md").read_text():
            raise ValueError("the saved summary does not follow from the results")
        if identical and not report["metadata"]["identical_builds"]:
            raise ValueError("base and head are different executables, so this is no A/A run")
    except (KeyError, TypeError, AttributeError, ArithmeticError, IndexError) as error:
        raise ValueError(f"not a report of this harness: {error!r}") from error
    return report


def verdict(graph):
    """The rules of the HTTP/2 comparison for the one action that proves and links a server, applied to this server."""
    before = h2_pair.VERDICT
    h2_pair.VERDICT = VERDICT
    try:
        return h2_pair.verdict(graph)
    finally:
        h2_pair.VERDICT = before


def independent(text):
    """How many actions a build ran for this server and for Fang, from Bazel's execution log in JSON. Not one of them may come
    from a cache, because the result would then be that of an earlier build. Rattle's own library may."""
    decoder, position, ran = json.JSONDecoder(), 0, {}
    while position < len(text):
        action, position = decoder.raw_decode(text, position)
        while position < len(text) and text[position].isspace():
            position += 1
        label = action.get("targetLabel", "")
        if label.startswith(("//stream:", "@@fang")):
            if action.get("cacheHit") is not False and action.get("cacheHit") is not None:
                raise Failure(f"{action.get('mnemonic')} of {label} came from a cache")
            ran[action.get("mnemonic"), label] = ran.get((action.get("mnemonic"), label), 0) + 1
    if not any(label.startswith("@@fang") for _, label in ran) or (VERDICT[1], VERDICT[0]) not in ran:
        raise Failure("the log does not hold the server's verdict and Fang's own actions")
    return sum(ran.values())


def digests(names):
    return {name: hashlib.sha256((HERE.parent / name).read_bytes()).hexdigest() for name in names}


def main(arguments=None, sampler=sample, tracer=trace):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measured = commands.add_parser("measure", help="run the balanced samples")
    measured.add_argument("--base", type=revision, required=True)
    measured.add_argument("--head", type=revision, required=True)
    measured.add_argument("--bin-dir", type=Path, required=True, help="holds client and the four builds base-1, base-2, head-1 and head-2")
    measured.add_argument("--output", type=Path, required=True)
    measured.add_argument("--repetitions", type=int, choices=REPETITIONS, default=REPETITIONS[-1])
    measured.add_argument("--seed", help="16 hexadecimal digits that decide the order (default: random, and recorded)")
    measured.add_argument("--provenance", type=Path, help="lines of name=value to keep with the results")
    for name, text in (("replay", "compute a saved run again from its raw samples"),
                       ("gate", "the same, and require identical servers")):
        commands.add_parser(name, help=text).add_argument("directory", type=Path)
    checked = commands.add_parser("verdict", help="require the no-fallback, zero-axiom verdict of the server in an action graph")
    checked.add_argument("graph", type=Path, help="bazel aquery --output=jsonproto with command lines and parameter files")
    logged = commands.add_parser("independent", help="require that a build took nothing of this server or of Fang from a cache")
    logged.add_argument("log", type=Path, help="bazel build --execution_log_json_file")
    args = parser.parse_args(arguments)
    try:
        if args.command == "independent":
            print(f"{independent(args.log.read_text())} actions of the server and of Fang ran, and none came from a cache")
            return 0
        if args.command == "verdict":
            kept = verdict(json.loads(args.graph.read_text()))
            print(f"{VERDICT[1]} of {VERDICT[0]}: --no-fallback once, no --fallback and no --axiom, no list of axioms; "
                  f"{kept['arguments']} arguments with SHA-256 {kept['sha256']}")
            return 0
        if args.command != "measure":
            report = replay(args.directory, args.command == "gate")
            print(f"{len(report['samples'])} samples agree with every metric, the comparison and the summary."
                  + (" Base and head are the same executable." if report["metadata"]["identical_builds"] else ""))
            return 0
        if args.base == args.head:
            raise ValueError("base and head must differ")
        seed = args.seed or secrets.token_hex(8)
        if not re.fullmatch(r"[0-9a-f]{16}", seed):
            raise ValueError("the seed must be 16 hexadecimal digits")
        known = h2_pair.provenance(args.provenance.read_text()) if args.provenance else {}
        args.output.mkdir(parents=True, exist_ok=True)
        if (args.output / "results.json").exists() or (args.output / "progress.jsonl").exists():
            raise ValueError(f"{args.output} already holds a run")
        originals = {name: args.bin_dir.resolve() / name for name in ("client", *ARMS)}
        images = controlled.run.binary_identity(originals)
        identical = same_builds(images)
        cpus = sorted(os.sched_getaffinity(0))
        metadata = dict(
            revisions=dict(base=args.base, head=args.head), provenance=known, binaries=images, identical_builds=identical,
            harness=digests(HARNESS), fixture=digests(FIXTURE), harness_commit=os.getenv("GITHUB_SHA"), rattle_commit=os.getenv("RATTLE_COMMIT"),
            run_id=os.getenv("GITHUB_RUN_ID"), run_attempt=os.getenv("GITHUB_RUN_ATTEMPT"), runner_image=os.getenv("ImageVersion"),
            python_version=platform.python_version(), uname=platform.uname()._asdict(), processor=h2_pair.processor(Path("/proc/cpuinfo").read_text()),
            topology=controlled.topology(cpus), cpu_affinity=cpus, kernel_limits=h2_pair.kernel_limits(), ticks_per_second=os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, Failure) as error:
        parser.error(str(error))
    report = dict(schema_version=SCHEMA, status="incomplete", reason=None, metadata=metadata,
                  settings=settings(args.repetitions, seed), samples=[], comparison=None, tracing=None)
    copies = args.bin_dir.resolve() / "copies"
    copies.mkdir(exist_ok=True)
    return measure(report, args.output, lambda: renew(originals, copies, images), sampler, tracer)


if __name__ == "__main__":
    sys.exit(main())
