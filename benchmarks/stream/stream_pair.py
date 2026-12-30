#!/usr/bin/env python3
"""Compare the chunked responses and event streams of two Fang builds with balanced A/A and A/B samples on one runner."""

import argparse
import contextlib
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
import threading
import time

# The hosted interpreter uses -I. Import only the harnesses next to this one.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import controlled
import h2_pair
from run import measured_usage
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stream_build
from controlled import ARMS, CONTRASTS, SQUARE, agrees, build_of, estimate, percent, revision
from h2_pair import Failure


SCHEMA = 4
UNITS = 512
REPETITIONS = (8, 16)
# Requests on one connection, units of one response, and the bytes of one unit on the wire and of the last response of a
# connection. The client and the server each have their own definition of them.
WORKLOADS = {
    "raw": dict(batch=1, units=UNITS, unit_bytes=70, response_bytes=66 + 512 * 70 + 5),
    "lines": dict(batch=1, units=UNITS, unit_bytes=59, response_bytes=99 + 512 * 59 + 5),
    "long": dict(batch=1, units=UNITS, unit_bytes=1039, response_bytes=99 + 512 * 1039 + 5),
    "slow": dict(batch=1, units=8192, unit_bytes=1039, response_bytes=99 + 8192 * 1039 + 5),
    "plaintext": dict(batch=16, units=0, unit_bytes=0, response_bytes=112),
}
# What is compared: a workload with a number of clients that each send one request at a time, and the requests of the
# warm-up and of the measurement. A single client gets fewer, because nothing runs beside it, but enough for a P99.9 over
# all samples of a build.
LOADS = {1: dict(warm_up=16, requests=320), 16: dict(warm_up=64, requests=1024), 64: dict(warm_up=64, requests=1024)}
CELLS = {f"{workload}-{clients}": dict(workload=workload, clients=clients, **load)
         for workload in ("raw", "lines", "long") for clients, load in LOADS.items()}
CELLS["plaintext-16"] = dict(workload="plaintext", clients=16, warm_up=1024, requests=65536)
TITLES = {"raw": "raw 64-byte chunks", "lines": "events of three short lines", "long": "events of one 1,024-byte line",
          "slow": "8,192 events of one 1,024-byte line", "plaintext": "plain keep-alive (control)"}
SERVER = dict(workers=64, queue=1024, requests_per_connection=100, configuration="default")
PERCENTILES = {"p50_ms": 0.5, "p95_ms": 0.95, "p99_ms": 0.99, "p999_ms": 0.999}
BEYOND = 10  # So many observations must lie beyond a percentile.
METRICS = {"requests_per_second": "Requests/s", "server_cpu_us_per_request": "Server CPU/request", "p50_ms": "P50", "p95_ms": "P95",
           "p99_ms": "P99", "p999_ms": "P99.9", "peak_rss_mib": "Peak memory"}
# What the pace of the load decides. Every client waits for its answer, so a latency is a rate seen from the other side.
PACED = ("requests_per_second", *PERCENTILES)
BUSY = 0.85  # Below this share of all CPUs, something other than the server's cost set the rate of clients that could fill them.
PHASE_SECONDS = 120
# What the kernel counts in this network namespace. A sample is invalid if the listener or a socket's own queue dropped
# something, because a client then waits for a retransmission. The others are recorded and shown.
KERNEL = {"netstat": ("TcpExt:", ("ListenOverflows", "ListenDrops", "TCPBacklogDrop", "TCPRcvQDrop", "TCPAbortOnData", "TCPAbortOnClose", "TCPTimeouts")),
          "snmp": ("Tcp:", ("RetransSegs", "OutRsts", "EstabResets"))}
COUNTERS = tuple(name for _, names in KERNEL.values() for name in names)
DROPS = ("ListenOverflows", "ListenDrops", "TCPBacklogDrop", "TCPRcvQDrop")
UNTIMED_DROPS = DROPS[:2]  # In the runs beside the samples only the listener's count: they compare no times.
# Each run of a trace: how many times the requests, and whether it is traced.
TRACE_RUNS = {"once": (1, True), "twice": (2, True), "untraced": (2, False)}
TRACE_ARMS = ("base-1", "head-1")
TRACE = dict(clients=4, requests={"raw": 64, "lines": 64, "long": 64, "plaintext": 1024})
# Clients that read little at a time and pause, in runs of their own after all timed samples. The response is twice as large
# as the largest send buffer that Linux gives a socket by itself. With these pauses it takes a little over a second, and
# the server's own limit for a whole response is five.
SLOW = dict(workload="slow", clients=16, requests=32, read_bytes=8192, pause_us=1000, receive_buffer=65536)
SLOW_ARMS = ("base-1", "head-1", "head-2", "base-2")
# The number of `sendto`, as /proc shows it for a thread that sleeps in this call. The server's sockets block, so such a
# thread waits for room in its send buffer. The name of the place in the kernel would not do: it is the same for a
# thread that waits for input.
SENDING = {"x86_64": "44", "aarch64": "206"}.get(platform.machine())
VERDICT = ("//stream:stream_server", "RattleVerdict")
UNLISTED = ("hashes.txt", "harness.log")
# What the steps of the workflow leave before the samples. A local trial may not have them.
BUILD_LOGS = ("go-build.log", "fang-build.log", *(f"{arm}-fang.txt" for arm in ARMS))
PROBE = "trace-probe.txt"
PAIR_SOURCES = ("pull request", "dispatch")
LOCAL = "local trial"  # What stands for the id and attempt of a run that GitHub did not start.
HERE = Path(__file__).resolve().parent
HARNESS = ("stream/stream_pair.py", "stream/stream_build.py", "controlled.py", "h2_pair.py", "run.py")
FIXTURE = ("stream/stream_server.rt", "stream/BUILD.bazel", "stream/client/main.go")


def settings(repetitions, seed):
    """The design, as every report states it."""
    return dict(arms=list(ARMS), square=[list(row) for row in SQUARE], workloads=WORKLOADS, cells=CELLS, server=SERVER,
                repetitions=repetitions, seed=seed, percentiles=PERCENTILES, observations_beyond_a_percentile=BEYOND, busy=BUSY, tracing=TRACE, slow_readers=SLOW)


def shuffled(seed, label, items):
    """An order that depends on the seed and the label only, on every version of Python."""
    return sorted(items, key=lambda item: hashlib.sha256(f"{seed}/{label}/{item!r}".encode()).digest())


