"""Paced cleartext HTTP/2 diagnostics using the matched comparison's raw client.

Every wave has an absolute deadline. Record lateness even if the previous
exchange delays a send. No replacement observations or throughput ranking.
"""

import contextlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h2_pair as h


SECOND = 1_000_000_000
LANES = h.THREADS


@dataclass(frozen=True)
class Case:
    name: str
    waves: int
    hz: int
    batch: int = 1
    idle: int = 0
    closing: int = 0
    persistent: bool = False
    blocked: bool = False
    late_bytes: int = 0
    hold_ms: int = 0
    early_release: bool = False

    @property
    def per_wave(self):
        return self.closing or LANES * self.batch

    @property
    def period(self):
        return SECOND // self.hz

    def check(self):
        if self.waves < 1 or self.hz < 1 or self.hz > SECOND:
            raise ValueError("invalid schedule")
        if not 0 <= self.closing <= h.SLOTS or not 0 <= self.idle <= h.SLOTS - LANES:
            raise ValueError("invalid occupancy")
        if self.closing:
            if self.idle or self.persistent or self.blocked or self.batch != 1 or not 0 <= self.hold_ms <= 50:
                raise ValueError("invalid close controls")
            if not 0 <= self.late_bytes <= 32768:
                raise ValueError("invalid drain size")
            if self.early_release and (not self.hold_ms or self.late_bytes):
                raise ValueError("early release requires a quiet hold")
            return
        if self.late_bytes or self.hold_ms or self.early_release or self.batch not in (1, 8):
            raise ValueError("invalid stream controls")
        if self.persistent:
            if self.waves * self.batch > 1024 or self.batch * self.hz > 48:
                raise ValueError("persistent schedule has insufficient headroom")
        elif self.waves % (h.STREAMS // self.batch):
            raise ValueError("incomplete connection")


def require(condition, message):
    if not condition:
        raise h.Failure(message)


def wait_until(due):
    remaining = due - time.monotonic_ns()
    if remaining > 0:
        time.sleep(remaining / SECOND)
    return time.monotonic_ns()


def block_window(client):
    client.sock.sendall(h.frame(h.SETTINGS, 0, 0, struct.pack(">HI", 4, 0)))
    require(client.frame() == (h.SETTINGS, h.ACK, 0, b""), "missing window SETTINGS acknowledgement")


def unblock(client, streams):
    """Require every header before releasing exactly two octets per stream."""
    pending = set(streams)
    while pending:
        kind, flags, stream, payload = client.frame()
        require(kind == h.HEADERS and flags == h.END_HEADERS and stream in pending and h.status_of(payload) == b"200",
                "expected one nonterminal 200 header per blocked stream")
        pending.remove(stream)
    client.sock.sendall(b"".join(h.frame(h.WINDOW_UPDATE, 0, stream, struct.pack(">I", 2)) for stream in streams))
    bodies = {stream: b"" for stream in streams}
    while bodies:
        kind, flags, stream, payload = client.frame()
        require(kind == h.DATA and stream in bodies and flags in (0, h.END_STREAM), "unexpected response after credit")
        bodies[stream] += payload
        require(len(bodies[stream]) <= 2, "body exceeds credit")
        if flags == h.END_STREAM:
            require(bodies.pop(stream) == b"ok", "wrong body")
            yield stream


def run_streams(case, load, origin, data, cpus):
    # The barrier records actual occupancy with all four connections established.
    # Connection rotation and that observation remain in elapsed time and CPU.
    def observe():
        observed = load.settle(case.idle + LANES)
        data["occupied"].append(observed)
        require(observed == case.idle + LANES, f"expected {case.idle + LANES} sockets, saw {observed}")

    ready = threading.Barrier(LANES, action=observe, timeout=h.TIMEOUT)
    length = case.waves if case.persistent else h.STREAMS // case.batch
    batches = []
    for i in range(length):
        ids = range(1 + i * 2 * case.batch, 1 + (i + 1) * 2 * case.batch, 2)
        batches.append((ids, b"".join(h.frame(h.HEADERS, h.END_STREAM | h.END_HEADERS, sid, h.HEALTH) for sid in ids)))

    def lane(index):
        require(os.sched_getaffinity(0) == cpus, "wrong worker CPU placement")
        for first in range(0, case.waves, length):
            opened = time.monotonic_ns()
            with h.Client(load.port) as client:
                if case.blocked:
                    block_window(client)
                established = time.monotonic_ns()
                ready.wait()
                earliest = 0
                for i, (ids, request) in enumerate(batches):
                    due = origin + (first + i) * case.period
                    start = wait_until(max(due, earliest))
                    client.sock.sendall(request)
                    replies = unblock(client, ids) if case.blocked else client.responses(ids)
                    for sid in replies:
                        end = time.monotonic_ns()
                        data["streams"].append([index, first, sid, due - origin, start - origin, end - origin])
                    if case.persistent:
                        # Never catch up after a stall by spending the stream
                        # allowance twice. Pace from the last completed batch.
                        earliest = time.monotonic_ns() + case.batch * SECOND // 56
                client.finish()
                data["connections"].append([index, first, opened - origin, established - origin, time.monotonic_ns() - origin])

    with ThreadPoolExecutor(max_workers=LANES) as pool:
        tasks = [pool.submit(lane, i) for i in range(LANES)]
        for task in tasks:
            task.result()


def run_closes(case, load, origin, data):
    """A fixed-rate offer of cohorts. Each cohort includes its own probe."""
    extra = bytes(case.late_bytes)
    for i in range(case.waves):
        due = origin + i * case.period
        start = wait_until(due)
        with contextlib.ExitStack() as stack:
            clients = [stack.enter_context(h.Client(load.port)) for _ in range(case.closing)]
            starts = [client.offend() for client in clients]
            for client, (sent, error) in zip(clients, starts):
                client.read_end()
                data["ends"].append([i, sent - origin, client.goaway_ns, client.ended_ns, error, client.goaway, client.ending])
                require(not error and client.goaway == h.PROTOCOL_ERROR and client.ending == "eof", "unexpected close outcome")
            ended = time.monotonic_ns()
            if case.early_release:
                clients[0].close()
            if extra:
                for client in clients:
                    client.sock.sendall(extra)
            if case.hold_ms:
                wait_until(ended + case.hold_ms * 1_000_000)
            occupied = load.occupied()
            data["occupied"].append(occupied)
            expected = case.closing - int(case.early_release)
            require(occupied == expected, f"expected {expected} closing sockets, saw {occupied}")
            probe = time.monotonic_ns()
            with h.Client(load.port) as client:
                connected = time.monotonic_ns()
                client.get()
                response = time.monotonic_ns()
                client.finish()
            data["cohorts"].append([t - origin for t in (due, start, starts[0][0], ended, probe, connected, response)])
        require(load.settle(0) == 0, "previous cohort still present")


def observed_affinity(pid, expected):
    masks = [sorted(os.sched_getaffinity(int(p.name))) for p in Path(f"/proc/{pid}/task").iterdir()]
    require(masks and all(set(mask) == expected for mask in masks), "server thread affinity mismatch")
    return masks


def counters(pid):
    # Linux MAKE_PROCESS_CPUCLOCK(pid, CPUCLOCK_SCHED) measures the entire
    # process, including worker threads. Keep /proc ticks for a separate check.
    clock_id = (~pid << 3) | 2
    return dict(ticks=h.cpu_ticks(Path(f"/proc/{pid}/stat").read_text()),
                server_ns=time.clock_gettime_ns(clock_id), client_ns=time.process_time_ns(), wall_ns=time.monotonic_ns())


def exercise(pid, port, case, data, cpus):
    load = h.Load(port, sockets=lambda: h.open_sockets(pid))
    require(load.listeners == 1, "expected only the listener before the sample")
    with contextlib.ExitStack() as stack:
        held = [stack.enter_context(h.Client(port)) for _ in range(case.idle)]
        data["idle_before"] = load.occupied()
        require(data["idle_before"] == case.idle, "initial idle count mismatch")
        before = counters(pid)
        origin = before["wall_ns"] + 5_000_000
        data.update(before=before, origin_ns=origin, occupied=[], streams=[], connections=[], ends=[], cohorts=[])
        if case.closing:
            run_closes(case, load, origin, data)
        else:
            run_streams(case, load, origin, data, cpus)
        data["idle_after"] = load.settle(case.idle)
        finish = time.monotonic_ns()
        # Include the last offer interval. Do not truncate an overrun.
        wait_until(origin + case.waves * case.period)
        after = counters(pid)
        data.update(after=after, finish_ns=finish)
        require(data["idle_after"] == case.idle and all(c.silent() for c in held), "lost idle connection")
    require(load.settle(0) == 0, "server sockets remain after workload")
    data["interval"] = {key: after[key] - before[key] for key in before}


def distribution(values):
    return dict(count=len(values), maximum=max(values),
                **{f"p{pct}": h.percentile(values, pct) for pct in h.PERCENTILES})


def summarize(case, data):
    totals = data["interval"]
    wall = totals["wall_ns"]
    seconds = wall / SECOND
    expected = case.waves * case.per_wave
    completed = len(data["ends"] if case.closing else data["streams"])
    require(expected == completed, f"completed {completed} of {expected}")
    if case.closing:
        cohorts = data["cohorts"]
        require(len(cohorts) == case.waves, "missing probe")
        lag = [start - due for due, start, *_ in cohorts]
        series = dict(
            setup=[row[3] - row[2] for row in cohorts],
            to_probe=[row[4] - row[2] for row in cohorts],
            probe=[row[6] - row[4] for row in cohorts],
            connect=[row[5] - row[4] for row in cohorts],
            request=[row[6] - row[5] for row in cohorts],
            scheduled=[row[6] - row[0] for row in cohorts],
            goaway=[r[2] - data["origin_ns"] - r[1] for r in data["ends"]],
            eof=[r[3] - data["origin_ns"] - r[1] for r in data["ends"]])
    else:
        length = case.waves if case.persistent else h.STREAMS // case.batch
        require(len(data["connections"]) == LANES * case.waves // length, "missing stream connection")
        launches = {}
        for lane, first, sid, due, sent, end in data["streams"]:
            wave = first + (sid // 2) // case.batch
            require(due == wave * case.period and due <= sent <= end, "invalid stream schedule")
            launches[lane, wave] = sent - due
        require(len(launches) == LANES * case.waves, "missing launch")
        lag = list(launches.values())
        series = dict(stream=[r[5] - r[4] for r in data["streams"]],
                      scheduled=[r[5] - r[3] for r in data["streams"]],
                      connect=[r[3] - r[2] for r in data["connections"]],
                      lifecycle=[r[4] - r[2] for r in data["connections"]])
    client = totals["client_ns"] / wall
    missed = sum(delay >= case.period for delay in lag)
    # Keep the generic single-interpreter CPU limit. Separately mark cases
    # where a full period slips or the offered window overruns materially.
    overrun = max(0, data["finish_ns"] - data["origin_ns"] - case.waves * case.period)
    limited = client > h.SATURATED or missed > 0.01 * len(lag) or overrun > 0.01 * case.waves * case.period
    return dict(expected=expected, completed=completed, requested_ops_s=case.hz * case.per_wave,
                completed_ops_s=completed / seconds, client_cores=client, server_cores=totals["server_ns"] / wall,
                server_us=totals["server_ns"] / completed / 1000, client_us=totals["client_ns"] / completed / 1000,
                missed=missed, launches=len(lag), overrun_ns=overrun, client_saturated=client > h.SATURATED,
                limited=limited, latency_ns={key: distribution(values) for key, values in dict(lag=lag, **series).items()})


def placements(cpus):
    require(len(cpus) == 4, "need exactly four allowed logical CPUs")
    groups = {}
    for cpu in sorted(cpus):
        topology = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        identity = tuple((topology / name).read_text().strip() for name in ("physical_package_id", "core_id"))
        groups.setdefault(identity, []).append(cpu)
    ordered = [cpu for group in groups.values() for cpu in group]
    require(len(groups) in (2, 4) and all(len(group) == 4 // len(groups) for group in groups.values()),
            "cannot separate two pairs of cores")
    return {"shared": (cpus, cpus), "split": (set(ordered[:2]), set(ordered[2:]))}


def sample(binary, case, placement, log):
    case.check()
    original = os.sched_getaffinity(0)
    server_cpus, client_cpus = placements(original)[placement]
    data = dict(case=asdict(case), placement=placement, server_cpus=sorted(server_cpus),
                client_cpus=sorted(client_cpus), errors=[])
    before = h.kernel_counters()
    try:
        os.sched_setaffinity(0, server_cpus)
        with log.open("wb") as stderr, subprocess.Popen(
                [binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, bufsize=0) as server:
            try:
                os.sched_setaffinity(0, client_cpus)
                require(os.sched_getaffinity(0) == client_cpus, "wrong client affinity")
                port = h.ready(server)
                data["port"] = port
                data["queue"] = h.observed_queue(port)
                require(data["queue"]["limit"] is not None, "listener backlog unavailable")
                data["affinity_before"] = observed_affinity(server.pid, server_cpus)
                exercise(server.pid, port, case, data, client_cpus)
                data["affinity_after"] = observed_affinity(server.pid, server_cpus)
                data.update(h.memory_kib(Path(f"/proc/{server.pid}/status").read_text()))
                data["queue_after"] = h.observed_queue(port)
                require(data["queue_after"] == data["queue"], "listener queue changed")
                data["metrics"] = summarize(case, data)
            finally:
                data["alive"] = server.poll() is None
                try:
                    output, _ = server.communicate(b"\n", timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.communicate()
                    raise
                data["exit"] = server.returncode
                if output:
                    log.with_suffix(".profile").write_bytes(output)
                require(data["alive"] and server.returncode == 0, "server did not stop normally")
    except Exception as error:
        data["errors"].append([h.kind_of(error), str(error)])
    finally:
        os.sched_setaffinity(0, original)
        data["kernel"] = h.kernel_change(before, h.kernel_counters())
    return data


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(plan, binaries, directory):
    directory.mkdir()
    meta = dict(binaries={arm: sha256(path) for arm, path in binaries.items()},
                client=h.digests((*h.HARNESS, "h2_paced.py", *h.FIXTURE)),
                processor=h.processor(Path("/proc/cpuinfo").read_text()), python=sys.version,
                interpreter=sha256(sys.executable), ticks=os.sysconf("SC_CLK_TCK"), limits=h.kernel_limits(),
                affinity=sorted(os.sched_getaffinity(0)), server=h.SERVER_LIMITS,
                plan=[[rep, placement, arm, asdict(case)] for rep, placement, arm, case in plan])
    (directory / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n")
    with (directory / "samples.jsonl").open("x") as stream:
        for i, (rep, placement, arm, case) in enumerate(plan):
            binary = binaries[arm]
            require(sha256(binary) == meta["binaries"][arm], "binary changed")
            row = sample(binary, case, placement, directory / f"{i}.stderr")
            row.update(sequence=i, repetition=rep, arm=arm)
            print(json.dumps(row, separators=(",", ":")), file=stream, flush=True)
            print(i, rep, placement, arm, case.name, case.hz, row["errors"] or
                  {k: round(v, 4) for k, v in row["metrics"].items() if k != "latency_ns"}, flush=True)
            require(not row["errors"], f"invalid sample {i}")


def calibration():
    """One ordinary binary. Rate ladder and the high-occupancy and credit controls."""
    cases = [Case("warm", 32, 200)]
    for hz in (100, 200, 400, 800):
        cases.extend([Case("sequential", 256, hz), Case("multiplexed", 128, hz // 2, batch=8),
                      Case("closing", 24, hz // 20, closing=64)])
    cases.extend([Case("idle32", 256, 100, idle=32), Case("idle60", 256, 100, idle=60),
                  Case("persistent", 12, 5, batch=8, persistent=True), Case("credit", 96, 50, batch=8, blocked=True),
                  Case("partial", 24, 5, closing=32), Case("one-free", 24, 5, closing=63)])
    for rep in (1, 2):
        for i, case in enumerate(cases):
            order = ("shared", "split") if (i + rep) % 2 else ("split", "shared")
            for placement in order:
                yield rep, placement, "ordinary", case


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    run(list(calibration()), {"ordinary": args.binary.resolve()}, args.directory)
