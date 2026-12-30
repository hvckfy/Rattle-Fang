"""Paced cleartext HTTP/2 diagnostics using the matched comparison's raw client.

Every wave has an absolute deadline. Record lateness even if the previous
exchange delays a send. No replacement observations or throughput ranking.
"""

import contextlib
import functools
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import struct
import subprocess
import sys
import threading
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h2_pair as h
from controlled import SQUARE


SECOND = 1_000_000_000
LANES = h.THREADS
LIFETIME = h.SERVER_LIMITS["lifetime_streams"]
# The percentiles of the comparison and P99.9, each with at least ten observations beyond it.
PERCENTILES = {**h.PERCENTILES, 99.9: 10000}
UNAVAILABLE, ABSENT = "unavailable", "absent"
SALT = os.urandom(32)
LIMITS = ("cpu.max", "cpuset.cpus.effective", "cpuset.cpus.partition", "cgroup.type", "cgroup.controllers")
THROTTLE = ("nr_periods", "nr_throttled", "throttled_usec")
# Everything that a sample of open connections has, and nothing else.
FIELDS = frozenset(("sequence repetition placement arm case errors alive exit port process clocks server_cpus client_cpus affinity_before affinity_after queue queue_after "
                    "occupied idle_before idle_after streams connections ends cohorts host before after interval origin_ns finish_ns peak_rss_kib end_rss_kib "
                    "kernel kernel_counters metrics").split())
# What the record may say about a run and its host: a value of one of these forms, or that it is unavailable.
RUN = {"GITHUB_RUN_ID": "[1-9][0-9]{0,19}", "GITHUB_RUN_ATTEMPT": "[1-9][0-9]{0,5}", "GITHUB_SHA": "[0-9a-f]{40}", "RUNNER_NAME": "GitHub Actions [0-9]{1,12}",
       "RUNNER_ENVIRONMENT": "github-hosted|self-hosted", "ImageOS": "[a-z]{1,12}[0-9]{1,4}", "ImageVersion": "[0-9]{1,8}([.][0-9]{1,8}){1,3}"}
MACHINE = {"vendor_id": "GenuineIntel|AuthenticAMD", "cpu family": "[0-9]{1,5}", "model": "[0-9]{1,5}", "stepping": "[0-9]{1,5}", "microcode": "0x[0-9a-f]{1,8}",
           "model name": r"AMD EPYC( [A-Z0-9]{4,8}( [0-9]{1,3}-Core)?|-(Rome|Milan|Genoa|Turin))( Processor)?|DO-(Regular|Premium-(AMD|Intel))"
                         r"|Intel\(R\) Xeon\(R\)( CPU)?( Platinum| Gold| Silver| Bronze)? [A-Z0-9-]{4,12}( v[0-9])?( CPU)?( @ [0-9][.][0-9]{2}GHz)?"}
KERNEL = (
    r"[0-9]{1,3}([.][0-9]{1,5}){1,2}((-[0-9]{1,5}){0,2}(-(generic|azure|aws|gcp|kvm|amd64))?|\+deb[1-9][0-9]{0,2}-amd64)",
    r"#[0-9]{1,6}(~[0-9.]{1,12})?(-Ubuntu)? SMP( PREEMPT_DYNAMIC)? [A-Z][a-z]{2} [A-Z][a-z]{2} [ 0-9][0-9] [0-9:]{8} UTC [0-9]{4}",
)
PYTHON = "[0-9]{1,3}([.][0-9]{1,3}){2}((a|b|rc)[0-9]{1,3})?"
CPUS = "(0|[1-9][0-9]{0,4})(-[1-9][0-9]{0,4})?(,[1-9][0-9]{0,4}(-[1-9][0-9]{0,4})?)*"
QUOTA = "(max|[1-9][0-9]{0,17}) [1-9][0-9]{0,17}"
CONTROLLER = "(cpuset|cpu|io|memory|hugetlb|pids|rdma|misc|dmem|perf_event|debug)"
GROUP = {"cgroup.type": "domain( threaded| invalid)?|threaded", "cpuset.cpus.partition": "member|(root|isolated)( invalid)?",
         # Each controller that Linux has, once. An unknown word could hide that a group may have a quota.
         "cgroup.controllers": rf"(?!(.* )?(\w+) (.* )?\2( |$))({CONTROLLER}( {CONTROLLER})*)?"}
DECLARED = "[a-z0-9 ]{1,60}", "[A-Za-z0-9_ .:+=-]{1,200}"
# What the shared client's own texts begin with, and what is kept of them. They can quote what a server sent.
PEER = {"a frame of ": "a frame that is too long", "no table size update": "a header block without its table size update", "no readable status": "a header block without a readable status",
        "a header block": "an unexpected header block", "frame ": "an unexpected frame", "wrong response": "another response", "the connection ended": "the connection ended early",
        "no processor time": "the server's processor time could not be read"}
METADATA = frozenset(("binaries original servers_given client run processor machine boot group cpu_limits cgroup affinity python interpreter ticks limits "
                      "topology kernel declared server plan").split())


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
    lanes: int = LANES
    staggered: bool = False

    @property
    def per_wave(self):
        return self.closing or self.lanes * self.batch

    @property
    def period(self):
        return SECOND // self.hz

    @property
    def length(self):
        """How many waves one connection carries before the next one follows it."""
        return self.waves if self.persistent else h.STREAMS // self.batch

    def offset(self, lane):
        """Lanes that are staggered start evenly spread over one period, and not all at once."""
        return lane * self.period // self.lanes if self.staggered else 0

    @property
    def window(self):
        return self.waves * self.period + (self.period if self.staggered else 0)

    def check(self):
        if self.waves < 1 or self.hz < 1 or self.hz > SECOND:
            raise ValueError("invalid schedule")
        if not 0 <= self.closing <= h.SLOTS or self.lanes not in (LANES, 16) or not 0 <= self.idle <= h.SLOTS - self.lanes:
            raise ValueError("invalid occupancy")
        if self.closing:
            if self.idle or self.staggered or self.lanes != LANES or self.persistent or self.blocked or self.batch != 1 or not 0 <= self.hold_ms <= 50:
                raise ValueError("invalid close controls")
            if not 0 <= self.late_bytes <= 32768:
                raise ValueError("invalid drain size")
            if self.early_release and (not self.hold_ms or self.late_bytes):
                raise ValueError("early release requires a quiet hold")
            return
        if self.late_bytes or self.hold_ms or self.early_release or self.batch not in (1, 8):
            raise ValueError("invalid stream controls")
        if self.persistent and (self.waves * self.batch > LIFETIME or self.batch * self.hz > 48):
            raise ValueError("persistent schedule has insufficient headroom")
        if not self.persistent and (self.staggered or self.lanes != LANES):
            raise ValueError("only persistent connections are staggered or more than four")
        if self.waves % self.length:
            raise ValueError("incomplete connection")