def schedule(repetitions, seed):
    """Yield every sample in run order.

    Every row of the square is one build, the other twice, and the first again, so that a steady drift cancels. For each
    block of four repetitions the seed decides which build takes which two letters, which copy takes which of them, and
    the order of the rows. Within a cell and block every arm then takes each position once and directly follows each
    other arm once. The order of the cells is random and not balanced."""
    for block in range(repetitions // len(SQUARE)):
        letters = {}
        for pair, build in zip(((0, 2), (1, 3)), shuffled(seed, f"{block}/builds", ("base", "head"))):
            letters.update(zip(pair, shuffled(seed, f"{block}/copies", (f"{build}-1", f"{build}-2"))))
        for index, row in enumerate(shuffled(seed, f"{block}/rows", SQUARE), 1):
            repetition = block * len(SQUARE) + index
            for cell in shuffled(seed, f"{repetition}/cells", CELLS):
                for letter in row:
                    yield repetition, cell, letters[letter]


# One sample.

def line_of(process, wanted, seconds, *, port=False):
    """Read one bounded control line under a single deadline. DONE can be followed immediately by JSON."""
    deadline = time.monotonic() + seconds
    if wanted == "READY" and process.poll() is not None:
        raise Failure("process exited before READY")
    line = bytearray()
    while len(line) < h2_pair.MAX_READY_BYTES:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
            raise Failure(f"no {wanted} within {seconds} seconds")
        # All pipes use bufsize=0. Leave any following JSON for communicate().
        byte = os.read(process.stdout.fileno(), 1)
        if not byte:
            raise Failure(f"EOF before complete {wanted} line")
        if byte == b"\n":
            break
        line.extend(byte)
    else:
        raise Failure(f"{wanted} record exceeds byte limit")
    if time.monotonic() >= deadline:
        raise Failure(f"no {wanted} within {seconds} seconds")
    text = line.decode("ascii", errors="replace").removesuffix("\r")
    word, _, rest = text.partition(" ")
    if word != wanted:
        raise Failure(f"{text!r} instead of {wanted}")
    if port or wanted == "SUBMITTED":
        if not re.fullmatch(r"[0-9]+[ \t]*", rest) or (port and not 1 <= int(rest) <= 65535):
            raise Failure(f"invalid {wanted} number")
    elif rest.strip(" \t"):
        raise Failure(f"unexpected data after {wanted}")
    # DONE and SUBMITTED may already be buffered when the child exits normally.
    if wanted == "READY" and process.poll() is not None:
        raise Failure("process exited before READY")
    return rest


def run_client(binary, port, workload, clients, requests, errors, before, after, reading=()):
    """Let the client send its requests. `before` runs right before its first one, and `after` right after its last."""
    batch = WORKLOADS[workload]["batch"]
    command = [str(binary), f"-port={port}", f"-workload={workload}", f"-clients={clients}", f"-requests={requests // clients}", f"-batch={batch}", *reading]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, bufsize=0) as client:
        code = None
        try:
            line_of(client, "READY", 10)
            before()
            client.stdin.write(b"\n")
            line_of(client, "DONE", PHASE_SECONDS)
            after()
            text, _ = client.communicate(timeout=30)
            code = client.returncode
        finally:
            client.kill()
    found = json.loads(text)
    if not isinstance(found, dict) or "exit_code" in found:
        raise Failure("the client's record is not one")
    return dict(found, exit_code=code)


def kernel_counters(root=Path("/proc/net")):
    result = {}
    for file, (group, names) in KERNEL.items():
        try:
            text = (root / file).read_text()
        except OSError:
            text = ""
        result.update(h2_pair.counters(text, group, names))
    return result


def server_state(pid):
    return dict(ticks=h2_pair.cpu_ticks(Path(f"/proc/{pid}/stat").read_text()), seconds=time.monotonic())


def sample(binaries, arm, workload, log, plan, clients, tracer=(), reading=(), watch=lambda pid: contextlib.nullcontext()):
    """Run the phases of the plan against a fresh server. `log` receives the standard error of the server and of the client.
    `watch` may look at the server's process during them. With a tracer, the process that starts is the tracer, so neither
    processor time nor memory is recorded."""
    row = dict(server={}, error=None, **dict.fromkeys(plan))
    before = kernel_counters()
    with log.open("wb") as errors, subprocess.Popen(
            [*tracer, str(binaries[arm])], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, bufsize=0) as server:
        state = row["server"]
        look = (lambda: None) if tracer else (lambda: server_state(server.pid))
        try:
            port = int(line_of(server, "READY", 30, port=True))
            state["listen_queue"] = h2_pair.observed_queue(port)
            with watch(server.pid):
                for phase, requests in plan.items():
                    row[phase] = run_client(
                        binaries["client"], port, workload, clients, requests, errors,
                        lambda: state.update(before=look()), lambda: state.update(after=look()), reading)
            if not tracer:
                state.update(h2_pair.memory_kib(Path(f"/proc/{server.pid}/status").read_text()))
            server.stdin.write(b"\n")
            state["submitted_units"] = int(line_of(server, "SUBMITTED", 30))
            state["exit_code"] = server.wait(timeout=30)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError, Failure) as error:
            row["error"] = f"{type(error).__name__}: {error}"
        finally:
            server.kill()
    row["kernel"] = dict(before=before, after=kernel_counters())
    return row


# What a sample says.

def whole(value, least=0):
    return type(value) is int and value >= least


def finite(value, least=0):
    return type(value) in (int, float) and math.isfinite(value) and value >= least


def check_client(record, workload, requests, clients, read_bytes=65536, pause_us=0, receive_buffer=0):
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
        connections=requests // design["batch"], details=[], read_bytes=read_bytes, pause_ns=1000 * pause_us, receive_buffer=receive_buffer,
        wire_bytes_per_response=design["response_bytes"], exit_code=0)
    for name, value in expected.items():
        if type(record.get(name)) is not type(value) or record[name] != value:
            raise ValueError(f"{name} is {record.get(name)!r} and not {value!r}")
    latency = record.get("latency_ns")
    if not isinstance(latency, list) or len(latency) != requests or set(map(type, latency)) != {int} or min(latency) < 1:
        raise ValueError("the latencies are not one positive number for each request")
    if not whole(record.get("elapsed_ns"), max(latency)) or not whole(record.get("client_cpu_ns"), 1):
        raise ValueError("the client's elapsed time or processor time is impossible")
    # Each client sends one request at a time, so its latencies fit into the elapsed time.
    if sum(latency) > clients * record["elapsed_ns"]:
        raise ValueError("the latencies do not fit into the elapsed time")


def check_server(row, offered, clients, limits, kind="timed"):
    """Require that the server ended well, that its writer took every unit, and that everything about it was recorded: each
    counter by itself, because the difference of two wrong ones can look right. A run beside the samples is `untimed`, and
    may be too short for a tick. In a `traced` one the server's processor time and memory are unknown."""
    server, kernel = row["server"], row["kernel"]
    if type(server.get("exit_code")) is not int or server["exit_code"] != 0:
        raise ValueError(f"the server ended with {server.get('exit_code')!r}")
    if not whole(server.get("submitted_units")) or server["submitted_units"] != offered:
        raise ValueError(f"the server submitted {server.get('submitted_units')!r} units of {offered}")
    if set(server) != {"listen_queue", "before", "after", "submitted_units", "exit_code"} | (set() if kind == "traced" else {"peak_rss_kib", "end_rss_kib"}):
        raise ValueError(f"the server's record is not that of a {kind} run: {sorted(server)}")
    if kind == "traced" and (server["before"], server["after"]) != (None, None):
        raise ValueError("a traced run has the processor time of its tracer")
    for name in () if kind == "traced" else ("before", "after"):
        if set(server[name]) != {"ticks", "seconds"} or not whole(server[name]["ticks"]) or not finite(server[name]["seconds"]):
            raise ValueError(f"the server's processor time {name} the requests is {server[name]!r}")
    if kind != "traced" and not whole(server["after"]["ticks"] - server["before"]["ticks"], int(kind == "timed")):
        raise ValueError("the server used no measurable processor time")
    if kind != "traced" and (not whole(server.get("peak_rss_kib"), 1) or not whole(server.get("end_rss_kib"), 1) or server["end_rss_kib"] > server["peak_rss_kib"]):
        raise ValueError("the server's memory is unknown or impossible")
    queue = server.get("listen_queue")
    if not isinstance(queue, dict) or set(queue) != {"waiting", "limit"} or not whole(queue["waiting"]) or not whole(queue["limit"], 1):
        raise ValueError(f"the listener's queue was not observed: {queue!r}")
    if queue["waiting"] or queue["limit"] < clients or queue["limit"] > limits["core/somaxconn"]:
        raise ValueError(f"the listener's queue is impossible or too short for {clients} clients: {queue}")
    if set(kernel) != {"before", "after"} or any(set(kernel[name]) != set(COUNTERS) for name in kernel):
        raise ValueError("the kernel's counters were not recorded")
    for name in COUNTERS:
        first, last = kernel["before"][name], kernel["after"][name]
        if not whole(first) or not whole(last, first):
            raise ValueError(f"the kernel's {name} is unknown or impossible: {first!r} and {last!r}")
        if name in (DROPS if kind == "timed" else UNTIMED_DROPS) and last != first:
            raise ValueError(f"the kernel counted {last - first} {name}")


def window(row):
    return row["server"]["after"]["seconds"] - row["server"]["before"]["seconds"]


def check_capacity(row, machine):
    """No processes can use more processor time than the CPUs have, neither alone nor together. The server's window holds the
    client's requests, so both must fit into it. The server up to its second reading, and the client in its warm-up and its
    requests, must fit into a sample's whole time.

    A difference of two readings can be too large by less than two ticks, because each reading drops a part of a tick of the
    user and of the system time, and by a tick for each CPU, because the kernel books a running thread's time only at its ticks."""
    cpus, hertz = len(machine["cpu_affinity"]), machine["ticks_per_second"]
    server, slack = row["server"], (cpus + 2) / hertz
    clients = {phase: row[phase] for phase in ("warm_up", "measurement") if phase in row}
    for phase, client in clients.items():
        if client["client_cpu_ns"] / 1e9 > client["elapsed_ns"] / 1e9 * cpus + slack:
            raise ValueError(f"the client's processor time in the {phase} is more than its CPUs have")
    if server["before"] is None:
        return  # Under a tracer the server's processor time is unknown.
    if row["measurement"]["elapsed_ns"] / 1e9 > window(row):
        raise ValueError("the processor time window does not hold the requests")
    used, client = (server["after"]["ticks"] - server["before"]["ticks"]) / hertz, row["measurement"]["client_cpu_ns"] / 1e9
    if used > window(row) * cpus + slack:
        raise ValueError("the server's processor time is more than its CPUs have")
    if used + client > window(row) * cpus + 2 * slack:
        raise ValueError("the processor time of the server and the client together is more than their CPUs have")
    if "started_seconds" in row:
        total = server["after"]["ticks"] / hertz + sum(client["client_cpu_ns"] for client in clients.values()) / 1e9
        if total > (row["finished_seconds"] - row["started_seconds"]) * cpus + (1 + len(clients)) * slack:
            raise ValueError("the processor time of the whole sample is more than its CPUs have")


def check_machine(metadata):
    """Require what every sample's checks and metrics rest on."""
    cpus = metadata["cpu_affinity"]
    if not cpus or not all(map(whole, cpus)) or cpus != sorted(set(cpus)):
        raise ValueError(f"the CPUs of the run are {cpus!r}")
    if not whole(metadata["ticks_per_second"], 1):
        raise ValueError(f"the ticks of a second are {metadata['ticks_per_second']!r}")
    if not whole(metadata["kernel_limits"]["core/somaxconn"], 1):
        raise ValueError("the kernel's limit of a listener's queue is unknown")


def digest_of(record):
    return hashlib.sha256(json.dumps(record["latency_ns"]).encode()).hexdigest()


def check_sample(row, machine):
    """Require everything that a valid primary sample records. The message is the reason of an invalid one."""
    if row["error"]:
        raise ValueError(row["error"])
    cell = CELLS[row["cell"]]
    for phase, requests in (("warm_up", cell["warm_up"]), ("measurement", cell["requests"])):
        check_client(row[phase], cell["workload"], requests, cell["clients"])
    check_server(row, (cell["warm_up"] + cell["requests"]) * WORKLOADS[cell["workload"]]["units"], cell["clients"], machine["kernel_limits"])
    if not finite(row["started_seconds"]) or not finite(row["finished_seconds"], row["started_seconds"]):
        raise ValueError("the recorded times are impossible")
    if not (row["warm_up"]["elapsed_ns"] + row["measurement"]["elapsed_ns"]) / 1e9 <= row["finished_seconds"] - row["started_seconds"]:
        raise ValueError("the sample is shorter than its requests")
    if window(row) > row["finished_seconds"] - row["started_seconds"]:
        raise ValueError("the processor time window is longer than the sample")
    check_capacity(row, machine)


def rank(values, share):
    """The nearest-rank percentile of sorted values, or None with too few observations beyond it."""
    index = math.ceil(len(values) * share)
    return None if len(values) - index < BEYOND else values[index - 1] / 1e6


def metrics(row, cpus, ticks_per_second):
    """The metrics of a valid sample. One that its data does not support is None and never zero."""
    record, server, cell = row["measurement"], row["server"], CELLS[row["cell"]]
    units = WORKLOADS[cell["workload"]]["units"]
    seconds, requests, latency = record["elapsed_ns"] / 1e9, record["completed_requests"], sorted(record["latency_ns"])
    server_cpu = (server["after"]["ticks"] - server["before"]["ticks"]) / ticks_per_second
    client_cpu = record["client_cpu_ns"] / 1e9
    return dict(
        requests_per_second=requests / seconds, units_per_second=requests * units / seconds if units else None,
        **{name: rank(latency, share) for name, share in PERCENTILES.items()},
        server_cpu_us_per_request=1e6 * server_cpu / requests, server_cpu_us_per_unit=1e6 * server_cpu / requests / units if units else None,
        client_cpu_us_per_request=1e6 * client_cpu / requests, peak_rss_mib=server["peak_rss_kib"] / 1024,
        server_cpu_share=server_cpu / seconds / cpus, client_cpu_share=client_cpu / seconds / cpus,
        client_limited=client_cpu > server_cpu or (cell["clients"] >= cpus and (client_cpu + server_cpu) / seconds / cpus < BUSY))


def contrast(block, metric):
    """The log ratios of one cell and repetition: head against base, and each build against its own copy."""
    logs = {arm: math.log(block[arm][metric]) for arm in ARMS}
    return dict(head_base=(logs["head-1"] + logs["head-2"] - logs["base-1"] - logs["base-2"]) / 2,
                base_copies=logs["base-2"] - logs["base-1"], head_copies=logs["head-2"] - logs["head-1"])


def directions(ratios):
    """How many repetitions went each way. The last digits of a logarithm do not decide it, so a replay finds the same."""
    return dict(higher=sum(ratio > 1e-9 for ratio in ratios), lower=sum(ratio < -1e-9 for ratio in ratios), tied=sum(abs(ratio) <= 1e-9 for ratio in ratios))


def same_directions(saved, comparison):
    """The shared comparison of floats passes over `higher`, so compare these counts by themselves."""
    return all(saved[cell]["changes"][metric][name][way] == change[name][way] and type(saved[cell]["changes"][metric][name][way]) is int
               for cell, found in comparison.items() for metric, change in found["changes"].items() for name in CONTRASTS for way in ("higher", "lower", "tied"))