class Refused(h.Failure):
    """In words of this driver, which quote nothing that a server or a record says but numbers."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def kept(form, value):
    """A value that has the form that the record may have, or that it is unavailable."""
    return value if type(value) is str and re.fullmatch(form, value) else UNAVAILABLE


def of_form(forms, found, *others):
    """Whether these are exactly the values that the forms name, each of its form or one of the others."""
    return type(found) is dict and set(found) == set(forms) and all(type(value) is str and (value in others or re.fullmatch(forms[name], value)) for name, value in found.items())


def refusing(check):
    """Refuse a record that is so wrong that looking at it is what fails."""
    @functools.wraps(check)
    def judged(*given):
        try:
            return check(*given)
        except (TypeError, ValueError, LookupError, ArithmeticError, AttributeError, OSError, RecursionError) as error:
            # The error can quote the record, so it doesn't go on from here.
            raise Refused(f"the record has something else than a run leaves there: {type(error).__name__}") from None
    return judged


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


def alike(first, second):
    """Whether two values are the same as JSON writes them, where 1, 1.0 and true are three things."""
    return json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def count(value):
    """An integer from zero on, and neither true nor 1.0."""
    return type(value) is int and value >= 0


def by_end(data):
    """The streams and the connections in the order in which they ended."""
    return {name: sorted(data[name], key=lambda row: (row[ended], *row[:3])) for name, ended in (("streams", 5), ("connections", 4))}


def said(error):
    """A category for an error, and what this driver itself says about it. The text of any other error can quote a path, a server's bytes or
    what it printed, so there is a fixed text for it or none."""
    if isinstance(error, subprocess.TimeoutExpired):
        return ["TimeoutExpired", f"no end after {error.timeout} s"]
    if isinstance(error, Refused):
        return ["Failure", str(error)]
    if isinstance(error, h.Failure):
        return ["Failure", next((text for start, text in PEER.items() if str(error).startswith(start)), "the server did something that the client does not expect")]
    return [h.kind_of(error) if type(error).__module__ == "builtins" else "other error", os.strerror(error.errno) if isinstance(error, OSError) and type(error.errno) is int else ""]


def ready(server):
    """The port that the server announces. What else it prints there is not repeated."""
    try:
        return h.ready(server)
    except (h.Failure, ValueError):
        raise Refused("the server did not announce its port") from None


def run_streams(case, load, begin, data, cpus):
    # The barrier records actual occupancy with every lane's connection established.
    # Connection rotation and that observation remain in elapsed time and CPU. Connections that stay open are different:
    # the clocks and the schedule start behind this barrier, so their setup is neither in the CPU time nor in a first launch.
    def observe():
        observed = load.settle(case.idle + case.lanes)
        data["occupied"].append(observed)
        require(observed == case.idle + case.lanes, f"expected {case.idle + case.lanes} sockets, saw {observed}")
        if case.persistent:
            begin()

    ready = threading.Barrier(case.lanes, action=observe, timeout=h.TIMEOUT)
    length = case.length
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
                origin = data["origin_ns"]
                earliest = 0
                for i, (ids, request) in enumerate(batches):
                    due = origin + (first + i) * case.period + case.offset(index)
                    start = wait_until(max(due, earliest))
                    client.sock.sendall(request)
                    replies = unblock(client, ids) if case.blocked else client.responses(ids)
                    for sid in replies:
                        end = time.monotonic_ns()
                        data["streams"].append([index, first, sid, due - origin, start - origin, end - origin])
                    if case.persistent:
                        # After a stall, catch up at no more than 56 streams a second, below the server's 64. This counts from
                        # the send. From the response, every answer slower than 3 ms would delay the next send at 48 a second.
                        earliest = start + case.batch * SECOND // 56
                client.finish()
                data["connections"].append([index, first, opened - origin, established - origin, time.monotonic_ns() - origin])

    with ThreadPoolExecutor(max_workers=case.lanes) as pool:
        tasks = [pool.submit(lane, i) for i in range(case.lanes)]
        failures = [error for task in tasks if (error := task.exception())]
    # Each lane writes for itself, so two records can stand the wrong way round.
    data.update(by_end(data))
    # A lane that fails breaks the barrier for the others. Name what broke it, and every other failure.
    causes = [error for error in failures if not isinstance(error, threading.BrokenBarrierError)] or failures
    data["errors"].extend(map(said, causes))
    if causes:
        raise Refused(f"{len(failures)} of {case.lanes} connections failed") from causes[0]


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


def clocks():
    """The clock since the boot, by which the kernel says when a process started, between two readings of the clock of the samples. Of
    five such readings the closest one."""
    def one():
        before, boot, after = time.monotonic_ns(), time.clock_gettime_ns(time.CLOCK_BOOTTIME), time.monotonic_ns()
        return dict(before=before, boot=boot, after=after)
    found = min((one() for _ in range(5)), key=lambda reading: reading["after"] - reading["before"])
    require(found["after"] - found["before"] <= SECOND // 100, "the two clocks could not be read together")
    return found


def known(path):
    """What a file of the kernel says, or that this host does not show it. Never a zero in its place."""
    try:
        return Path(path).read_text().strip() or UNAVAILABLE
    except OSError:
        return UNAVAILABLE


def shown(path):
    """What a file of a control group says. `absent` is a file that isn't there, which can mean that the controller isn't enabled. One
    that can't be read, or says nothing where something belongs, is `unavailable`."""
    name = Path(path).name
    try:
        text = Path(path).read_text().strip() or ("" if name == "cgroup.controllers" else UNAVAILABLE)
        # Behind an invalid partition the kernel says why, in words.
        return kept(dict(GROUP, **{"cpu.max": QUOTA, "cpuset.cpus.effective": CPUS})[name], re.sub(r"(?<= invalid) \(.*", "", text))
    except FileNotFoundError:
        return ABSENT if Path(path).parent.is_dir() else UNAVAILABLE
    except (OSError, ValueError):
        return UNAVAILABLE


def hierarchy(mounts=Path("/proc/self/mountinfo"), root=Path("/sys/fs/cgroup")):
    """Whether the folder that the groups are read from is the top of a cgroup v2 mount, and whether this process stands in the group
    that is taken for its own. Without both, the limits of these groups say nothing about it."""
    lines = [line.split(" - ") for line in known(mounts).splitlines()]
    found = [(before.split()[3], after.split()[0]) for before, after in (line for line in lines if len(line) == 2) if before.split()[4] == str(root)]
    groups = control_groups()
    return dict(mounted=found[-1:] == [("/", "cgroup2")], member=bool(groups) and str(os.getpid()) in known(groups[0] / "cgroup.procs").split())


def control_groups(process=Path("/proc/self/cgroup"), root=Path("/sys/fs/cgroup")):
    """The control groups that this process and its servers run in, the own one first and the root last."""
    own = [line[3:].strip("/") for line in known(process).splitlines() if line.startswith("0::")]
    if len(own) != 1 or ".." in own[0].split("/"):
        return []
    parts = own[0].split("/") if own[0] else []
    return [root.joinpath(*parts[:length]) for length in range(len(parts), -1, -1)]


def group_of(pid="self"):
    """The control group of a process. Its path can name a user, so there is only a hash of it, with a random number that is kept nowhere:
    it tells whether two processes seen by one run are in the same group, and nothing about the path."""
    text = known(f"/proc/{pid}/cgroup")
    return UNAVAILABLE if text == UNAVAILABLE else hashlib.sha256(SALT + text.encode()).hexdigest()