def compare(rows, repetitions):
    """Compare only within one cell and repetition. Every value follows from the raw samples."""
    result = {}
    for cell in CELLS:
        chosen = [row for row in rows if row["cell"] == cell]
        blocks = {}
        for row in chosen:
            blocks.setdefault(row["repetition"], {})[row["arm"]] = row["metrics"]
        if sorted(blocks) != list(range(1, repetitions + 1)) or any(set(block) != set(ARMS) for block in blocks.values()):
            raise ValueError(f"{cell}: samples are missing")
        values = {}
        for build in ("base", "head"):
            own = [row for row in chosen if build_of(row["arm"]) == build]
            names = own[0]["metrics"].keys() - {"client_limited"}
            values[build] = {name: None if None in (found := [row["metrics"][name] for row in own]) else dict(
                median=statistics.median(found), minimum=min(found), maximum=max(found)) for name in sorted(names)}
            pooled = sorted(value for row in own for value in row["measurement"]["latency_ns"])
            values[build]["pooled_p999_ms"] = rank(pooled, PERCENTILES["p999_ms"])
        changes, limited = {}, sum(row["metrics"]["client_limited"] for row in chosen)
        withheld = [metric for metric in METRICS if metric in PACED and limited]
        for metric in METRICS:
            if metric in withheld or any(row["metrics"][metric] is None for row in chosen):
                continue
            ratios = [contrast(blocks[repetition], metric) for repetition in sorted(blocks)]
            changes[metric] = {name: estimate(found := [ratio[name] for ratio in ratios]) | directions(found) for name in CONTRASTS}
            change = changes[metric]["head_base"]
            # The half-width, as a change in percent. A smaller change than this one would likely not be noticed.
            changes[metric]["resolution_percent"] = percent((math.log1p(change["high"] / 100) - math.log1p(change["low"] / 100)) / 2)
        # What is withheld has no change anywhere, so that no reader of this file can rank it by mistake.
        result[cell] = dict(values=values, changes=changes, client_limited_samples=limited, eligible=not withheld, withheld=withheld,
                            reason=f"{limited} of {len(chosen)} samples may be limited by the load client" if withheld else None)
    return result


# System calls, in a separate run after the primary samples.

def traced_result(workload, arm, runs, tables):
    """What follows from the three runs of TRACE_RUNS and from the tables of the two traced ones."""
    requests = TRACE["requests"][workload]
    once, twice = (strace_calls(tables[name]) for name in ("once", "twice"))
    calls = {name: (twice.get(name, 0) - once.get(name, 0)) / requests for name in sorted(once.keys() | twice.keys())}
    # Whatever a server does for a request, it needs a call to read it or to answer. Without that the tables are not two runs.
    if sum(calls.values()) < 1 / WORKLOADS[workload]["batch"]:
        raise ValueError(f"the traces of {workload} on {arm} do not show more calls for more requests")
    return dict(workload=workload, arm=arm, requests=requests, runs=runs, calls_per_request=calls,
                elapsed_factor=runs["twice"]["measurement"]["elapsed_ns"] / runs["untraced"]["measurement"]["elapsed_ns"])


# The table of `strace -c`, as version 6 writes it: columns of these widths, and an empty one for no errors.
TABLE_HEAD = "% time     seconds  usecs/call     calls    errors syscall"
TABLE_RULE = re.compile(r"------ ----------- ----------- --------- --------- (-{4,})")
TABLE_ROW = re.compile(r"( *\d+\.\d\d) ( *\d+\.\d{6}) ( *\d+) ( *\d+) ( *[1-9]\d*| {9}) (\w+)")
TABLE_WIDTHS = [6, 11, 11, 9, 9]


def table_row(line):
    """The share in hundredths of a percent, the microseconds, the microseconds for a call, the calls, the errors and the name."""
    found = TABLE_ROW.fullmatch(line)
    if not found or [len(cell) for cell in found.groups()[:5]] != TABLE_WIDTHS:
        raise ValueError(f"the table of system calls has a malformed line: {line!r}")
    return *(int(cell.replace(".", "").strip() or 0) for cell in found.groups()[:5]), found[6]


def strace_calls(text):
    """The number of calls of each system call in the table of `strace -c`. The table must be whole: nothing before or after it, its
    last line the total, and every column in agreement with it. So a table that was cut off can't pass for a complete one."""
    lines = text.split("\n")
    rule = TABLE_RULE.fullmatch(lines[1]) if len(lines) > 5 else None
    if not rule or lines[0] != TABLE_HEAD or lines[-1] != "" or lines[-3] != lines[1]:
        raise ValueError("no whole table of system calls")
    *rows, total = map(table_row, [*lines[2:-3], lines[-2]])
    share, time_all, average, calls_all, errors_all, name = total
    names = [row[5] for row in rows]
    if name != "total" or "total" in names or len(set(names)) != len(names) or max(map(len, names)) > len(rule[1]):
        raise ValueError("the table of system calls does not list each once and then the total")
    if (sum(row[3] for row in rows), sum(row[4] for row in rows)) != (calls_all, errors_all):
        raise ValueError("the table's calls or errors do not add up to its total")
    # Each time is rounded to a microsecond, and each share to a hundredth of a percent.
    if share != 10000 or 2 * abs(sum(row[1] for row in rows) - time_all) > len(rows) + 1:
        raise ValueError("the table's times do not add up to its total")
    for part, spent, each, calls, errors, name in (*rows, total):
        if calls < 1 or errors > calls or each * calls > spent + 1 or (each + 1) * calls < spent - 1:
            raise ValueError(f"the table's numbers of {name} do not fit together")
        if time_all and abs(part - 10000 * spent / time_all) > 1 + 10000 / time_all:
            raise ValueError(f"the table's share of {name} is not that of its time")
    return {row[5]: row[3] for row in rows}


def tracer_of(output, tool=None, execute=subprocess.run):
    """The path and version of a strace that can count calls on this machine, or why there is none. Only these are reasons
    to call the counts unavailable. Whatever goes wrong after this is a failure."""
    tool = tool or shutil.which("strace")
    if not tool:
        return None, "strace is not installed"
    try:
        version = execute([tool, "--version"], capture_output=True, text=True, timeout=10, check=True).stdout.splitlines()[0]
        table = output / PROBE
        execute([tool, "-f", "-c", "-o", str(table), sys.executable, "-I", "-c", "pass"], capture_output=True, text=True, timeout=30, check=True)
        strace_calls(table.read_text())
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as error:
        return None, f"strace cannot trace on this machine: {type(error).__name__}"
    return (tool, version), None


def trace_file(workload, arm, run):
    return f"trace-{workload}-{arm}-{run}.txt"


def trace(binaries, output, machine, run, sampler=sample, find=tracer_of):
    """Count system calls for each build and workload, or say why this machine cannot. The table holds a whole server
    process, so the cost of a request is the difference of two runs, of which one has twice as many requests. Every run
    keeps its own record, log and table."""
    found, reason = find(output)
    if not found:
        return dict(available=False, reason=reason)
    results = []
    for workload, requests in TRACE["requests"].items():
        for arm in TRACE_ARMS:
            runs = {}
            for name, (times, traced) in TRACE_RUNS.items():
                table = output / trace_file(workload, arm, name)
                row = dict(run=run, logs=table.stem, **sampler(binaries, arm, workload, table.with_suffix(".stderr.log"), dict(measurement=times * requests), TRACE["clients"],
                                              (found[0], "-f", "-c", "-o", str(table)) if traced else ()))
                check_traced(row, workload, times * requests, machine, run, table.stem, traced)
                runs[name] = row
            results.append(traced_result(workload, arm, runs, {name: (output / trace_file(workload, arm, name)).read_text() for name in ("once", "twice")}))
    return dict(available=True, tool=found[1], clients=TRACE["clients"], results=results)