def process(pid):
    """What tells a running process from every other one of this boot, the hash of the program that the kernel runs for it, and its group."""
    fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    return dict(pid=pid, started=int(fields[19]), image=sha256(f"/proc/{pid}/exe"), group=group_of(pid))


def cpus_of(text):
    """The CPUs of a list such as `0-3,8`."""
    require(type(text) is str and re.fullmatch(CPUS, text), "a list of CPUs that cannot be")
    found = [(int(first), int(last or first) + 1, bool(last)) for first, _, last in (part.partition("-") for part in text.split(","))]
    # Linux writes neighbours as one range, and each range behind the one before.
    require(all(first + ranged < last for first, last, ranged in found) and all(before[1] < after[0] for before, after in zip(found, found[1:])), "a list of CPUs that cannot be")
    return {cpu for first, last, _ in found for cpu in range(first, last)}


def cpu_lists(limits):
    """The CPUs of each group that says so, from the own one up to the first that is a partition of its own: the groups above that
    one no longer count its CPUs among theirs."""
    # Every list must be one, also behind a partition.
    lists = [None if group["cpuset.cpus.effective"] in (ABSENT, UNAVAILABLE) else cpus_of(group["cpuset.cpus.effective"]) for group in limits]
    own = next((number for number, group in enumerate(limits, 1) if group["cpuset.cpus.partition"] in ("root", "isolated")), len(limits))
    return [cpus for cpus in lists[:own] if cpus is not None]


def tightest(limits, places):
    """The limits that hold in the end: the smallest quota of all groups, as a number of CPUs, and the CPUs of the nearest group that
    has a list, which keeps to those above it. The quota is known only if every group says its own up to the root of the host, which
    has none. A container sees its own group as the root, and what is above that stays unknown. So does everything if these groups
    are not those of the process."""
    unknown = dict(quota_cpus=UNAVAILABLE, cpus=UNAVAILABLE)
    require(type(places) is dict and set(places) == {"mounted", "member"} and all(type(value) is bool for value in places.values()), "the run does not say whether these are its control groups")
    if limits == UNAVAILABLE:
        return unknown
    require(type(limits) is list and limits and all(type(group) is dict and set(group) == set(LIMITS) and all(type(value) is str for value in group.values())
            and of_form(GROUP, {name: group[name] for name in GROUP}, ABSENT, UNAVAILABLE) for group in limits), "the limits are not those of control groups")
    hidden = (ABSENT, UNAVAILABLE)

    def without(group, name, controller):
        """A group for which the controller is not enabled has no such file, and says so in its list of controllers."""
        return group[name] == ABSENT and group["cgroup.controllers"] not in hidden and controller not in group["cgroup.controllers"].split()

    def quota(group):
        # Whether it can have a quota is known only of a group that says what it is.
        if group["cgroup.type"] not in hidden and without(group, "cpu.max", "cpu"):
            return float("inf")
        if group["cpu.max"] in hidden:
            return UNAVAILABLE
        require(re.fullmatch(QUOTA, group["cpu.max"]), "a control group has a quota that cannot be")
        most, period = group["cpu.max"].split()
        return float("inf") if most == "max" else int(most) / int(period)
    quotas = list(map(quota, limits))
    lists = cpu_lists(limits)
    require(all(own <= above for own, above in zip(lists, lists[1:])), "a control group has CPUs that the one above it does not")
    if not all(places.values()):
        return unknown
    # Every group but the root of the host has a type, and that root has no quota.
    top = limits[-1]["cgroup.type"] == limits[-1]["cpu.max"] == ABSENT and limits[-1]["cgroup.controllers"] not in hidden
    quotas = quotas[:-1] if top else [UNAVAILABLE]
    least = UNAVAILABLE if UNAVAILABLE in quotas else min(quotas, default=float("inf"))
    return dict(quota_cpus="max" if least == float("inf") else least,
                cpus=next((group["cpuset.cpus.effective"] if group["cpuset.cpus.effective"] != ABSENT else UNAVAILABLE
                           for group in limits if not without(group, "cpuset.cpus.effective", "cpuset")), UNAVAILABLE))


def cpu_limits(groups):
    """The quota with its period, the CPUs that each group may use, and what tells whether it could have them and is the root of the host."""
    return [{name: shown(group / name) for name in LIMITS} for group in groups] or UNAVAILABLE


def taken(cpus, groups, stat=Path("/proc/stat")):
    """The ticks that the host has taken from each CPU so far, and how often and how long each control group has been throttled."""
    lines = {line.split()[0]: line.split()[1:] for line in known(stat).splitlines() if line.strip()}
    steal = {str(cpu): int(lines[f"cpu{cpu}"][7]) if len(lines.get(f"cpu{cpu}", ())) > 7 else UNAVAILABLE for cpu in sorted(cpus)}
    throttled = []
    for group in groups:
        found = dict(line.split() for line in known(group / "cpu.stat").splitlines() if len(line.split()) == 2)
        throttled.append({name: int(found[name]) for name in THROTTLE} if set(THROTTLE) <= set(found) else UNAVAILABLE)
    return dict(steal=steal, throttled=throttled or UNAVAILABLE)


def lost(before, after):
    """The ticks stolen between two of these observations, and the periods in which each control group was throttled, the own one first.
    A period of a group can be one of those above it too, so they are not added up. What the host does not show is `unavailable`
    and no zero. Both observations must have the same CPUs and groups, and no counter goes back."""
    def change(first, last):
        if UNAVAILABLE in (first, last):
            return UNAVAILABLE
        require(last >= first, "a counter of the host went back")
        return last - first

    require(before["steal"].keys() == after["steal"].keys(), "the host was observed for other CPUs")
    steal = [change(first, after["steal"][cpu]) for cpu, first in before["steal"].items()]
    pair, throttled = (before["throttled"], after["throttled"]), UNAVAILABLE
    if UNAVAILABLE not in pair:
        require(len(pair[0]) == len(pair[1]), "the host was observed for other control groups")
        throttled = [UNAVAILABLE if UNAVAILABLE in both else [change(both[0][name], both[1][name]) for name in THROTTLE][1] for both in zip(*pair)]
    return dict(stolen_ticks=sum(steal) if steal and UNAVAILABLE not in steal else UNAVAILABLE, throttled_periods=throttled)