def check_run(row, run):
    if row["run"] != run:
        raise ValueError(f"a record is that of another run: {row['run']}")


def check_traced(row, workload, requests, machine, run, logs, traced):
    """The requests and the server of a run beside the samples must be as exact as those of a sample."""
    if row["error"]:
        raise ValueError(row["error"])
    check_run(row, run)
    if row["logs"] != logs:
        raise ValueError(f"the record of {logs} is that of {row['logs']}")
    check_client(row["measurement"], workload, requests, TRACE["clients"])
    check_server(row, requests * WORKLOADS[workload]["units"], TRACE["clients"], machine["kernel_limits"], "traced" if traced else "untimed")
    check_capacity(row, machine)


def check_trace(tracing, machine, directory, run):
    """Count the calls again from the tables, and require every run of every workload and build once."""
    if tracing.get("available") is False:
        if set(tracing) != {"available", "reason"} or not str(tracing["reason"]).startswith(("strace is not installed", "strace cannot trace on this machine")):
            raise ValueError("the system calls are unavailable without a reason that this harness gives")
        return
    if tracing.get("available") is not True or tracing["clients"] != TRACE["clients"]:
        raise ValueError("the system calls are neither there nor unavailable")
    results = tracing["results"]
    if [(row["workload"], row["arm"]) for row in results] != [(workload, arm) for workload in TRACE["requests"] for arm in TRACE_ARMS]:
        raise ValueError("the system calls are not those of every workload and build")
    for result in results:
        workload, arm = result["workload"], result["arm"]
        if list(result["runs"]) != list(TRACE_RUNS):
            raise ValueError("a trace does not have its three runs")
        for name, (times, traced) in TRACE_RUNS.items():
            check_traced(result["runs"][name], workload, times * TRACE["requests"][workload], machine, run, Path(trace_file(workload, arm, name)).stem, traced)
        tables = {name: (directory / trace_file(workload, arm, name)).read_text() for name in ("once", "twice")}
        if not agrees(result, json.loads(json.dumps(traced_result(workload, arm, result["runs"], tables)))):
            raise ValueError("the saved system calls do not follow from their two traces")


# Slow readers, in a separate run after the primary samples.

class Watch:
    """Look every few milliseconds, from outside, in which system call each thread of a server sleeps."""

    def __init__(self, pid):
        self.tasks, self.over = Path(f"/proc/{pid}/task"), threading.Event()
        # All looks, those that saw the call of any thread, those that saw one wait for room, and the most such threads.
        self.found = dict(looks=0, seen=0, full=0, most=0)
        self.thread = threading.Thread(target=self.look)

    def look(self):
        while not self.over.wait(0.005):
            calls = []
            for task in self.tasks.glob("*/syscall"):
                with contextlib.suppress(OSError):  # A thread may end meanwhile, and the machine may not allow the look.
                    calls += task.read_text().split()[:1]
            full = calls.count(SENDING)
            self.found = dict(looks=self.found["looks"] + 1, seen=self.found["seen"] + (SENDING is not None and any(call.isdigit() for call in calls)),
                              full=self.found["full"] + (full > 0), most=max(self.found["most"], full))

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.over.set()
        self.thread.join()


def check_slow(rows, machine, run):
    """Require an exact and complete run of slow readers with every copy."""
    if [row["arm"] for row in rows] != list(SLOW_ARMS):
        raise ValueError("the slow readers are not those of every copy")
    for row in rows:
        if row["error"]:
            raise ValueError(row["error"])
        check_run(row, run)
        record, watched = row["measurement"], row["watched"]
        check_client(record, SLOW["workload"], SLOW["requests"], SLOW["clients"], SLOW["read_bytes"], SLOW["pause_us"], SLOW["receive_buffer"])
        check_server(row, SLOW["requests"] * WORKLOADS[SLOW["workload"]]["units"], SLOW["clients"], machine["kernel_limits"], "untimed")
        check_capacity(row, machine)
        if min(record["latency_ns"]) < WORKLOADS[SLOW["workload"]]["response_bytes"] // SLOW["read_bytes"] * 1000 * SLOW["pause_us"]:
            raise ValueError("a slow reader was faster than its pauses")
        looks, seen, full, most = (watched[name] for name in ("looks", "seen", "full", "most"))
        if not (whole(looks, 1) and whole(seen, 0) and whole(full, 0) and whole(most, 0)
                and full <= seen <= looks and most <= SLOW["clients"] and (full == 0) == (most == 0)):
            raise ValueError(f"the looks at the server's threads are impossible: {watched}")


def slow_readers(binaries, output, run, sampler=sample, watcher=Watch):
    """Let clients read slowly, once with each copy."""
    reading, rows = (f"-read-bytes={SLOW['read_bytes']}", f"-pause={SLOW['pause_us']}us", f"-receive-buffer={SLOW['receive_buffer']}"), []
    for arm in SLOW_ARMS:
        watches = []
        row = sampler(binaries, arm, SLOW["workload"], output / f"slow-{arm}.stderr.log", dict(measurement=SLOW["requests"]), SLOW["clients"],
                      (), reading, lambda pid: watches.append(watcher(pid)) or watches[-1])
        rows.append(dict(run=run, arm=arm, watched=watches[0].found if watches else None, **row))
    return rows