def exercise(pid, port, case, data, cpus):
    groups, used = control_groups(), {*data["server_cpus"], *data["client_cpus"]}
    load = h.Load(port, sockets=lambda: h.open_sockets(pid))
    require(load.listeners == 1, "expected only the listener before the sample")
    with contextlib.ExitStack() as stack:
        held = [stack.enter_context(h.Client(port)) for _ in range(case.idle)]
        data["idle_before"] = load.occupied()
        require(data["idle_before"] == case.idle, "initial idle count mismatch")
        data.update(occupied=[], streams=[], connections=[], ends=[], cohorts=[])

        def begin():
            data["host"] = [taken(used, groups)]
            before = counters(pid)
            data.update(before=before, origin_ns=before["wall_ns"] + 5_000_000)

        if not case.persistent:
            begin()
        if case.closing:
            run_closes(case, load, data["origin_ns"], data)
        else:
            run_streams(case, load, begin, data, cpus)
        data["idle_after"] = load.settle(case.idle)
        finish = time.monotonic_ns()
        # Include the last offer interval. Do not truncate an overrun.
        before, origin = data["before"], data["origin_ns"]
        wait_until(origin + case.window)
        after = counters(pid)
        data["host"].append(taken(used, groups))
        data.update(after=after, finish_ns=finish)
        require(after["wall_ns"] - max(finish, origin + case.window) <= SECOND, "the clocks stopped too late")
        require(data["idle_after"] == case.idle and all(c.silent() for c in held), "lost idle connection")
    require(load.settle(0) == 0, "server sockets remain after workload")
    data["interval"] = {key: after[key] - before[key] for key in before}


def percentile(values, percent):
    """The nearest rank, or None with too few observations to tell it from the maximum."""
    if len(values) < PERCENTILES[percent]:
        return None
    return sorted(values)[-(-len(values) * round(10 * percent) // 1000) - 1]


def distribution(values):
    return dict(count=len(values), maximum=max(values), **{f"p{pct}": percentile(values, pct) for pct in PERCENTILES})


def rate(times):
    """Events a second between the first and the last of them, without the window's lead and tail."""
    require(len(times) >= 2 and max(times) > min(times), "event rate needs a positive time span")
    return (len(times) - 1) * SECOND / (max(times) - min(times))


def check_streams(case, data):
    """Exactly the planned streams, each with its odd number on its connection, one wave after the other: a wave is sent when the whole
    one before it has arrived, and all of it within the life of its connection."""
    for name, width in (("streams", 6), ("connections", 5)):
        require(type(data[name]) is list and all(type(row) in (list, tuple) and len(row) == width and all(type(value) is int for value in row) for row in data[name]),
                f"the {name} are not rows of {width} whole numbers")
    numbers = range(1, 2 * case.length * case.batch, 2)
    planned = {(lane, first, sid) for lane in range(case.lanes) for first in range(0, case.waves, case.length) for sid in numbers}
    require(len(data["streams"]) == len(planned) and {tuple(row[:3]) for row in data["streams"]} == planned, "other streams than those of the plan")
    require(sorted(list(row[:2]) for row in data["connections"]) == [[lane, first] for lane in range(case.lanes) for first in range(0, case.waves, case.length)], "missing stream connection, or another one")
    lives, waves = {tuple(row[:2]): row[2:] for row in data["connections"]}, {}
    for lane, first, sid, due, sent, end in data["streams"]:
        wave = first + sid // 2 // case.batch
        require(due == wave * case.period + case.offset(lane) and due <= sent <= end, "invalid stream schedule")
        waves.setdefault((lane, first), {}).setdefault(wave, []).append((sent, end))
    for lane in range(case.lanes):
        free = None
        for first in range(0, case.waves, case.length):
            opened, established, closed = lives[lane, first]
            require(opened <= established and (free is None or free <= opened), "a connection opened before the one that it follows had closed")
            arrived, before = established, None
            for wave in range(first, first + case.length):
                sends, ends = zip(*waves[lane, first][wave])
                require(len(set(sends)) == 1 and sends[0] >= arrived, "a stream was sent before the answer that it had to wait for")
                # After a stall an open connection catches up at 56 streams a second and no faster.
                require(not case.persistent or before is None or sends[0] - before >= case.batch * SECOND // 56, "two sends are closer than the pace allows")
                arrived, before = max(ends), sends[0]
            require(arrived <= closed, "an answer came after the end of its connection")
            free = closed


def summarize(case, data):
    totals = data["interval"]
    wall = totals["wall_ns"]
    require(type(wall) is int and wall > 0, "sample duration must be positive")
    # CPU metrics use the process clocks. The separate /proc tick counter
    # can stay unchanged even when both clocks advanced.
    require(all(type(totals[key]) is int and totals[key] > 0 for key in ("server_ns", "client_ns")),
            "a completed workload has CPU time that no process can have")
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
        check_streams(case, data)
        launches = {(lane, first + sid // 2 // case.batch): sent - due for lane, first, sid, due, sent, _ in data["streams"]}
        lag = list(launches.values())
        series = dict(stream=[r[5] - r[4] for r in data["streams"]],
                      scheduled=[r[5] - r[3] for r in data["streams"]],
                      connect=[r[3] - r[2] for r in data["connections"]],
                      lifecycle=[r[4] - r[2] for r in data["connections"]])
    client = totals["client_ns"] / wall
    missed = sum(delay >= case.period for delay in lag)
    # Keep the generic single-interpreter CPU limit. Separately mark cases
    # where a full period slips or the offered window overruns materially.
    overrun = max(0, data["finish_ns"] - data["origin_ns"] - case.window)
    spans = {}
    if case.persistent and case.batch == 1:
        lanes = [[row for row in data["streams"] if row[0] == lane] for lane in range(case.lanes)]
        spans = dict(sent_ops_s=sum(rate([row[4] for row in rows]) for rows in lanes), answered_ops_s=sum(rate([row[5] for row in rows]) for rows in lanes),
                     closest_sends_ns=min(after[4] - before[4] for rows in lanes for before, after in zip(sorted(rows, key=lambda row: row[2]), sorted(rows, key=lambda row: row[2])[1:])))
    limited = client > h.SATURATED or missed > 0.01 * len(lag) or overrun > 0.01 * case.window
    return dict(expected=expected, completed=completed, requested_ops_s=case.hz * case.per_wave,
                completed_ops_s=completed / seconds, client_cores=client, server_cores=totals["server_ns"] / wall,
                server_us=totals["server_ns"] / completed / 1000, client_us=totals["client_ns"] / completed / 1000,
                **spans, late_1ms=sum(delay > 1_000_000 for delay in lag), missed=missed, launches=len(lag), overrun_ns=overrun, client_saturated=client > h.SATURATED,
                limited=limited, **lost(*data["host"]), latency_ns={key: distribution(values) for key, values in dict(lag=lag, **series).items()})


def topology(cpus):
    """The socket, core and sibling threads that Linux reports for each logical CPU."""
    root = Path("/sys/devices/system/cpu")
    return {cpu: {name: (root / f"cpu{cpu}/topology" / name).read_text().strip() for name in ("physical_package_id", "core_id", "thread_siblings_list")} for cpu in sorted(cpus)}


def placements(found):
    """The CPUs of server and client for each placement, from the topology of the allowed CPUs."""
    cpus = set(found)
    require(len(cpus) == 4, "need exactly four allowed logical CPUs")
    groups = {}
    for cpu in sorted(cpus):
        groups.setdefault((found[cpu]["physical_package_id"], found[cpu]["core_id"]), []).append(cpu)
    ordered = [cpu for group in groups.values() for cpu in group]
    require(len(groups) in (2, 4) and all(len(group) == 4 // len(groups) for group in groups.values()),
            "cannot separate two pairs of cores")
    return {"shared": (cpus, cpus), "split": (set(ordered[:2]), set(ordered[2:]))}


def sample(binary, case, placement, log):
    case.check()
    original = os.sched_getaffinity(0)
    server_cpus, client_cpus = placements(topology(original))[placement]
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
                port = ready(server)
                data["port"] = port
                data["queue"] = h.observed_queue(port)
                require(data["queue"]["limit"] is not None, "listener backlog unavailable")
                data["process"], data["clocks"] = [process(server.pid)], [clocks()]
                data["affinity_before"] = observed_affinity(server.pid, server_cpus)
                exercise(server.pid, port, case, data, client_cpus)
                data["affinity_after"] = observed_affinity(server.pid, server_cpus)
                data["clocks"].append(clocks())
                data["process"].append(process(server.pid))
                require(data["process"][0] == data["process"][1] and data["process"][0]["group"] == group_of(), "the server is another process, or in another control group than the client")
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
                if not data["alive"] or server.returncode:
                    data["errors"].append(["Failure", f"server did not stop normally: exit {server.returncode}, {'running' if data['alive'] else 'gone'} at the end"])
    except Exception as error:
        data["errors"].append(said(error))
        log.with_suffix(".error").write_text(traceback.format_exc())
    finally:
        os.sched_setaffinity(0, original)
        data["kernel_counters"] = [before, h.kernel_counters()]
        data["kernel"] = h.kernel_change(*data["kernel_counters"])
    return data


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def machine(text):
    """What /proc/cpuinfo says about the kind of the first processor. It is no identity of a host: many hosts say the same."""
    found = dict(re.findall(r"^(.*?)\s*: (.*)$", text.split("\n\n")[0], re.MULTILINE))
    return {name: kept(form, found.get(name)) for name, form in MACHINE.items()}


def processor(text):
    """The model as above, and the numbers of logical CPUs, cores and sockets."""
    model = machine(text)["model name"]
    return dict(h.processor(text), model=None if model == UNAVAILABLE else model)


def runner():
    """What GitHub says about the job. The name of a runner that is not GitHub's own can be that of somebody's machine."""
    found = {name: kept(form, os.getenv(name)) for name, form in RUN.items()}
    return found if found["RUNNER_ENVIRONMENT"] == "github-hosted" else dict(found, RUNNER_NAME=UNAVAILABLE)


def place():
    """Where the run is: the boot of the host, a random number that no other boot has, the control group, its limits and the allowed CPUs."""
    return dict(boot=known("/proc/sys/kernel/random/boot_id"), group=group_of(), cpu_limits=cpu_limits(control_groups()), cgroup=hierarchy(), affinity=sorted(os.sched_getaffinity(0)))


def digests():
    return h.digests((*h.HARNESS, "h2_paced.py", *h.FIXTURE))


def listed(plan):
    return [[rep, placement, arm, asdict(case)] for rep, placement, arm, case in plan]


def run(plan, binaries, directory, original, declared=None, given=1):
    """Run the plan with files that are all the original server before the first sample and after each. What is written at the end says
    so, and without it a replay takes the run for unfinished."""
    def unchanged():
        found = {arm: sha256(path) for arm, path in binaries.items()}
        for arm, image in found.items():
            require(image == original, f"{arm} is not the original server")
        return found

    before = unchanged()
    meta = dict(binaries=before,
                original=original, servers_given=given, client=digests(),
                run=runner(),
                processor=processor(Path("/proc/cpuinfo").read_text()), machine=machine(Path("/proc/cpuinfo").read_text()), **place(), python=kept(PYTHON, platform.python_version()),
                interpreter=sha256(sys.executable), ticks=os.sysconf("SC_CLK_TCK"), limits=h.kernel_limits(),
                topology=topology(os.sched_getaffinity(0)), kernel=[kept(form, value) for form, value in zip(KERNEL, (os.uname().release, os.uname().version))],
                declared=declared or {}, server=h.SERVER_LIMITS,
                plan=listed(plan))
    # A host that a replay would refuse is refused before the first sample, not after the last.
    described(json.loads(json.dumps(meta)))
    # What a server prints, and an error in full, can have a path or a request in it, so they stand beside the record and not in it.
    logs = directory.with_name(directory.name + "-logs")
    logs.mkdir()
    directory.mkdir()
    (directory / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n")
    with (directory / "samples.jsonl").open("x") as stream:
        for i, (rep, placement, arm, case) in enumerate(plan):
            row = sample(binaries[arm], case, placement, logs / f"{i}.stderr")
            row.update(sequence=i, repetition=rep, arm=arm)
            print(json.dumps(row, separators=(",", ":")), file=stream, flush=True)
            print(i, rep, placement, arm, case.name, case.hz, row["errors"] or
                  {name: round(value, 4) if type(value) is float else value for name, value in row["metrics"].items() if name != "latency_ns"}, flush=True)
            after = unchanged()
            require(not row["errors"], f"invalid sample {i}")
            require(row["process"][0]["image"] == original, f"sample {i} did not run the original server")
    (directory / "end.json").write_text(json.dumps(dict(place(), binaries=after, samples_sha256=sha256(directory / "samples.jsonl"))) + "\n")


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


COPIES = ("copy-1", "copy-2", "copy-3", "copy-4")


def persistent():
    """Connections that stay open, 4 and 16 at 48 streams a second each, from four copies of one server. No connection is
    replaced within a sample. Four of them carry too few streams for P99.9, which therefore takes a copy's four samples together."""
    cases = [Case("open-4", LIFETIME, 48, persistent=True, staggered=True), Case("open-16", LIFETIME, 48, persistent=True, staggered=True, lanes=16)]
    for placement in ("shared", "split"):
        yield 0, placement, COPIES[0], Case("warm", 32, 100)
    cells = [(case, placement) for case in cases for placement in ("shared", "split")]
    for rep, row in enumerate(SQUARE, 1):
        # Each repetition starts with another cell, and each copy takes each place once and follows each other copy once.
        for case, placement in cells[rep - 1:] + cells[:rep - 1]:
            for number in row:
                yield rep, placement, COPIES[number], case


def summary(rows):
    """Every sample, failed ones included, then how far copies of one server differ. A mark there says that a limited sample is among them."""
    def ms(value):
        return "n/a" if value is None else f"{value / 1e6:.3f}"

    def tail(series):
        return ", ".join(ms(series[name]) for name in ("p50", "p99", "p99.9", "maximum"))

    def shown(value):
        return " / ".join(map(str, value)) if isinstance(value, list) else value

    lines = ["| Connections | Placement | Copy | Repetition | Offered/s | Sent/s | Answered/s | Answered/s, whole window | Late start P50, P99, P99.9, max ms | Late by 1 ms | Late by a period "
             "| Client cores | Server cores | Send to response P50, P99, P99.9, max ms | Due time to response P50, P99, P99.9, max ms | Stolen ticks | Throttled periods of each control group | Limited |", "| --- " * 18 + "|"]
    rows = [row for row in rows if row["repetition"]]
    for row in rows:
        name = f"| {row['case']['lanes']} | {row['placement']} | {row['arm']} | {row['repetition']} "
        if row["errors"]:
            lines.append(name + "| " * 13 + f"| failed: {'; '.join(': '.join(error) for error in row['errors'])} |".replace("\n", " "))
            continue
        found, latency = row["metrics"], row["metrics"]["latency_ns"]
        lines.append(f"{name}| {found['requested_ops_s']} | {found['sent_ops_s']:.2f} | {found['answered_ops_s']:.2f} | {found['completed_ops_s']:.2f} | {tail(latency['lag'])} "
                     f"| {found['late_1ms']}/{found['launches']} | {found['missed']}/{found['launches']} | {found['client_cores']:.3f} | {found['server_cores']:.3f} "
                     f"| {tail(latency['stream'])} | {tail(latency['scheduled'])} | {shown(found['stolen_ticks'])} | {shown(found['throttled_periods'])} | {'client CPU' if found['client_saturated'] else 'schedule' if found['limited'] else 'no'} |")
    lines += ["", "| Connections | Placement | Measure | The four copies | Largest above smallest | Limited samples of each copy |", "| --- " * 6 + "|"]
    medians = {"send to response P50 ms": lambda found: found["latency_ns"]["stream"]["p50"] / 1e6, "send to response P99 ms": lambda found: found["latency_ns"]["stream"]["p99"] / 1e6,
               "server CPU us/stream": lambda found: found["server_us"]}
    together = {"late start": (3, 4), "send to response": (4, 5), "due time to response": (3, 5)}
    for lanes, placement in dict.fromkeys((row["case"]["lanes"], row["placement"]) for row in rows):
        copies = [[row for row in rows if (row["case"]["lanes"], row["placement"], row["arm"], row["errors"]) == (lanes, placement, arm, [])] for arm in COPIES]
        if any(len(own) != len(SQUARE) for own in copies):
            lines.append(f"| {lanes} | {placement} | incomplete: {', '.join(str(len(own)) for own in copies)} of {len(SQUARE)} samples | | | |")
            continue
        found = {f"{name}, median of four samples": [statistics.median(measure(row["metrics"]) for row in own) for own in copies] for name, measure in medians.items()}
        for name, (first, last) in together.items():
            found[f"{name} P99.9 ms, four samples together"] = [percentile([stream[last] - stream[first] for row in own for stream in row["streams"]], 99.9) / 1e6 for own in copies]
        limited = ", ".join(str(sum(row["metrics"]["limited"] for row in own)) for own in copies)
        for name, values in found.items():
            # A lane may send exactly on time. Keep that zero, but no relative spread has a zero baseline.
            smallest = min(values)
            spread = f"{100 * (max(values) / smallest - 1):.2f}%" if smallest else "n/a"
            lines.append(f"| {lanes} | {placement} | {name} | {', '.join(f'{value:.3f}' for value in values)} | {spread} | {limited} |")
    return "\n".join(lines) + "\n"


def possible(row, before, ticks):
    """Refuse clocks and counters that no run could have, also where they give the metrics that the sample states. `before` is the sample
    before this one, or None."""
    number, case, origin, wall = row["sequence"], Case(**row["case"]), row["origin_ns"], row["interval"]["wall_ns"]
    cpus, own = len({*row["server_cpus"], *row["client_cpus"]}), dict(server_ns=len(row["server_cpus"]), client_ns=len(row["client_cpus"]))
    # The clocks are read one after the other, so an interval can be a little longer than that of the wall.
    require(all(type(row[name][clock]) is int and row[name][clock] >= 0 for name in ("before", "after", "interval") for clock in ("ticks", "server_ns", "client_ns", "wall_ns"))
            and all(row["interval"][clock] <= most * wall + SECOND // 10 for clock, most in own.items())
            and row["interval"]["server_ns"] + row["interval"]["client_ns"] <= cpus * wall + SECOND // 10 and row["interval"]["ticks"] * SECOND // ticks <= own["server_ns"] * wall + SECOND // 10
            # The kernel cuts user and system time to whole ticks, each at both readings. The two clocks of the server are read one after the other.
            and abs(row["interval"]["ticks"] * SECOND // ticks - row["interval"]["server_ns"]) <= 5 * SECOND // ticks, f"sample {number} has CPU time that no process can have")
    require(before is None or before["after"]["wall_ns"] <= row["before"]["wall_ns"] and before["after"]["client_ns"] <= row["before"]["client_ns"], f"sample {number} began before the one before it had ended")
    # The clocks start 5 ms before the schedule: behind the setup of connections that stay open, and before that of the others.
    lead = -5_000_000
    require(all((found[3] <= lead if case.persistent else found[2] >= lead) and (before is None or origin + found[2] >= before["after"]["wall_ns"]) for found in row["connections"]), f"sample {number} has a connection that was opened at another time")
    last = max(found[4] for found in row["connections"])
    require(origin == row["before"]["wall_ns"] - lead and last <= row["finish_ns"] - origin and row["after"]["wall_ns"] >= row["finish_ns"] and row["after"]["wall_ns"] - origin >= case.window, f"sample {number} ended before its streams or its window")
    require(row["finish_ns"] - origin - last <= h.TIMEOUT * SECOND and row["after"]["wall_ns"] - max(row["finish_ns"], origin + case.window) <= SECOND, f"sample {number} was measured for longer than its streams and its window")
    queue = row["queue"]
    require(all(type(queue[name]) is int for name in ("limit", "waiting")) and 0 <= queue["waiting"] <= queue["limit"] > 0, f"sample {number} has a listener queue that cannot be")
    # A processor cannot lose more time than there was, and a group cannot be throttled in more periods than there were.
    first, second = row["host"]
    require(all(UNAVAILABLE in (taken, second["steal"][cpu]) or second["steal"][cpu] - taken <= (wall / SECOND + 1) * ticks for cpu, taken in first["steal"].items())
            and all(UNAVAILABLE in pair or pair[1]["nr_throttled"] - pair[0]["nr_throttled"] <= pair[1]["nr_periods"] - pair[0]["nr_periods"] for pair in zip(first["throttled"], second["throttled"]) if UNAVAILABLE not in (first["throttled"], second["throttled"])),
            f"sample {number} lost more time than it had")


def started(row, before, ticks, last):
    """The server started before its sample and after the one before it. The kernel says when in ticks since the boot, and the readings of
    both clocks around a sample tell how far they are apart. That stays the same for a boot, unless the host sleeps."""
    number, readings = row["sequence"], row["clocks"]
    require(type(readings) is list and len(readings) == 2 and all(type(found) is dict and set(found) == {"before", "boot", "after"} and all(map(count, found.values()))
            and 0 <= found["after"] - found["before"] <= SECOND // 100 for found in readings), f"sample {number} has no readings of both clocks")
    require(readings[0]["after"] <= row["before"]["wall_ns"] and row["after"]["wall_ns"] <= readings[1]["before"], f"sample {number} has readings of both clocks from another time")
    # Each connection belongs to this server, so it was opened after the server had been seen.
    require(all(row["origin_ns"] + found[2] >= readings[0]["after"] for found in row["connections"]), f"sample {number} has a connection that was opened before its server was seen")
    for found in readings:
        least, most = max(last.get("least", 0), found["boot"] - found["after"]), min(last.get("most", found["boot"]), found["boot"] - found["before"])
        require(least <= most, f"sample {number} has clocks that did not go on together")
        last.update(least=least, most=most)
    first = row["process"][0]["started"]
    require(first * SECOND // ticks - last["most"] <= readings[0]["before"], f"sample {number} has a server that started after it")
    require(before is None or (first + 1) * SECOND // ticks - last["least"] >= before["clocks"][1]["before"], f"sample {number} has a server that started before the one before it had ended")


def sidecar(row, last):
    """The memory of the server and the counters of the network, which are the host's and not the server's alone. They are arithmetic that
    fits, and nothing is accepted or concluded because of them."""
    number, readings = row["sequence"], row["kernel_counters"]
    require(count(row["end_rss_kib"]) and count(row["peak_rss_kib"]) and 0 < row["end_rss_kib"] <= row["peak_rss_kib"], f"sample {number} has memory that cannot be")
    require(type(readings) is list and len(readings) == 2 and all(type(found) is dict and set(found) == set(h.COUNTERS) and all(value is None or count(value) for value in found.values()) for found in readings),
            f"sample {number} has no counters of the network")
    for found in readings:
        for name, value in found.items():
            if value is not None:
                require(value >= last.get(name, 0), "a counter of the network went back")
                last[name] = value
    require(alike(row["kernel"], h.kernel_change(*readings)), f"sample {number} has other changes of the network's counters than its counters")


def going_on(row, last):
    """Compare each counter of the host with the last known value of it, over all samples, and remember it."""
    for observed in row["host"]:
        found = {("steal", cpu): value for cpu, value in observed["steal"].items()}
        for group, values in enumerate([] if observed["throttled"] == UNAVAILABLE else observed["throttled"]):
            found |= {(group, name): UNAVAILABLE if values == UNAVAILABLE else values[name] for name in THROTTLE}
        for name, value in found.items():
            if value != UNAVAILABLE:
                require(type(value) is int and value >= last.get(name, 0), "a counter of the host went back")
                last[name] = value


def siblings(topology):
    """The CPUs have the numbers of a host, and those that share a core name each other and no other of them."""
    require(type(topology) is dict and list(topology) == [str(cpu) for cpu in sorted(map(int, topology))] and all(type(found) is dict and set(found) == {"physical_package_id", "core_id", "thread_siblings_list"}
            and all(type(found[name]) is str and re.fullmatch("0|[1-9][0-9]{0,4}", found[name]) for name in ("physical_package_id", "core_id")) for found in topology.values()), "the topology is not one that Linux reports")
    lists = {int(cpu): cpus_of(found["thread_siblings_list"]) for cpu, found in topology.items()}
    cores = {int(cpu): (found["physical_package_id"], found["core_id"]) for cpu, found in topology.items()}
    require(all(cpu in own and all((other in own) == (cores[other] == cores[cpu]) and (other not in own or lists[other] == own) for other in lists) for cpu, own in lists.items()), "the topology names other threads of a core than its cores do")


@refusing
def described(meta):
    """What a run says about itself has exactly the fields and forms that this driver writes, and no place for another text."""
    require(type(meta) is dict and set(meta) == METADATA and of_form(RUN, meta["run"], UNAVAILABLE) and of_form(MACHINE, meta["machine"], UNAVAILABLE)
            and (meta["run"]["RUNNER_ENVIRONMENT"] == "github-hosted" or meta["run"]["RUNNER_NAME"] == UNAVAILABLE), "the run says other things about itself than this driver writes")
    require(type(meta["servers_given"]) is int and meta["servers_given"] in (1, len(COPIES)), "the run was given neither one server nor four")
    model, numbers = meta["machine"]["model name"], [meta["processor"][name] for name in ("logical_cpus", "cores", "sockets")]
    require(set(meta["processor"]) == {"model", "logical_cpus", "cores", "sockets"} and meta["processor"]["model"] == (None if model == UNAVAILABLE else model)
            and all(value is None or count(value) and value for value in numbers), "the run names another processor than its machine")
    require(type(meta["kernel"]) is list and len(meta["kernel"]) == 2 and all(kept(form, value) == value for form, value in zip((*KERNEL, PYTHON), (*meta["kernel"], meta["python"])))
            and kept("[0-9a-f]{64}", meta["interpreter"]) == meta["interpreter"] != UNAVAILABLE, "the run names no kernel and no Python in their form")
    require(set(meta["limits"]) == {"core/somaxconn", "ipv4/tcp_max_syn_backlog"} and all(value is None or count(value) for value in meta["limits"].values()) and alike(meta["server"], h.SERVER_LIMITS), "the run had other limits than this driver's")
    require(type(meta["declared"]) is dict and len(meta["declared"]) <= 40 and all(re.fullmatch(DECLARED[0], name) and type(value) is str and re.fullmatch(DECLARED[1], value) for name, value in meta["declared"].items()),
            "what is declared about the build may not have a path in it")
    require(all(meta[name] == UNAVAILABLE or type(meta[name]) is str and re.fullmatch(form, meta[name]) for name, form in (("boot", "[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"), ("group", "[0-9a-f]{64}"))),
            "the run does not name its boot and its control group as this driver does")
    require(type(meta["ticks"]) is int and 0 < meta["ticks"] <= 1000, "no kernel counts in such ticks")
    tightest(meta["cpu_limits"], meta["cgroup"])
    require(type(meta["affinity"]) is list and all(map(count, meta["affinity"])), "the allowed CPUs are not whole numbers")
    require(meta["cpu_limits"] == UNAVAILABLE or not all(meta["cgroup"].values()) or all(set(meta["affinity"]) <= cpus for cpus in cpu_lists(meta["cpu_limits"])), "the run had CPUs that its control group does not")
    require(meta["affinity"] == sorted(map(int, meta["topology"])), "the topology is not that of the allowed CPUs")
    siblings(meta["topology"])


@refusing
def accept(meta, rows, text, end, samples):
    """Compute a run of open connections again from its raw records, and refuse one that is not whole and as planned. `end` is what the
    run wrote after its last check, and `samples` the hash of the file with the samples."""
    described(meta)
    require(meta["client"] == digests(), "the client that measured is not the one that replays")
    require(alike(meta["plan"], listed(persistent())), "another plan than that of open connections")
    images = meta["binaries"]
    require(list(images) == list(COPIES) and set(images.values()) == {meta["original"]} and re.fullmatch("[0-9a-f]{64}", meta["original"]), "the four servers are not one and the same")
    require(alike(end, dict({name: meta[name] for name in ("boot", "group", "cpu_limits", "cgroup", "affinity")}, binaries=images, samples_sha256=samples)), "the run did not end with these samples and servers, in the same place")
    limits, groups = tightest(meta["cpu_limits"], meta["cgroup"]), 0 if meta["cpu_limits"] == UNAVAILABLE else len(meta["cpu_limits"])
    require(len(rows) == len(meta["plan"]), f"{len(rows)} of {len(meta['plan'])} samples")
    places = placements({int(cpu): found for cpu, found in meta["topology"].items()})
    before, processes, last, both, network = None, set(), {}, {}, {}
    for number, (row, wanted) in enumerate(zip(rows, meta["plan"])):
        require(type(row) is dict and set(row) == FIELDS, f"sample {number} has other fields than a sample of open connections")
        require(alike([row["sequence"], *(row[name] for name in ("repetition", "placement", "arm", "case"))], [number, *wanted]), f"sample {number} is not that of the plan")
        require(alike([row["errors"], row["alive"], row["exit"], row["ends"], row["cohorts"]], [[], True, 0, [], []]), f"sample {number} failed")
        require(alike([row["server_cpus"], row["client_cpus"]], list(map(sorted, places[row["placement"]])))
                and all(masks and all(alike(mask, row["server_cpus"]) for mask in masks) for masks in (row["affinity_before"], row["affinity_after"])), f"sample {number} ran on other CPUs")
        require(count(row["port"]) and 0 < row["port"] < 65536 and all(count(row[name]) for name in ("origin_ns", "finish_ns")), f"sample {number} has a time that is no whole number")
        require(set(row["before"]) == set(row["after"]) == {"ticks", "server_ns", "client_ns", "wall_ns"} and alike(row["interval"], {name: row["after"][name] - row["before"][name] for name in row["before"]}),
                f"sample {number} has another interval than its counters")
        case = Case(**row["case"])
        require(set(row["queue"]) == {"limit", "waiting"} and alike(row["queue"], row["queue_after"]) and row["queue"]["limit"] is not None, f"sample {number} has another listener queue at its end")
        require(alike([row["idle_before"], row["idle_after"], row["occupied"]], [case.idle, case.idle, [case.idle + case.lanes] * (case.waves // case.length)]), f"sample {number} did not have its connections open")
        require(type(row["process"]) is list and all(type(seen) is dict and set(seen) == {"pid", "started", "image", "group"} and count(seen["pid"]) and seen["pid"] and count(seen["started"]) for seen in row["process"]),
                f"sample {number} does not say which process its server was")
        require(len(row["process"]) == 2 and alike(*row["process"]) and row["process"][0]["image"] == meta["original"] and row["process"][0]["group"] == meta["group"],
                f"sample {number} is of another program or process, or of one in another control group")
        require(type(row["host"]) is list and all(type(seen) is dict and set(seen) == {"steal", "throttled"}
                and (seen["throttled"] == UNAVAILABLE or type(seen["throttled"]) is list and all(group == UNAVAILABLE or type(group) is dict and set(group) == set(THROTTLE) for group in seen["throttled"])) for seen in row["host"]),
                f"sample {number} does not say what the host took")
        require(all(set(seen["steal"]) == set(map(str, {*row["server_cpus"], *row["client_cpus"]})) for seen in row["host"]) and len(row["host"]) == 2
                and all((0 if seen["throttled"] == UNAVAILABLE else len(seen["throttled"])) == groups for seen in row["host"]), f"sample {number} does not say what the host took")
        # One after another on one host: each with a process of its own, and all clocks and counters go on from sample to sample.
        require((row["process"][0]["pid"], row["process"][0]["started"]) not in processes, f"sample {number} is of one process with another")
        going_on(row, last)
        previous, before = before, row
        processes.add((row["process"][0]["pid"], row["process"][0]["started"]))
        require(alike(summarize(case, row), row["metrics"]), f"sample {number} has other metrics than its raw times")
        require(by_end(row).items() <= row.items(), f"sample {number} has its records in another order than that in which they ended")
        possible(row, previous, meta["ticks"])
        started(row, previous, meta["ticks"], both)
        sidecar(row, network)
    require(summary(rows) == text, "another summary than that of the samples")
    hidden = {name: sum(UNAVAILABLE in (row["metrics"][name] if type(row["metrics"][name]) is list else [row["metrics"][name]]) for row in rows) for name in ("stolen_ticks", "throttled_periods")}
    return dict(boot=meta["boot"], same_control_group=UNAVAILABLE if meta["group"] == UNAVAILABLE else True, tightest_limits_at_start_and_end=limits, samples_with_something_unavailable=hidden, samples=len(rows), streams=sum(len(row["streams"]) for row in rows if row["repetition"]), server=meta["original"], servers_given=meta["servers_given"], **meta["run"])


def infinite(name):
    raise Refused("the record has a number that is not finite")


def written(text, **style):
    """A value whose text is just what this driver writes for it: no second key of a name, and nothing beside it."""
    value = json.loads(text, parse_constant=infinite)
    require(json.dumps(value, **style) == text, "a file of the record is not written as this driver writes it")
    return value


@refusing
def replay(directory):
    require((directory / "end.json").is_file(), "the run did not end")
    samples = sha256(directory / "samples.jsonl")
    texts = {name: (directory / name).read_bytes().decode("ascii") for name in ("metadata.json", "samples.jsonl", "end.json")}
    require(all(text.endswith("\n") for text in texts.values()), "a file of the record is not written as this driver writes it")
    rows = [written(line, separators=(",", ":")) for line in texts["samples.jsonl"][:-1].split("\n")]
    found = accept(written(texts["metadata.json"][:-1], indent=2), rows, (directory / "summary.md").read_text(), written(texts["end.json"][:-1]), samples)
    print(json.dumps(dict(found, samples_sha256=samples)))


def main(arguments=None):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+", metavar="PATH", help="the server and a new directory. With --persistent also four equal servers and the directory")
    parser.add_argument("--persistent", action="store_true", help="connections that stay open, with four copies of the server or four servers that are the same")
    parser.add_argument("--replay", action="store_true", help="compute the saved run of open connections in the one directory given again")
    parser.add_argument("--provenance", type=Path, help="lines of name=value about the build, kept as declared and not checked")
    args = parser.parse_args(arguments)
    *servers, directory = args.paths
    if len(servers) not in ((0,) if args.replay else (1, len(COPIES)) if args.persistent else (1,)) or args.replay and args.persistent:
        parser.error("needs one server and a directory, --persistent one or four servers and a directory, --replay a directory")
    if args.replay:
        replay(directory)
        return
    require(not directory.exists(), f"{directory} exists already")
    require(not directory.with_name(directory.name + "-logs").exists(), f"{directory}-logs exists already")
    try:
        declared = h.provenance(args.provenance.read_text()) if args.provenance else {}
    except h.Failure:
        raise Refused("what is declared about the build is malformed or repeated") from None
    if not args.persistent:
        run(list(calibration()), {"ordinary": servers[0].resolve()}, directory, sha256(servers[0]), declared)
        return
    require(len({sha256(path) for path in servers}) == 1, "the four servers are not one and the same")
    copies = directory.with_name(directory.name + "-copies")
    copies.mkdir()
    try:
        origins = servers * len(COPIES) if len(servers) == 1 else servers
        run(list(persistent()), {arm: Path(shutil.copy(path, copies / arm)).resolve() for arm, path in zip(COPIES, origins)}, directory, sha256(servers[0]), declared, len(servers))
    finally:
        # A failed sample ends the run. What was measured until then, and the failure, are still summed up.
        if (directory / "samples.jsonl").exists():
            with (directory / "samples.jsonl").open() as stream:
                (directory / "summary.md").write_text(summary(list(map(json.loads, stream))))
    replay(directory)


if __name__ == "__main__":
    main()