def slow_summary(rows, ticks_per_second):
    lines = ["### Slow readers, in a separate run", ""]
    if not rows:
        return [*lines, "Not run.", ""]
    lines += [f"{SLOW['clients']} clients take {SLOW['requests']} streams of {TITLES[SLOW['workload']]}. Each reads at most {SLOW['read_bytes']:,} bytes at once, "
              f"pauses for {SLOW['pause_us'] / 1000:g} ms after it and asks for a receive buffer of {SLOW['receive_buffer']:,} bytes. Every byte is compared as "
              "above. These are single runs with a watcher beside them, so they show how the server waits and compare nothing.", "",
              "| Copy | Median response ms | Longest ms | Server CPU µs/request | Peak MiB | Looks with a thread waiting for room to send | Most such threads |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in rows:
        latency, server, watched = sorted(row["measurement"]["latency_ns"]), row["server"], row["watched"]
        # These untimed observations can take less than one tick of server CPU.
        ticks = measured_usage(server["after"]["ticks"] - server["before"]["ticks"])
        cpu_us = None if ticks is None else 1e6 * ticks / ticks_per_second / SLOW["requests"]
        lines.append(f"| {row['arm']} | {show(statistics.median(latency) / 1e6)} | {show(latency[-1] / 1e6)} | {show(cpu_us)} "
                     f"| {show(server['peak_rss_kib'] / 1024)} | {watched['full']} of {watched['looks']} | {watched['most']} |")
    if not all(row["watched"]["seen"] for row in rows):
        lines += ["", "This machine does not show in which call every server's threads wait, so the last two columns say nothing."]
    elif not any(row["watched"]["full"] for row in rows):
        lines += ["", "No thread was seen waiting for room to send, so these runs do not show backpressure."]
    return [*lines, ""]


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
    for name, found in report["comparison"].items():
        cell = CELLS[name]
        shape, clients = WORKLOADS[cell["workload"]], f"{cell['clients']} client{'s' if cell['clients'] > 1 else ''}"
        lines += [f"### {TITLES[cell['workload']].capitalize()}, {clients}", "",
                  f"{cell['requests']:,} requests in each sample, " + (
                      f"each a stream of {shape['units']} units of {shape['unit_bytes']:,} bytes on the wire, on a connection of its own."
                      if shape["units"] else f"{shape['batch']} on each connection."), ""]
        limited, all_samples = found["client_limited_samples"], design["repetitions"] * len(ARMS)
        lines += [f"**The load client may have limited {limited} of {all_samples} samples**, so neither rates nor latencies are compared." if limited
                  else f"No sign that the load client limited one of {all_samples} samples.", ""]
        lines += ["| Metric | " + " | ".join(CONTRASTS.values()) + " | Resolution |", "| --- |" + " ---: |" * (len(CONTRASTS) + 1)]
        for metric in METRICS:
            if metric in found["withheld"]:
                lines.append(f"| {METRICS[metric]} |" + " not compared |" * (len(CONTRASTS) + 1))
            if metric not in found["changes"]:
                continue
            changes = found["changes"][metric]
            lines.append(f"| {METRICS[metric]} | " + " | ".join(controlled.show(changes[name]) for name in CONTRASTS)
                         + f" | ±{changes['resolution_percent']:.2f}% |")
        bad = [f"{METRICS[metric]}, {CONTRASTS[name]}" for metric, changes in found["changes"].items()
               for name in (CONTRASTS if metadata["identical_builds"] else ("base_copies", "head_copies")) if missed(changes[name])]
        if bad:
            lines += ["", f"Controls whose interval misses zero, although their executables are identical: {'; '.join(bad)}."]
        if limited:
            lines += ["", "The rates and latencies below only describe these runs. They rank nothing."]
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
            lines.append(f"| {row['workload']} | {build_of(row['arm'])} | {total:,.1f} | {unit} | {most} | {row['elapsed_factor']:.1f} |")
        lines.append("")
    lines += slow_summary(report["slow_readers"], metadata["ticks_per_second"])
    machine, limits = metadata.get("processor") or {}, sorted({row["server"]["listen_queue"]["limit"] for row in report["samples"]})
    counted = {name: sum(row["kernel"]["after"][name] - row["kernel"]["before"][name] for row in report["samples"]) for name in COUNTERS}
    run = metadata["run"]
    lines += [
        "### Machine and builds", "",
        "- Run: " + ("a local trial, which is no evidence of a hosted run." if run["id"] == LOCAL else f"`{run['id']}`, attempt `{run['attempt']}`."),
        f"- Harness commit `{metadata['harness_commit']}`, Rattle commit `{metadata['rattle_commit']}`.",
        f"- Processor: {machine.get('model') or 'unknown'}, {len(metadata['cpu_affinity'])} CPUs for this run.",
        f"- Accept queue of the listener, as the kernel reports it: {', '.join(map(str, limits))} connections. The clients open at most {max(cell['clients'] for cell in CELLS.values())} at a time.",
        f"- The kernel counted over all samples: {', '.join(f'{name} {value}' for name, value in counted.items())}.",
        *(f"- {name}: `{metadata['binaries'][name]['sha256']}`, {metadata['binaries'][name]['bytes']:,} bytes" for name in ("client", *ARMS)),
        *(f"- Build {arm}: {stream_build.sentence(metadata['builds'][arm])}" for arm in ARMS),
        *(f"- {name}: `{value}`" for name, value in metadata.get("provenance", {}).items()), "",
        "### How to read this", "",
        f"- Each interval is a 95% interval over {design['repetitions']} repetitions on one runner. It describes the spread within this run and says "
        "nothing about other runs or processors. About one in twenty misses zero by chance, even between identical executables.",
        "- **Resolution** is half the width of the A/B interval. A real change smaller than that would likely not be noticed.",
        f"- Rates and latencies of a cell are withheld if in one of its samples the client used more CPU time than the server, or if clients that could fill all "
        f"CPUs left more than {1 - BUSY:.0%} of them idle. That is a reason for care and no proof that the client was the limit: a server that does one thing after "
        "another, or waits for its sockets, leaves CPUs idle too. A single client cannot fill them, so its results are those of a server without other work.",
        "- Client and server share all CPUs over loopback. A change of the server's cost therefore moves rates and latencies by less than its own size.",
        "- Fang ends the connection after a stream. Every stream result therefore includes opening and ending one.",
        "- Latency is that of a whole response. For a stream, that is its whole TCP connection, from the dial to the end of the input, and so P99 is not the "
        "latency of an event. When single units arrive is not measured, because one read returns many of them.",
        "- Server CPU per unit is that of a whole stream divided by its units, with the head and the connection.",
        "- A unit counts as submitted when the writer returned success, and as received when the client compared its bytes. Every sample above has as many "
        "of both as the workload offers.",
        f"- P99.9 needs {BEYOND} observations beyond it. One sample of streams is too small for that, so the table shows it over all samples of a build, "
        "without an interval.",
        "- Within a workload and number of clients the order is balanced and shuffled from the recorded seed. The order of these is only shuffled.",
        "", f"Seed `{design['seed']}`. `results.json` holds every raw latency, and `stream_pair.py replay` computes everything here again from it and from the other files of `hashes.txt`."]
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


def kept_files(directory):
    """Every file of a run's directory but the list of hashes and the log that is still being written, by name."""
    found = sorted(path.name for path in directory.iterdir() if path.name not in UNLISTED)
    if any((directory / name).is_symlink() or not (directory / name).is_file() for name in found):
        raise ValueError("the results hold something that is not a plain file")
    return found


def check_files(report, directory):
    """The files are those that this run leaves and no other: the builds', a log for each server and the tables of the traces."""
    traced = report["tracing"]["available"]
    names = {"results.json", "summary.md", "progress.jsonl", "provenance.txt", *map(stream_build.record_name, ARMS), *map(stream_build.witness_name, ARMS),
             *(f"{row['logs']}.stderr.log" for row in report["samples"]), *(f"slow-{arm}.stderr.log" for arm in SLOW_ARMS)}
    if traced:
        for workload in TRACE["requests"]:
            for arm in TRACE_ARMS:
                for run, (_, with_table) in TRACE_RUNS.items():
                    table = Path(trace_file(workload, arm, run))
                    names |= {table.with_suffix(".stderr.log").name} | ({table.name} if with_table else set())
    # A tracer that doesn't work may leave a table of its attempt.
    allowed = (set() if traced else {PROBE}) | (set(BUILD_LOGS) if report["metadata"]["run"]["id"] == LOCAL else set())
    names |= {*((PROBE,) if traced else ()), *BUILD_LOGS} - allowed
    found = set(kept_files(directory))
    if not names <= found <= names | allowed:
        raise ValueError(f"these files are missing: {sorted(names - found)[:5]}, and these belong to no run: {sorted(found - names - allowed)[:5]}")


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def publish(report, output):
    (output / "results.json").write_text(json.dumps(report) + "\n")
    (output / "summary.md").write_text(summary(report))
    (output / "hashes.txt").write_text("".join(f"{sha256(output / name)}  {name}\n" for name in kept_files(output)))


def check_hashes(directory):
    """Every file has its recorded hash, each is named once, and none is missing or without one."""
    recorded = {}
    for line in (directory / "hashes.txt").read_text().splitlines():
        found = re.fullmatch(r"([0-9a-f]{64})  ([\w.-]+)", line)
        if not found or found[2] in recorded:
            raise ValueError(f"hashes.txt has a malformed or repeated line: {line!r}")
        recorded[found[2]] = found[1]
    if sorted(recorded) != kept_files(directory):
        raise ValueError(f"hashes.txt does not name exactly the files of the run: {sorted(set(recorded) ^ set(kept_files(directory)))[:5]}")
    for name, digest in recorded.items():
        if sha256(directory / name) != digest:
            raise ValueError(f"{name} does not have its recorded hash")


def token(report):
    """What ties a sample to its run."""
    run = report["metadata"]["run"]
    return f"{run['id']}/{run['attempt']}/{report['settings']['seed']}"


def records(report):
    """Every record of a client in the report, with a name: warm-ups, measurements, slow readers and traces."""
    for row in report["samples"]:
        for phase in ("warm_up", "measurement"):
            yield f"{row['logs']} {phase}", row[phase]
    for row in report["slow_readers"]:
        yield f"slow readers of {row['arm']}", row["measurement"]
    for result in report["tracing"].get("results", ()):
        for name, row in result["runs"].items():
            yield f"trace {result['workload']} {result['arm']} {name}", row["measurement"]


def only_once(found):
    """Two phases never take the same nanoseconds, request for request. One that seems to is a copy."""
    seen = {}
    for name, record in found:
        first = seen.setdefault(digest_of(record), name)
        if first != name:
            raise ValueError(f"{name} is a copy: {first} has the same latencies")


def measure(report, output, fresh, sampler=sample, tracer=trace, clock=time.monotonic, slow=slow_readers):
    """Run the whole schedule. The first invalid sample ends the run, because the rest could not be balanced."""
    metadata, design = report["metadata"], report["settings"]

    def fail(reason):
        report.update(status="failed", reason=reason, comparison=None)
        publish(report, output)
        print(reason, file=sys.stderr)
        return 1

    begin, repetition, binaries = clock(), 0, None
    for sequence, (number, name, arm) in enumerate(schedule(design["repetitions"], design["seed"]), 1):
        if number != repetition:
            try:
                repetition, binaries = number, fresh()
            except (OSError, ValueError) as error:
                return fail(f"repetition {number}: {error}")
        logs, cell = f"{name}-{number:02}-{arm}", CELLS[name]
        row = dict(run=token(report), sequence=sequence, repetition=number, cell=name, arm=arm, logs=logs, started_seconds=clock() - begin)
        row.update(sampler(binaries, arm, cell["workload"], output / f"{logs}.stderr.log",
                           dict(warm_up=cell["warm_up"], measurement=cell["requests"]), cell["clients"]))
        row["finished_seconds"] = clock() - begin
        report["samples"].append(row)
        # Append each sample. Rewriting the growing report would lengthen the pause before every next one.
        with (output / "progress.jsonl").open("a") as stream:
            print(json.dumps(row), file=stream)
        try:
            check_sample(row, metadata)
        except (KeyError, TypeError, ValueError) as error:
            return fail(f"{logs}: {error if type(error) is ValueError else repr(error)}")
        row["metrics"] = metrics(row, len(metadata["cpu_affinity"]), metadata["ticks_per_second"])
    report["comparison"] = compare(report["samples"], design["repetitions"])
    for what, name, extra in (("slow readers", "slow_readers", lambda: slow(binaries, output, token(report))),
                              ("system calls", "tracing", lambda: tracer(binaries, output, metadata, token(report)))):
        try:
            report[name] = extra()
            if name == "slow_readers":
                check_slow(report[name], metadata, token(report))
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
            return fail(f"{what}: {error if type(error) is ValueError else repr(error)}")
    try:
        only_once(records(report))
    except ValueError as error:
        return fail(str(error))
    report["status"] = "passed"
    publish(report, output)
    return 0


def recompute(report, directory):
    """Check a saved run again from its raw samples. Whatever the file derives from them must agree."""
    if report["schema_version"] != SCHEMA:
        raise ValueError("another report format. Use the harness that wrote it")
    if (report["status"], report["reason"]) != ("passed", None):
        raise ValueError("the run did not pass")
    metadata, design = report["metadata"], report["settings"]
    if design["repetitions"] not in REPETITIONS or not agrees(design, json.loads(json.dumps(settings(design["repetitions"], design["seed"])))):
        raise ValueError("the run has another design than this harness")
    check_machine(metadata)
    check_identity(metadata)
    check_images(metadata["binaries"])
    if metadata["identical_builds"] is not same_builds(metadata["binaries"]):
        raise ValueError("the run says wrongly whether its builds are identical")
    rows, finished = [], 0
    planned = list(schedule(design["repetitions"], design["seed"]))
    if [(row["repetition"], row["cell"], row["arm"]) for row in report["samples"]] != planned:
        raise ValueError("the samples are not the whole schedule in its order")
    for sequence, saved in enumerate(report["samples"], 1):
        row = {name: value for name, value in saved.items() if name != "metrics"}
        try:
            check_sample(row, metadata)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{row['logs']}: {error}") from None
        if row["run"] != token(report):
            raise ValueError(f"{row['logs']} is a sample of another run: {row['run']}")
        if row["sequence"] != sequence or row["logs"] != f"{row['cell']}-{row['repetition']:02}-{row['arm']}" or not finished <= row["started_seconds"] < row["finished_seconds"] < math.inf:
            raise ValueError(f"{row['logs']}: the recorded times are not in the order of the samples")
        finished = row["finished_seconds"]
        row["metrics"] = metrics(row, len(metadata["cpu_affinity"]), metadata["ticks_per_second"])
        if not agrees(saved["metrics"], row["metrics"]):
            raise ValueError(f"{row['logs']}: the saved metrics do not follow from the sample")
        rows.append(row)
    only_once(records(report))
    comparison = compare(rows, design["repetitions"])
    if not agrees(report["comparison"], comparison) or not same_directions(report["comparison"], comparison):
        raise ValueError("the saved comparison does not follow from the samples")
    progress = [json.loads(line) for line in (directory / "progress.jsonl").read_text().splitlines()]
    if progress != [{name: value for name, value in row.items() if name != "metrics"} for row in report["samples"]]:
        raise ValueError("progress.jsonl does not hold the samples of the report")
    check_slow(report["slow_readers"], metadata, token(report))
    check_trace(report["tracing"], metadata, directory, token(report))
    stream_build.check_records(metadata["builds"], metadata)
    for arm in ARMS:
        if json.loads((directory / stream_build.record_name(arm)).read_text()) != metadata["builds"][arm]:
            raise ValueError(f"the evidence of the build {arm} is not that of the report")
        stream_build.check_witness(metadata["builds"][arm], directory)
    if h2_pair.provenance((directory / "provenance.txt").read_text()) != metadata["provenance"]:
        raise ValueError("provenance.txt is not that of the report")
    return comparison


def check_images(images):
    if set(images) != {"client", *ARMS}:
        raise ValueError("the executables are not the client and the four builds")
    for name, image in images.items():
        if set(image) != {"bytes", "sha256"} or not whole(image["bytes"], 1) or not re.fullmatch(r"[0-9a-f]{64}", str(image["sha256"])):
            raise ValueError(f"{name} has no size and SHA-256: {image}")


def check_identity(metadata):
    """Which run, which commits and which tools. The harness that replays must be the one that measured."""
    run, revisions = metadata["run"], metadata["revisions"]
    for name, value in (("base", revisions["base"]), ("head", revisions["head"]), ("harness", metadata["harness_commit"]), ("Rattle", metadata["rattle_commit"])):
        if not re.fullmatch(r"[0-9a-f]{40}", str(value)):
            raise ValueError(f"the {name} commit is {value!r}")
    if revisions["base"] == revisions["head"]:
        raise ValueError("base and head must differ")
    if not (run == dict(id=LOCAL, attempt=LOCAL) or all(re.fullmatch(r"[1-9]\d*", str(run[name])) for name in ("id", "attempt"))):
        raise ValueError(f"the run is {run!r}")
    known = metadata["provenance"]
    if set(known) != {"pair source", "bazel", "go"} or known["pair source"] not in (*PAIR_SOURCES, *((LOCAL,) if run["id"] == LOCAL else ())):
        raise ValueError(f"the provenance is {known}")
    for name, wanted in pinned_tools().items():
        if known[name] != wanted:
            raise ValueError(f"the version of {name} is {known[name]!r} and not the pinned {wanted!r}")
    for group, names in (("harness", HARNESS), ("fixture", FIXTURE)):
        if metadata[group] != digests(names):
            raise ValueError(f"the {group} that measured is not the one that replays: {metadata[group]}")


def pinned_tools():
    """The versions that this harness pins, in the words of the tools."""
    go = re.search(r"(?m)^go (\S+)$", (HERE.parent / "gin/go.mod").read_text())
    return dict(bazel=f"bazel {(HERE.parent / '.bazelversion').read_text().strip()}", go=f"go{go[1]}")


def replay(directory):
    """Check the hashes of a saved run and compute it again."""
    check_hashes(directory)
    report = json.loads((directory / "results.json").read_text())
    try:
        recompute(report, directory)
        check_files(report, directory)
        if summary(report) != (directory / "summary.md").read_text():
            raise ValueError("the saved summary does not follow from the results")
    except (KeyError, TypeError, AttributeError, ArithmeticError, IndexError, Failure) as error:
        raise ValueError(f"not a report of this harness: {error!r}") from error
    return report


def gate(directory, run, attempt, base, head, rattle, servers):
    """Accept one hosted A/A run: the one that the caller names, with four equal servers that have the hashes that the caller
    names. Everything that `replay` requires holds as well."""
    report = replay(directory)
    metadata = report["metadata"]
    if metadata["run"]["id"] == LOCAL:
        raise ValueError("a local trial is no hosted run")
    for what, wanted, found in (
            ("run", dict(id=run, attempt=attempt), metadata["run"]), ("commits", dict(base=base, head=head), metadata["revisions"]),
            ("compiler", rattle, metadata["rattle_commit"]), ("servers", dict(zip(ARMS, servers, strict=True)), {arm: metadata["binaries"][arm]["sha256"] for arm in ARMS})):
        if wanted != found:
            raise ValueError(f"the {what} are {found} and not {wanted}")
    if len({(image["bytes"], image["sha256"]) for name, image in metadata["binaries"].items() if name in ARMS}) != 1:
        raise ValueError("base and head are different executables, so this is no A/A run")
    return report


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
    measured.add_argument("--rattle-commit", type=revision, required=True)
    commands.add_parser("replay", help="compute a saved run again from its raw samples").add_argument("directory", type=Path)
    gated = commands.add_parser("gate", help="the same for one named hosted A/A run with four equal servers")
    gated.add_argument("directory", type=Path)
    for name in ("--run-id", "--run-attempt"):
        gated.add_argument(name, required=True)
    for name in ("--base", "--head", "--rattle-commit"):
        gated.add_argument(name, type=revision, required=True)
    gated.add_argument("--servers", nargs=len(ARMS), required=True, metavar="SHA256", help=f"of {', '.join(ARMS)}")
    args = parser.parse_args(arguments)
    try:
        if args.command != "measure":
            report = replay(args.directory) if args.command == "replay" else gate(
                args.directory, args.run_id, args.run_attempt, args.base, args.head, args.rattle_commit, args.servers)
            print(f"{len(report['samples'])} samples agree with every metric, the comparison and the summary."
                  + (" Base and head are the same executable." if report["metadata"]["identical_builds"] else ""))
            if args.command == "gate":
                print(json.dumps(dict(accepted="A/A", results_sha256=sha256(args.directory / "results.json"), servers=dict(zip(ARMS, args.servers)),
                                      server_bytes=report["metadata"]["binaries"]["base-1"]["bytes"], **report["metadata"]["run"], **report["metadata"]["revisions"])))
            return 0
        if args.base == args.head:
            raise ValueError("base and head must differ")
        seed = args.seed or secrets.token_hex(8)
        if not re.fullmatch(r"[0-9a-f]{16}", seed):
            raise ValueError("the seed must be 16 hexadecimal digits")
        # The workflow has put the evidence of the builds here before.
        known = h2_pair.provenance((args.output / "provenance.txt").read_text())
        builds = {arm: json.loads((args.output / stream_build.record_name(arm)).read_text()) for arm in ARMS}
        if (args.output / "results.json").exists() or (args.output / "progress.jsonl").exists():
            raise ValueError(f"{args.output} already holds a run")
        for arm in ARMS:
            stream_build.check_witness(builds[arm], args.output)
        originals = {name: args.bin_dir.resolve() / name for name in ("client", *ARMS)}
        images = controlled.run.binary_identity(originals)
        identical = same_builds(images)
        metadata = dict(
            run=dict(id=os.getenv("GITHUB_RUN_ID", LOCAL), attempt=os.getenv("GITHUB_RUN_ATTEMPT", LOCAL)),
            revisions=dict(base=args.base, head=args.head), provenance=known, builds=builds, binaries=images, identical_builds=identical,
            harness=digests(HARNESS), fixture=digests(FIXTURE), harness_commit=os.getenv("GITHUB_SHA"), rattle_commit=args.rattle_commit,
            runner_image=os.getenv("ImageVersion"))
        # Reject inconsistent build evidence before collecting host-dependent measurements.
        check_identity(metadata)
        check_images(images)
        stream_build.check_records(builds, metadata)
        cpus = sorted(os.sched_getaffinity(0))
        metadata.update(
            python_version=platform.python_version(), uname=platform.uname()._asdict(), processor=h2_pair.processor(Path("/proc/cpuinfo").read_text()),
            topology=controlled.topology(cpus), cpu_affinity=cpus, kernel_limits=h2_pair.kernel_limits(), ticks_per_second=os.sysconf("SC_CLK_TCK"))
        check_machine(metadata)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, Failure) as error:
        parser.error(str(error))
    report = dict(schema_version=SCHEMA, status="incomplete", reason=None, metadata=metadata,
                  settings=settings(args.repetitions, seed), samples=[], comparison=None, tracing=None, slow_readers=None)
    copies = args.bin_dir.resolve() / "copies"
    copies.mkdir(exist_ok=True)
    return measure(report, args.output, lambda: renew(originals, copies, images), sampler, tracer)


if __name__ == "__main__":
    sys.exit(main())
