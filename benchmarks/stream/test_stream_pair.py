"""Tests of the stream comparison. Each check of a record is shown to refuse a planted change."""

import contextlib
import copy
import hashlib
import io
import json
import lzma
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stream_pair as pair
import test_stream_build as builds
from stream_pair import ARMS, CELLS, WORKLOADS, build_of

SEED = "0123456789abcdef"
RULE = "------ ----------- ----------- --------- --------- ----------------"


def strace(errors=3, **calls):
    """A table as strace 6 writes it. Each call of the first takes 2 microseconds, of the next 3 and so on, and the first has errors."""
    rows = [(count * (2 + place), 2 + place, count, errors if not place else 0, name) for place, (name, count) in enumerate(calls.items())]
    spent = sum(row[0] for row in rows)
    rows = [*rows, (spent, spent // sum(calls.values()), sum(calls.values()), errors, "total")]
    lines = [f"{100 * part / spent:6.2f} {part / 1e6:11.6f} {each:11} {count:9} {wrong or '':9} {name}" for part, each, count, wrong, name in rows]
    return "\n".join(["% time     seconds  usecs/call     calls    errors syscall", RULE, *lines[:-1], RULE, lines[-1], ""])


def record(workload, requests, clients=16, salt="", slower=1.0, **reading):
    """A client's record of a perfect phase. Its latencies depend on the salt."""
    design = WORKLOADS[workload]
    start = int(hashlib.sha256(salt.encode()).hexdigest()[:6], 16) % 100_000
    least = 30_000_000 if design["units"] else 3_000_000
    latency = [int(slower * (least + start + 7 * index)) for index in range(requests)]
    elapsed = sum(latency) // clients + max(latency)
    return dict(
        workload=workload, clients=clients, requests_per_connection=design["batch"], units_per_request=design["units"],
        wire_bytes_per_unit=design["unit_bytes"], wire_bytes_per_response=design["response_bytes"], exit_code=0, offered_requests=requests,
        offered_units=requests * design["units"], completed_requests=requests, received_units=requests * design["units"],
        unattempted_requests=0, connections=requests // design["batch"], **(dict(read_bytes=65536, pause_ns=0, receive_buffer=0) | reading), errors={}, details=[], elapsed_ns=elapsed,
        client_cpu_ns=elapsed, latency_ns=latency)


def kernel(**counted):
    before = dict.fromkeys(pair.COUNTERS, 7)
    return dict(before=before, after={name: value + counted.get(name, 0) for name, value in before.items()})


class Machine:
    """A stand-in for the runner: a clock, and samples that take time on it."""

    def __init__(self, slower=lambda arm, cell: 1.0, spoil=lambda row, number: None):
        self.now, self.count, self.fresh, self.slower, self.spoil = 100.0, 0, 0, slower, spoil

    def clock(self):
        self.now += 0.001
        return self.now

    def renew(self):
        self.fresh += 1
        return {name: Path(name) for name in ("client", *ARMS)}

    def sample(self, binaries, arm, workload, log, plan, clients):
        self.count += 1
        log.write_text("")
        warm_up, requests = plan["warm_up"], plan["measurement"]
        slower = self.slower(arm, f"{workload}-{clients}")
        measured = record(workload, requests, clients, salt=f"{self.count}", slower=slower)
        seconds = measured["elapsed_ns"] / 1e9
        begin = self.clock()
        row = dict(
            server=dict(listen_queue=dict(waiting=0, limit=128), before=dict(ticks=50, seconds=begin),
                        after=dict(ticks=50 + int(250 * seconds * slower), seconds=begin + seconds + 0.001), peak_rss_kib=20480, end_rss_kib=20000,
                        submitted_units=(warm_up + requests) * WORKLOADS[workload]["units"], exit_code=0),
            error=None, warm_up=record(workload, warm_up, clients, salt=f"warm-up {self.count}"), measurement=measured, kernel=kernel(RetransSegs=2))
        # The server used half a second before the measurement, so the sample has time for that too.
        self.now = begin + seconds + row["warm_up"]["elapsed_ns"] / 1e9 + 0.51
        self.spoil(row, self.count)
        return row


PAIRS = {identical: {arm: builds.pair_of(arm, server="server" if identical or build_of(arm) == "base" else "faster") for arm in ARMS} for identical in (True, False)}
RECORDS = {identical: {arm: found[0] for arm, found in pairs.items()} for identical, pairs in PAIRS.items()}
WITNESSES = {identical: {arm: lzma.compress(found[1].encode(), preset=0) for arm, found in pairs.items()} for identical, pairs in PAIRS.items()}
PROVENANCE = "pair source=dispatch\n" + "".join(f"{name}={value}\n" for name, value in pair.pinned_tools().items())


def metadata(identical=True):
    found = json.loads(json.dumps(RECORDS[identical]))
    return dict(run=dict(builds.RUN), revisions=dict(base="1" * 40, head="2" * 40), harness_commit="5" * 40, rattle_commit=builds.RATTLE,
                harness=pair.digests(pair.HARNESS), fixture=pair.digests(pair.FIXTURE), builds=found, provenance=pair.h2_pair.provenance(PROVENANCE),
                binaries={arm: dict(found[arm]["server"]) for arm in ARMS} | {"client": dict(bytes=1, sha256="c" * 64)}, identical_builds=identical,
                cpu_affinity=[0, 1, 2, 3], ticks_per_second=100, kernel_limits={"core/somaxconn": 4096, "ipv4/tcp_max_syn_backlog": 512})


def evidence(directory, identical=True):
    """What the workflow leaves in the directory before the samples."""
    (directory / "provenance.txt").write_text(PROVENANCE)
    for arm, found in RECORDS[identical].items():
        (directory / pair.stream_build.record_name(arm)).write_text(json.dumps(found))
        (directory / pair.stream_build.witness_name(arm)).write_bytes(WITNESSES[identical][arm])
    for name in pair.BUILD_LOGS:
        (directory / name).write_text(name)


TOKEN = f"123/1/{SEED}"


def slow_rows(full=30, **server):
    """Perfect runs of slow readers."""
    slow, design = pair.SLOW, WORKLOADS["slow"]
    pauses = design["response_bytes"] / slow["read_bytes"] * slow["pause_us"] * 1000 / 30_000_000
    return [dict(run=TOKEN, arm=arm, watched=dict(looks=50, seen=50, full=full, most=min(full, 9)), error=None, kernel=kernel(),
                 measurement=record("slow", slow["requests"], slow["clients"], salt=f"slow {arm}", slower=pauses, read_bytes=8192, pause_ns=1_000_000, receive_buffer=65536),
                 server=dict(exit_code=0, submitted_units=32 * 8192, peak_rss_kib=20480, end_rss_kib=20000, listen_queue=dict(waiting=0, limit=128),
                             before=dict(ticks=0, seconds=0.5), after=dict(ticks=32, seconds=4.5)) | server) for arm in pair.SLOW_ARMS]


def accepted(report):
    """What the caller of `gate` must name for this run."""
    kept = report["metadata"]
    return ["123", "1", "1" * 40, "2" * 40, builds.RATTLE, [kept["binaries"][arm]["sha256"] for arm in ARMS]]


def untraced(binaries, output, machine, run):
    return dict(available=False, reason="strace is not installed")


def logged(output):
    """The logs of the slow readers' servers."""
    for arm in pair.SLOW_ARMS:
        (output / f"slow-{arm}.stderr.log").write_text("")


def run(directory, machine, identical=True, slow=slow_rows, tracer=untraced):
    evidence(directory, identical)
    report = dict(schema_version=pair.SCHEMA, status="incomplete", reason=None, metadata=metadata(identical),
                  settings=pair.settings(8, SEED), samples=[], comparison=None, tracing=None, slow_readers=None)
    with contextlib.redirect_stderr(io.StringIO()) as errors:
        code = pair.measure(report, directory, machine.renew, machine.sample, tracer, machine.clock, lambda binaries, output, run: logged(output) or slow())
    return code, report, errors.getvalue()


class SavedRun(unittest.TestCase):
    control = 1024

    @classmethod
    def setUpClass(cls):
        # Four of the cells and a small control keep these tests quick.
        few = {name: CELLS[name] for name in ("raw-16", "lines-1", "long-64")}
        cls.small = mock.patch.dict(CELLS, few | {"plaintext-16": CELLS["plaintext-16"] | dict(requests=cls.control, warm_up=256)}, clear=True)
        cls.small.start()
        cls.folder = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.folder.name)
        cls.machine = Machine()
        cls.code, cls.report, cls.errors = run(cls.directory, cls.machine)
        cls.saved = (cls.directory / "results.json").read_text()

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()
        cls.small.stop()


class Schedule(unittest.TestCase):
    def test_every_block_is_balanced_and_cancels_drift(self):
        for number in range(40):
            order = list(pair.schedule(16, f"{number:016x}"))
            self.assertEqual(len(order), 16 * 4 * 10)
            self.assertEqual(len(set(order)), len(order))
            for block in range(4):
                for cell in CELLS:
                    rows = [[arm for repetition, name, arm in order if (repetition, name) == (wanted, cell)]
                            for wanted in range(block * 4 + 1, block * 4 + 5)]
                    self.assertEqual(sorted((arm, place) for row in rows for place, arm in enumerate(row)), sorted((arm, place) for arm in ARMS for place in range(4)))
                    self.assertEqual(sorted(follow for row in rows for follow in zip(row, row[1:])), sorted((a, b) for a in ARMS for b in ARMS if a != b))
                    for row in rows:
                        builds = [build_of(arm) for arm in row]
                        self.assertEqual((builds[0], builds[1]), (builds[3], builds[2]))
                        self.assertNotEqual(builds[0], builds[1])

    def test_a_cell_runs_in_one_piece(self):
        order = list(pair.schedule(8, SEED))
        for index in range(0, len(order), 4):
            self.assertEqual(len({entry[:2] for entry in order[index:index + 4]}), 1)

    def test_the_seed_decides_everything_that_is_shuffled(self):
        self.assertEqual(list(pair.schedule(16, SEED)), list(pair.schedule(16, SEED)))
        orders = [list(pair.schedule(16, f"{number:016x}")) for number in range(150)]
        self.assertEqual({order[0][2] for order in orders}, set(ARMS))
        self.assertEqual({order[0][1] for order in orders}, set(CELLS))
        # The order is fixed for good, so that an old run can be replayed.
        self.assertEqual(hashlib.sha256(json.dumps(orders[0]).encode()).hexdigest()[:16], ORDER)


class Design(unittest.TestCase):
    def test_each_stream_runs_with_one_sixteen_and_sixty_four_clients(self):
        self.assertEqual({(cell["workload"], cell["clients"]) for cell in CELLS.values()},
                         {(workload, clients) for workload in ("raw", "lines", "long") for clients in (1, 16, 64)} | {("plaintext", 16)})
        for name, cell in CELLS.items():
            self.assertEqual(name, f"{cell['workload']}-{cell['clients']}")
            for requests in (cell["warm_up"], cell["requests"]):
                self.assertEqual(requests % (cell["clients"] * WORKLOADS[cell["workload"]]["batch"]), 0)


class Samples(SavedRun):
    def test_a_perfect_run_passes_with_every_sample(self):
        self.assertEqual((self.code, self.report["status"], self.errors), (0, "passed", ""))
        self.assertEqual(len(self.report["samples"]), 8 * 4 * 4)
        self.assertEqual(self.machine.fresh, 8)
        self.assertEqual(len((self.directory / "progress.jsonl").read_text().splitlines()), 128)

    def refuse(self, change, reason, cell="raw-16"):
        row = copy.deepcopy(next(row for row in self.report["samples"] if row["cell"] == cell))
        pair.check_sample(row, self.report["metadata"])
        change(row)
        with self.assertRaisesRegex((ValueError, KeyError, TypeError), reason):
            pair.check_sample(row, self.report["metadata"])

    def test_every_planted_change_of_a_record_is_refused(self):
        def put(*path, value):
            def change(row):
                for name in path[:-1]:
                    row = row[name]
                row[path[-1]] = value(row[path[-1]]) if callable(value) else value
            return change
        less = lambda value: value - 1
        for path, value, reason in (
            (("error",), "Failure: no DONE within 120 seconds", "no DONE"),
            (("measurement",), None, "no record"), (("warm_up",), None, "no record"),
            (("measurement", "errors"), {"wrong bytes": 1}, "wrong bytes"), (("warm_up", "errors"), {"timeout": 1}, "timeout"),
            (("measurement", "errors"), {"cancelled": 1}, "cancelled"), (("measurement", "errors"), None, "client errors"),
            (("measurement", "workload"), "long", "workload"), (("measurement", "clients"), 8, "clients"),
            (("measurement", "requests_per_connection"), 2, "requests_per_connection"), (("measurement", "units_per_request"), 511, "units_per_request"),
            (("measurement", "wire_bytes_per_unit"), 71, "wire_bytes_per_unit"), (("measurement", "wire_bytes_per_response"), less, "wire_bytes_per_response"),
            (("measurement", "offered_requests"), less, "offered_requests"), (("measurement", "offered_units"), less, "offered_units"),
            (("measurement", "completed_requests"), less, "completed_requests"), (("measurement", "completed_requests"), 1024.0, "completed_requests"),
            (("measurement", "received_units"), less, "received_units"), (("measurement", "unattempted_requests"), 1, "unattempted"),
            (("measurement", "connections"), less, "connections"), (("measurement", "details"), ["reset"], "details"),
            (("measurement", "read_bytes"), 4096, "read_bytes"), (("measurement", "pause_ns"), 1000, "pause_ns"), (("warm_up", "receive_buffer"), 4096, "receive_buffer"),
            (("measurement", "latency_ns"), lambda values: values[1:], "latencies"), (("measurement", "latency_ns"), lambda values: [0, *values[1:]], "latencies"),
            (("measurement", "latency_ns"), None, "latencies are not"), (("measurement", "elapsed_ns"), None, "elapsed time or processor time"),
            (("measurement", "elapsed_ns"), float, "elapsed time or processor time"), (("server", "submitted_units"), float, "submitted"), (("started_seconds",), -1.0, "recorded times are impossible"),
            (("server", "before"), lambda found: found | dict(more=1), "processor time before"), (("server", "after"), {}, "processor time after"),
            (("measurement", "latency_ns"), lambda values: [str(values[0]), *values[1:]], "latencies"),
            (("measurement", "elapsed_ns"), 5, "elapsed time"), (("measurement", "elapsed_ns"), lambda value: value // 2, "do not fit"),
            (("measurement", "client_cpu_ns"), 0, "processor time"),
            (("server", "exit_code"), 1, "ended with 1"), (("server", "exit_code"), None, "ended with None"), (("server", "exit_code"), False, "ended with False"),
            (("server", "submitted_units"), less, "submitted"), (("server", "submitted_units"), None, "submitted None"),
            # The units of the warm-up are submitted too, and leaving them out must not pass.
            (("server", "submitted_units"), 1024 * 512, "submitted"),
            (("server", "after", "ticks"), 50, "no measurable"), (("server", "after", "ticks"), 40, "no measurable"),
            (("measurement", "exit_code"), 1, "exit_code"), (("warm_up", "exit_code"), 1, "exit_code"), (("measurement", "exit_code"), None, "exit_code"),
            (("measurement", "exit_code"), False, "exit_code"),
            # Each counter by itself: the difference of these is still a good one.
            *(((("server", when, "ticks"), value, f"processor time {when}") for when, value in (("before", -1), ("before", 1.5), ("before", True), ("before", None), ("after", 9999.5), ("after", "900")))),
            *(((("server", when, "seconds"), value, f"processor time {when}") for when in ("before", "after") for value in (math.nan, math.inf, -1.0, None, True, "1"))),
            (("server", "after", "ticks"), 10 ** 6, "server's processor time is more"), (("measurement", "client_cpu_ns"), lambda value: 5 * value, "client's processor time in the measurement is more"),
            (("warm_up", "client_cpu_ns"), lambda value: 9 * value, "client's processor time in the warm_up is more"), (("measurement", "client_cpu_ns"), lambda value: 3 * value, "server and the client together"),
            (("server", "end_rss_kib"), 20481, "memory"), (("server", "end_rss_kib"), None, "memory"), (("server", "peak_rss_kib"), 20480.0, "memory"),
            (("server", "listen_queue"), None, "not observed"), (("server", "listen_queue"), {}, "not observed"), (("server", "listen_queue", "limit"), None, "not observed"),
            (("server", "listen_queue", "waiting"), None, "not observed"), (("server", "listen_queue", "waiting"), 1, "impossible or too short"),
            (("server", "listen_queue", "limit"), 15, "too short for 16"), (("server", "listen_queue", "limit"), 4097, "impossible"),
            (("kernel",), {}, "not recorded"), (("kernel", "after"), {}, "not recorded"), (("kernel", "before"), lambda found: found | dict(other=1), "not recorded"),
            *(((("kernel", "after", name), 8, f"counted 1 {name}") for name in ("ListenOverflows", "ListenDrops", "TCPBacklogDrop", "TCPRcvQDrop"))),
            *(((("kernel", when, "RetransSegs"), value, "RetransSegs is unknown") for when in ("before", "after") for value in (None, 7.5, True, -1))),
            (("kernel", "after", "OutRsts"), 6, "OutRsts is unknown or impossible"),
            (("started_seconds",), math.nan, "recorded times are impossible"), (("finished_seconds",), math.inf, "recorded times are impossible"), (("finished_seconds",), 0, "recorded times are impossible"),
            (("warm_up", "elapsed_ns"), 10 ** 12, "shorter than its requests"),
            (("server", "peak_rss_kib"), 0, "memory"), (("server", "peak_rss_kib"), None, "memory"),
            (("server", "after", "seconds"), less, "window"), (("server", "before", "seconds"), lambda value: value - 50, "window"),
        ):
            with self.subTest(path=path, value=value):
                self.refuse(put(*path, value=value), reason)

    def test_the_first_invalid_sample_ends_the_run(self):
        def spoil(row, number):
            if number == 7:
                row["measurement"]["received_units"] -= 1
        with tempfile.TemporaryDirectory() as folder:
            code, report, errors = run(Path(folder), Machine(spoil=spoil))
            self.assertEqual((code, report["status"], len(report["samples"]), report["comparison"], report["tracing"]), (1, "failed", 7, None, None))
            self.assertIn(report["samples"][-1]["logs"], report["reason"])
            self.assertIn("received_units", errors)
            text = (Path(folder) / "summary.md").read_text()
            self.assertIn("**failed**", text)
            self.assertIn("There is no comparison", text)
            with self.assertRaisesRegex(ValueError, "did not pass"):
                pair.replay(Path(folder))

    def test_copies_that_cannot_be_renewed_end_the_run(self):
        machine = Machine()
        machine.renew = mock.Mock(side_effect=ValueError("a copy differs from its build"))
        with tempfile.TemporaryDirectory() as folder:
            code, report, _ = run(Path(folder), machine)
        self.assertEqual((code, report["samples"], report["reason"]), (1, [], "repetition 1: a copy differs from its build"))


class Metrics(SavedRun):
    control = 10240  # One sample of it supports P99.9.

    def test_a_percentile_needs_ten_observations_beyond_it(self):
        self.assertEqual(pair.rank([value * 1_000_000 for value in range(1, 1025)], 0.99), 1014)
        self.assertIsNone(pair.rank(list(range(1000)), 0.991))
        self.assertIsNone(pair.rank(list(range(1024)), 0.999))
        self.assertEqual(pair.rank([1_000_000] * 10000, 0.999), 1)
        self.assertIsNone(pair.rank([1_000_000] * 9999, 0.999))
        self.assertIsNone(pair.rank([], 0.5))

    def test_the_metrics_follow_from_a_known_sample(self):
        row = copy.deepcopy(next(row for row in self.report["samples"] if row["cell"] == "raw-16"))
        row["measurement"].update(elapsed_ns=2_000_000_000, client_cpu_ns=3_000_000_000)
        row["server"].update(before=dict(ticks=100, seconds=0), after=dict(ticks=500, seconds=2), peak_rss_kib=10240)
        found = pair.metrics(row, 4, 100)
        self.assertEqual(found["requests_per_second"], 512)
        self.assertEqual(found["units_per_second"], 512 * 512)
        self.assertEqual(found["server_cpu_us_per_request"], 4e6 / 1024)
        self.assertEqual(found["server_cpu_us_per_unit"], 4e6 / 1024 / 512)
        self.assertEqual((found["peak_rss_mib"], found["server_cpu_share"], found["client_cpu_share"]), (10, 0.5, 0.375))
        self.assertIsNone(found["p999_ms"])
        self.assertIs(found["client_limited"], False)
        row["measurement"]["client_cpu_ns"] = 4_000_000_001
        self.assertIs(pair.metrics(row, 4, 100)["client_limited"], True)
        # Both used little, so something else set the rate.
        row["measurement"]["client_cpu_ns"] = 2_700_000_000
        self.assertIs(pair.metrics(row, 4, 100)["client_limited"], True)
        # Sixteen clients cannot fill 17 CPUs and one cannot fill four, so only the client's own share counts for them.
        self.assertIs(pair.metrics(row, 17, 100)["client_limited"], False)
        row["cell"] = "lines-1"
        self.assertIs(pair.metrics(row, 4, 100)["client_limited"], False)
        self.assertIs(pair.metrics(row, 1, 100)["client_limited"], False)
        row["measurement"]["client_cpu_ns"] = 4_000_000_001
        self.assertIs(pair.metrics(row, 4, 100)["client_limited"], True)

    def test_no_processes_use_more_time_than_the_cpus_have(self):
        """On four CPUs with a hundred ticks a second, each difference of two readings may be six ticks too large."""
        machine = dict(cpu_affinity=[0, 1, 2, 3], ticks_per_second=100)

        def check(server, client, seconds=1.0, warm_up=0.1, elapsed=1.0, before=0, whole=3.0, warm_seconds=1.0):
            pair.check_capacity(dict(
                started_seconds=10.0, finished_seconds=10.0 + whole, warm_up=dict(client_cpu_ns=round(warm_up * 1e9), elapsed_ns=round(warm_seconds * 1e9)),
                measurement=dict(client_cpu_ns=round(client * 1e9), elapsed_ns=round(elapsed * 1e9)),
                server=dict(before=dict(ticks=before, seconds=11.5), after=dict(ticks=before + server, seconds=11.5 + seconds))), machine)
        for good in (dict(server=200, client=2.0), dict(server=400, client=0.1), dict(server=406, client=0.01), dict(server=12, client=3.99), dict(server=300, client=1.1199999), dict(server=6, client=4.0599999),
                     dict(server=100, client=1, warm_up=4.0599999), dict(server=600, client=2.1199999, seconds=2.0), dict(server=400, client=0.0, before=780, warm_up=0.3799999), dict(server=100, client=1.0, seconds=1.0, elapsed=1.0)):
            check(**good)
        for bad, reason in (
                (dict(server=300, client=3.0), "together"), (dict(server=300, client=1.1200001), "together"), (dict(server=301, client=1.12), "together"),
                (dict(server=407, client=0.01), "server's processor time is"), (dict(server=6, client=4.0600001), "client's processor time in the measurement"),
                (dict(server=100, client=1, warm_up=4.0600001), "client's processor time in the warm_up"), (dict(server=100, client=1, warm_up=0.5, warm_seconds=0.1), "client's processor time in the warm_up"),
                (dict(server=100, client=1.0, elapsed=1.0000001), "does not hold the requests"), (dict(server=400, client=0.0, before=781, warm_up=0.3800001), "whole sample"),
                (dict(server=100, client=1.0, before=2000), "whole sample")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, reason):
                check(**bad)
        # Another machine has other limits, and a run beside the samples is bound by them too.
        row = dict(measurement=dict(client_cpu_ns=3 * 10 ** 9, elapsed_ns=10 ** 9), server=dict(before=dict(ticks=0, seconds=0.0), after=dict(ticks=300, seconds=1.0)))
        with self.assertRaisesRegex(ValueError, "together"):
            pair.check_capacity(row, machine)
        pair.check_capacity(row, dict(cpu_affinity=list(range(6)), ticks_per_second=100))
        row["server"].update(before=None, after=None)
        pair.check_capacity(row, machine)
        with self.assertRaisesRegex(ValueError, "client's processor time in the measurement"):
            pair.check_capacity(row, dict(cpu_affinity=[0, 1], ticks_per_second=100))

    def test_nothing_is_compared_without_every_sample(self):
        rows = self.report["samples"]
        for found, repetitions in ((rows[:-1], 8), (rows[1:], 8), (rows, 12), (rows, 4)):
            with self.assertRaisesRegex(ValueError, "samples are missing"):
                pair.compare(found, repetitions)

    def test_a_plain_request_has_no_unit_and_a_supported_tail(self):
        found = next(row["metrics"] for row in self.report["samples"] if row["cell"] == "plaintext-16")
        self.assertIsNone(found["units_per_second"])
        self.assertIsNone(found["server_cpu_us_per_unit"])
        self.assertGreater(found["p999_ms"], found["p99_ms"])

    def test_the_summary_compares_only_supported_percentiles(self):
        # A sample of streams does not support P99.9, and one with a single client does not support P99.
        text = (self.directory / "summary.md").read_text()
        self.assertEqual((text.count("| P99.9 | "), text.count("| P99 | ")), (1, 3))

    def test_each_contrast_compares_the_right_arms(self):
        block = {arm: dict(p50_ms=2.0 ** power) for arm, power in {"base-1": 1, "base-2": 4, "head-1": 6, "head-2": 11}.items()}
        found = {name: value / math.log(2) for name, value in pair.contrast(block, "p50_ms").items()}
        self.assertEqual({name: round(value, 9) for name, value in found.items()}, dict(head_base=6, base_copies=3, head_copies=5))

    def test_a_slower_head_is_found_in_its_cell_only(self):
        slower = lambda arm, cell: 1.05 if build_of(arm) == "head" and cell == "lines-1" else 1.0
        with tempfile.TemporaryDirectory() as folder:
            code, report, _ = run(Path(folder), Machine(slower), identical=False)
            self.assertEqual(code, 0)
            pair.replay(Path(folder))
            with self.assertRaisesRegex(ValueError, "no A/A run"):
                pair.gate(Path(folder), *accepted(report))
            self.assertNotIn("same executable", (Path(folder) / "summary.md").read_text())
        for cell, found in report["comparison"].items():
            change = found["changes"]["p50_ms"]["head_base"]
            if cell == "lines-1":
                self.assertTrue(4 < change["low"] < change["high"] < 6)
                self.assertLess(found["changes"]["requests_per_second"]["head_base"]["high"], -4)
                self.assertGreater(found["changes"]["server_cpu_us_per_request"]["head_base"]["low"], 8)
            else:
                # The stand-in's latencies vary by up to 0.1 ms, which is more of a plain request than of a stream.
                band = 2 if cell == "plaintext-16" else 0.5
                self.assertTrue(-band < change["low"] < change["high"] < band)
            self.assertGreater(found["changes"]["p50_ms"]["resolution_percent"], 0)

    def test_a_limited_client_withholds_what_its_pace_decides(self):
        def spoil(row, number):
            if number == 3:
                # Together the two still fit into four CPUs.
                row["measurement"]["client_cpu_ns"] *= 2
                row["server"]["after"]["ticks"] = 50 + int(180 * row["measurement"]["elapsed_ns"] / 1e9)
        with tempfile.TemporaryDirectory() as folder:
            code, report, _ = run(Path(folder), Machine(spoil=spoil))
            text = (Path(folder) / "summary.md").read_text()
        self.assertEqual(code, 0)
        limited = [name for name, found in report["comparison"].items() if found["client_limited_samples"]]
        self.assertEqual(limited, [report["samples"][2]["cell"]])
        # The file for programs withholds the same as the summary, and says so.
        for name, found in report["comparison"].items():
            paced = {"requests_per_second", "p50_ms", "p95_ms", "p99_ms", "p999_ms"}
            self.assertEqual((found["eligible"], set(found["withheld"]), bool(paced & set(found["changes"]))),
                             (False, paced, False) if name in limited else (True, set(), True))
            self.assertLessEqual({"server_cpu_us_per_request", "peak_rss_mib"}, set(found["changes"]))
        self.assertEqual(text.count("only describe these runs. They rank nothing"), 1)
        self.assertEqual(text.count("The load client may have limited 1 of 32 samples"), 1)
        self.assertEqual(text.count("No sign that the load client limited one of 32 samples"), 3)
        for name in ("Requests/s", "P50", "P95"):
            rows = [line for line in text.splitlines() if line.startswith(f"| {name} | ")]
            self.assertEqual((len(rows), sum(line.count("not compared") == 4 for line in rows)), (4, 1), name)
        for name in ("Server CPU/request", "Peak memory"):
            self.assertNotIn(f"| {name} | not compared", text)


class Report(SavedRun):
    def test_the_summary_states_what_it_is(self):
        text = (self.directory / "summary.md").read_text()
        for part in ("the same executable, byte for byte", "Unavailable: strace is not installed", "opening and ending", SEED, "512 units of 1,039 bytes",
                     "Resolution", "1,024 requests in each sample", "320 requests in each sample", "short lines, 1 client\n", "line, 64 clients\n",
                     "Slow readers, in a separate run", "| 30 of 50 | 9 |", "- Run: `123`, attempt `1`.", "RetransSegs 256,", "ListenDrops 0,", "no axiom; log `",
                     "no proof that the client was the limit", "from the dial to the end of the input"):
            self.assertIn(part, text)

    def traced(self, folder, spoil=lambda row, name: None, table=strace):
        """A run with a stand-in for strace, whose tables are real files."""
        calls = []

        def sampler(binaries, arm, workload, log, plan, clients, tracer):
            requests, = plan.values()
            server = dict(slow_rows()[0]["server"], submitted_units=requests * WORKLOADS[workload]["units"])
            calls.append((workload, arm, requests, bool(tracer), log.name))
            if tracer:
                self.assertEqual(tracer[:4], ("/usr/bin/strace", "-f", "-c", "-o"))
                self.assertFalse(Path(tracer[4]).exists())
                Path(tracer[4]).write_text(table(sendto=70 + 1536 * requests, futex=40))
                server.update(before=None, after=None)
                del server["peak_rss_kib"], server["end_rss_kib"]
            log.write_text("")
            measured = record(workload, requests, clients, salt=f"trace {len(calls)}")
            row = dict(error=None, measurement=measured | dict(elapsed_ns=measured["elapsed_ns"] * (5 if tracer else 1)), kernel=kernel(),
                       server=server)
            spoil(row, log.name)
            return row
        def find(output):
            (output / pair.PROBE).write_text("a table")
            return ("/usr/bin/strace", "strace -- version 6.8"), None
        code, report, errors = run(folder, Machine(), tracer=lambda binaries, output, machine, token: pair.trace(binaries, output, machine, token, sampler, find))
        return code, report, errors, calls

    def test_system_calls_come_from_the_difference_of_two_traces(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            code, report, errors, calls = self.traced(folder)
            self.assertEqual((code, errors), (0, ""))
            found = report["tracing"]
            self.assertEqual((found["available"], len(calls), len({call[4] for call in calls})), (True, 4 * 2 * 3, 4 * 2 * 3))
            self.assertEqual([call[2:4] for call in calls[:3]], [(64, True), (128, True), (128, False)])
            self.assertEqual(found["results"][0]["calls_per_request"], {"futex": 0, "sendto": 1536})
            self.assertTrue(4 < found["results"][0]["elapsed_factor"] < 6)
            self.assertIn("| raw | base | 1,536.0 | 3.00 | sendto 1,536.0, futex 0.0 | 5.0 |", (folder / "summary.md").read_text())
            pair.replay(folder)
            before = json.dumps(report)
            for change, reason in (
                    (lambda rows: rows[0]["calls_per_request"].update(sendto=1), "two traces"), (lambda rows: rows[3].update(elapsed_factor=1.0), "two traces"),
                    (lambda rows: rows[2].update(requests=5), "two traces"), (lambda rows: rows.pop(), "every workload and build"), (lambda rows: rows.reverse(), "every workload and build"),
                    (lambda rows: rows[1]["runs"].pop("untraced"), "three runs"), (lambda rows: rows[1]["runs"]["once"]["measurement"].update(received_units=1), "received_units"),
                    (lambda rows: rows[1]["runs"]["once"]["measurement"].update(exit_code=1), "exit_code"), (lambda rows: rows[1]["runs"]["twice"]["server"].update(exit_code=1), "ended with 1"),
                    (lambda rows: rows[1]["runs"]["twice"].update(error="Failure: x"), "Failure: x"),
                    (lambda rows: rows[1]["runs"]["once"].update(run="124/1/" + SEED), "that of another run"), (lambda rows: rows[1]["runs"]["untraced"].update(run=None), "that of another run"),
                    (lambda rows: (rows[0].update(runs=rows[1]["runs"]), rows[1].update(runs=json.loads(before)["tracing"]["results"][0]["runs"])), "trace-raw-base-1-once is that of trace-raw-head-1-once"),
                    (lambda rows: rows[1]["runs"]["once"]["server"].update(before=dict(ticks=1, seconds=1.0)), "processor time of its tracer"),
                    (lambda rows: rows[1]["runs"]["once"]["server"].update(peak_rss_kib=1, end_rss_kib=1), "not that of a traced run"),
                    (lambda rows: rows[1]["runs"]["untraced"]["server"].update(before=None, after=None), "NoneType"),
                    (lambda rows: rows[1]["runs"]["once"]["kernel"]["after"].update(ListenDrops=9), "counted"),
                    (lambda rows: rows[1]["runs"]["untraced"]["server"]["after"].update(ticks=99999), "server's processor time is more"),
                    (lambda rows: rows[1]["runs"]["once"]["measurement"].update(client_cpu_ns=10 ** 12), "client's processor time in the measurement"),
                    (lambda rows: rows[1]["runs"].update(untraced=rows[0]["runs"]["untraced"]), "two traces|is a copy")):
                with self.subTest(reason=reason), self.assertRaisesRegex((ValueError, TypeError), reason):
                    damaged = json.loads(json.dumps(report))
                    change(damaged["tracing"]["results"])
                    pair.recompute(damaged, folder)
            # A short run without a tracer may use less than a tick, and a retransmission there disturbs no comparison.
            short = json.loads(json.dumps(report))
            short["tracing"]["results"][1]["runs"]["untraced"]["server"]["after"]["ticks"] = 0
            short["tracing"]["results"][1]["runs"]["untraced"]["kernel"]["after"]["TCPRcvQDrop"] = 9
            pair.recompute(short, folder)
            short["tracing"]["clients"] = 5
            with self.assertRaisesRegex(ValueError, "neither there nor unavailable"):
                pair.recompute(short, folder)
            # Which files a run has follows from its report. So a traced run cannot be passed off as one without a tracer.
            for change, reason in ((lambda: (folder / "trace-raw-base-1-once.stderr.log").unlink(), "missing: .*trace-raw-base-1-once.stderr.log"),
                                   (lambda: (folder / "trace-raw-base-1-once.stderr.log").write_text(""), None), (lambda: (folder / pair.PROBE).unlink(), "missing: .*trace-probe"),
                                   (lambda: (folder / pair.PROBE).write_text(""), None), (lambda: (folder / "trace-raw-base-1-untraced.txt").write_text("x"), "belong to no run: .*untraced.txt"),
                                   (lambda: (folder / "trace-raw-base-1-untraced.txt").unlink(), None),
                                   (lambda: report.update(tracing=untraced(None, None, None, None)), "belong to no run: .*trace-"), (lambda: report.update(tracing=found), None)):
                change()
                pair.publish(report, folder)
                with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason) if reason else contextlib.nullcontext():
                    pair.replay(folder)
            # The tables are evidence too: another count in one of them is found, even with a hash that fits.
            table = folder / "trace-long-head-1-twice.txt"
            table.write_text(table.read_text().replace("sendto", "sendmsg"))
            pair.publish(report, folder)
            with self.assertRaisesRegex(ValueError, "two traces"):
                pair.replay(folder)

    def test_a_failure_under_strace_fails_the_run_and_is_not_unavailable(self):
        for change, reason in ((lambda row: row["measurement"].update(errors={"wrong bytes": 1}), "wrong bytes"), (lambda row: row["server"].update(exit_code=1), "ended with 1"),
                               (lambda row: row["server"].update(submitted_units=1), "submitted 1"), (lambda row: row.update(error="Failure: no DONE"), "no DONE")):
            for name in ("trace-lines-head-1-twice.stderr.log", "trace-lines-head-1-untraced.stderr.log"):
                with self.subTest(reason=reason, name=name), tempfile.TemporaryDirectory() as folder:
                    code, report, errors, _ = self.traced(Path(folder), lambda row, log: change(row) if log == name else None)
                    self.assertEqual((code, report["status"], report["comparison"], report["tracing"]), (1, "failed", None, None))
                    self.assertRegex(errors, f"system calls: .*{reason}")
                    self.assertNotIn("Unavailable: strace", (Path(folder) / "summary.md").read_text())
        with tempfile.TemporaryDirectory() as folder:
            code, report, errors, _ = self.traced(Path(folder), table=lambda **calls: strace(**calls)[:-40])
            self.assertEqual((code, report["status"]), (1, "failed"))
            self.assertIn("system calls: no whole table of system calls", errors)
        # Two equal tables are not those of two runs.
        with tempfile.TemporaryDirectory() as folder:
            code, report, errors, _ = self.traced(Path(folder), table=lambda **_: strace(sendto=5000, futex=40))
            self.assertEqual((code, report["status"]), (1, "failed"))
            self.assertIn("do not show more calls for more requests", errors)

    def test_only_a_strace_that_cannot_trace_is_unavailable(self):
        with tempfile.TemporaryDirectory() as name, mock.patch.object(pair.shutil, "which", return_value=None):
            folder = Path(name)
            self.assertEqual(pair.trace({}, folder, {}, TOKEN), dict(available=False, reason="strace is not installed"))

            def execute(command, **_):
                if command[1] == "--version":
                    return mock.Mock(stdout="strace -- version 6.8\n")
                if table is None:
                    raise subprocess.CalledProcessError(1, command)
                Path(command[4]).write_text(table)
            table = strace(sendto=9, futex=1)
            self.assertEqual(pair.tracer_of(folder, "/usr/bin/strace", execute), (("/usr/bin/strace", "strace -- version 6.8"), None))
            for table in (None, "", "strace: attach: Operation not permitted\n"):
                found, reason = pair.tracer_of(folder, "/usr/bin/strace", execute)
                self.assertIsNone(found)
                self.assertRegex(reason, "strace cannot trace on this machine: (CalledProcessError|ValueError)$")

    def test_only_a_whole_table_of_strace_counts(self):
        good, calls = strace(sendto=900, epoll_wait=70, futex=30), dict(sendto=900, epoll_wait=70, futex=30)
        self.assertEqual(pair.strace_calls(good), calls)
        self.assertEqual(pair.strace_calls(strace(errors=0, **calls)), calls)
        # A real table, of which every time is rounded.
        real = """% time     seconds  usecs/call     calls    errors syscall
------ ----------- ----------- --------- --------- ------------------
 91.81    3.917099        6627       591        14 futex
  7.70    0.328454          59      5525       107 recvfrom
  0.49    0.020966         113       185           sched_getaffinity
------ ----------- ----------- --------- --------- ------------------
100.00    4.266520         677      6301       121 total
"""
        self.assertEqual(pair.strace_calls(real.replace("4.266520", "4.266519")), dict(futex=591, recvfrom=5525, sched_getaffinity=185))
        lines = good.splitlines(keepends=True)
        # However much of the end or of the beginning is missing, nothing of it counts.
        for number in range(len(good)):
            with self.subTest(end=number), self.assertRaisesRegex(ValueError, "table"):
                pair.strace_calls(good[:number])
        for number in range(1, len(lines)):
            with self.subTest(start=number), self.assertRaisesRegex(ValueError, "table"):
                pair.strace_calls("".join(lines[number:]))
        for number in range(len(lines)):
            for text in ("".join(lines[:number] + lines[number + 1:]), "".join(lines[:number] + [lines[number]] * 2 + lines[number + 1:]),
                         "".join(lines[:number] + ["strace: Process 7 attached\n"] + lines[number:]), "".join(lines[:number] + ["\n"] + lines[number:])):
                with self.subTest(line=number), self.assertRaisesRegex(ValueError, "table"):
                    pair.strace_calls(text)
        total = lines[-1]
        for old, new, reason in (
                ("      900         3", "      901         3", "do not add up"), ("      900         3", "     -900         3", "malformed line"), ("      900         3", "    900.0         3", "malformed line"),
                ("      900         3", "        x         3", "malformed line"), ("         3 sendto", "         2 sendto", "do not add up"), ("         3 sendto", "         0 sendto", "malformed line"),
                ("         3 sendto", "        -3 sendto", "malformed line"), ("sendto", "futex", "each once"), ("sendto", "total", "each once"), ("sendto", "send to", "malformed line"), ("sendto", "", "malformed line"),
                ("sendto", "s" * 17, "each once"), (" total", " sum", "each once"), ("100.00", " 99.00", "do not add up"), ("0.001800", "0.001900", "do not add up"),
                ("0.001800           2", "0.001800           3", "do not fit together"), ("0.001800           2", "0.001800           0", "do not fit together"),
                ("0.001800", "0.0018000", "malformed line"), ("0.001800  ", "0.001800 ", "malformed line"), (" 84.", " 83.", "share of sendto"),
                (total, total.replace("      1000", "      1001"), "do not add up"), (total, total.replace("         3 total", "         4 total"), "do not add up"), (total, total * 2, "malformed|whole"), (total, total + "x", "whole table"),
                (total, total + strace(sendto=1), "malformed|whole"), ("syscall\n", "call\n", "whole table"), (RULE + "\n 8", "-\n 8", "whole table"), (RULE + "\n100", RULE + "-\n100", "whole table"),
                ("\n", "\r\n", "whole table")):
            with self.subTest(old=old, new=new):
                self.assertIn(old, good)
                with self.assertRaisesRegex(ValueError, reason):
                    pair.strace_calls(good.replace(old, new, 1) if old != "\n" else good.replace(old, new))
        # A call can't fail more often than it was made, and none is listed without a call.
        for text, reason in ((strace(errors=901, **calls), "do not fit together"), (strace(sendto=900, futex=0), "numbers of futex do not fit together"), (strace(sendto=900, futex=30).replace("       30", "        0").replace("      930", "      900"), "fit together|add up")):
            with self.assertRaisesRegex(ValueError, reason):
                pair.strace_calls(text)
        self.assertRaisesRegex(ValueError, "whole table", pair.strace_calls, "strace: attach: Operation not permitted\n")

    def test_slow_readers_run_once_with_each_copy(self):
        calls, done = [], {row["arm"]: row for row in slow_rows()}

        def sampler(binaries, arm, workload, log, plan, clients, tracer, reading, watch):
            calls.append((arm, workload, plan, clients, tracer, reading))
            if arm == "head-2":
                return dict(error="Failure: did not start", server={}, measurement=None)
            with watch(77) as watched:
                self.assertEqual(watched.tasks, Path("/proc/77/task"))
                watched.found = done[arm]["watched"]
            return {name: value for name, value in done[arm].items() if name not in ("run", "arm", "watched")}
        with mock.patch.object(pair.Watch, "look"):
            rows = pair.slow_readers({}, Path(), TOKEN, sampler)
        self.assertEqual([call[0] for call in calls], ["base-1", "head-1", "head-2", "base-2"])
        self.assertEqual(calls[0][1:], ("slow", dict(measurement=32), 16, (), ("-read-bytes=8192", "-pause=1000us", "-receive-buffer=65536")))
        self.assertEqual((rows[0], rows[3]), (done["base-1"], done["base-2"]))
        self.assertIsNone(rows[2]["watched"])
        with self.assertRaisesRegex(ValueError, "did not start"):
            pair.check_slow(rows, metadata(), TOKEN)

    def test_a_slow_stream_does_not_fit_into_a_send_buffer(self):
        self.assertGreater(WORKLOADS["slow"]["response_bytes"], 2 * 4 * 1024 * 1024)
        self.assertNotIn("slow", {cell["workload"] for cell in CELLS.values()})

    def test_slow_reader_cpu_below_one_tick_is_unavailable(self):
        rows = slow_rows()
        rows[0]["server"]["before"]["ticks"] = 32
        rows[1]["server"]["before"]["ticks"] = 31
        pair.check_slow(rows, metadata(), TOKEN)
        lines = pair.slow_summary(rows, 100)
        cpu = {line.split("|")[1].strip(): line.split("|")[4].strip() for line in lines if line.startswith("| ")}
        self.assertEqual(cpu[rows[0]["arm"]], "n/a")
        self.assertEqual(cpu[rows[1]["arm"]], "312.5")
        rows[0]["server"]["before"]["ticks"] = 33
        with self.assertRaisesRegex(ValueError, "no measurable processor time"):
            pair.check_slow(rows, metadata(), TOKEN)

    def test_slow_readers_are_checked_and_shown(self):
        report = json.loads(json.dumps(self.report))
        self.assertIn("| 10,000 | 20.000 | 30 of 50 | 9 |", pair.summary(report))
        none = pair.summary(report | dict(slow_readers=slow_rows(full=0)))
        self.assertIn("do not show backpressure", none)
        for row in report["slow_readers"][:1]:
            row["watched"].update(seen=0, full=0, most=0)
        blind = pair.summary(report)
        self.assertIn("does not show in which call every server's threads wait", blind)
        self.assertNotIn("do not show backpressure", blind + pair.summary(self.report))
        pair.check_slow(report["slow_readers"], report["metadata"], TOKEN)
        look = lambda **values: lambda rows: rows[0]["watched"].update(values)
        for change, reason in (
                (lambda rows: rows.pop(), "every copy"), (lambda rows: rows.clear(), "every copy"), (lambda rows: rows[1].update(arm="base-1"), "every copy"),
                (lambda rows: rows[2]["measurement"].update(received_units=1), "received_units"), (lambda rows: rows[2]["measurement"].update(pause_ns=0), "pause_ns"),
                (lambda rows: rows[2]["measurement"].update(workload="long"), "workload"), (lambda rows: rows[2]["measurement"].update(errors=dict(timeout=1)), "timeout"),
                (lambda rows: rows[2]["measurement"]["latency_ns"].__setitem__(0, 1_000_000), "faster than its pauses"),
                (lambda rows: rows[2]["measurement"].update(latency_ns=rows[1]["measurement"]["latency_ns"], elapsed_ns=rows[1]["measurement"]["elapsed_ns"]), "is a copy"),
                (lambda rows: rows[0]["server"].update(submitted_units=1), "submitted 1"), (lambda rows: rows[0]["server"].update(exit_code=1), "ended with 1"),
                (lambda rows: rows[0]["server"].update(peak_rss_kib=0), "memory"), (lambda rows: rows[0]["server"]["after"].update(ticks=-1), "processor time after"),
                (lambda rows: rows[2].update(run="124/1/" + SEED), "that of another run"), (lambda rows: rows[0]["server"].update(before=None), "NoneType"),
                (lambda rows: rows[0]["measurement"].update(exit_code=1), "exit_code"), (lambda rows: rows[0]["kernel"]["after"].update(ListenDrops=9), "ListenDrops"),
                (lambda rows: rows[0]["server"]["listen_queue"].update(limit=1), "too short"), (lambda rows: rows[0]["server"]["after"].update(ticks=99999), "more than its CPUs"),
                (lambda rows: rows[3].update(error="Failure: no DONE"), "no DONE"),
                *((look(**values), "impossible") for values in (dict(looks=0), dict(full=51), dict(most=17), dict(seen=29), dict(seen=51), dict(full=True, most=1),
                                                                dict(full=2.5), dict(most=1.5), dict(most=0), dict(full=0), dict(full=-1)))):
            with self.subTest(reason=reason), self.assertRaisesRegex((ValueError, TypeError), reason):
                damaged = json.loads(json.dumps(self.report))
                change(damaged["slow_readers"])
                pair.recompute(damaged, self.directory)

    def test_a_failure_with_slow_readers_fails_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            code, report, errors = run(Path(folder), Machine(), slow=lambda: slow_rows(exit_code=1))
            self.assertEqual((code, report["status"], report["comparison"], report["tracing"]), (1, "failed", None, None))
            self.assertIn("slow readers: the server ended with 1", errors)
            self.assertIn("slow readers: the server ended with 1", (Path(folder) / "summary.md").read_text())
            with self.assertRaisesRegex(ValueError, "did not pass"):
                pair.replay(Path(folder))

    def test_the_watch_sees_threads_that_wait_for_room(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(pair, "SENDING", "44"):
            for calls, seen, full in ((("44 0x4 0x7a", "44 0x5 0x7b\n", "45 0x6", "running"), True, 2), (("running", "45 0x4 0x44", "-1 0x44 0x0"), True, 0),
                                      (("running", "", "running 44"), False, 0)):
                for number in range(4):
                    (Path(folder) / str(number)).mkdir(exist_ok=True)
                    (Path(folder) / str(number) / "syscall").write_text(calls[number % len(calls)] if number < len(calls) else "running")
                watch = pair.Watch(1)
                watch.tasks = Path(folder)
                with watch:
                    time.sleep(0.05)
                looks = watch.found["looks"]
                self.assertGreater(looks, 1)
                self.assertEqual(watch.found, dict(looks=looks, seen=looks if seen else 0, full=looks if full else 0, most=full))
            # Without the number of the call on this kind of machine, a look says nothing.
            (Path(folder) / "0" / "syscall").write_text("44 0x4 0x7a")
            for number, seen in (("44", True), (None, False)):
                with mock.patch.object(pair, "SENDING", number):
                    watch = pair.Watch(1)
                    watch.tasks = Path(folder)
                    with watch:
                        time.sleep(0.03)
                self.assertGreater(watch.found["looks"], 0)
                self.assertEqual((watch.found["seen"] > 0, watch.found["full"] > 0), (seen, seen))

    @unittest.skipUnless(pair.SENDING and sys.platform == "linux", "only Linux shows the calls of a thread")
    def test_the_watch_tells_a_blocked_sender_from_a_blocked_reader(self):
        """With a real process, because the kernel decides what it shows."""
        child = ("import socket, sys\nlistener = socket.create_server(('127.0.0.1', 0))\nprint(listener.getsockname()[1], flush=True)\n"
                 "peer = listener.accept()[0]\npeer.sendall(bytes(32 << 20)) if sys.argv[1] == 'send' else peer.recv(1)\n")
        for what in ("send", "read"):
            with self.subTest(what=what), subprocess.Popen([sys.executable, "-I", "-c", child, what], stdout=subprocess.PIPE) as process:
                try:
                    with socket.create_connection(("127.0.0.1", int(process.stdout.readline())), 10):
                        time.sleep(0.3)
                        with pair.Watch(process.pid) as watch:
                            time.sleep(0.1)
                finally:
                    process.kill()
                looks = watch.found["looks"]
                self.assertGreater(looks, 2)
                self.assertEqual(watch.found, dict(looks=looks, seen=looks, full=looks if what == "send" else 0, most=int(what == "send")))


class Replay(SavedRun):
    def damaged(self, change, reason):
        """The report as it is changed, with progress.jsonl changed alike, so that only the other checks can find it."""
        report = json.loads(self.saved)
        change(report)
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name) / "run"
            shutil.copytree(self.directory, folder)
            (folder / "progress.jsonl").write_text("".join(
                json.dumps({name: value for name, value in row.items() if name != "metrics"}) + "\n" for row in report["samples"]))
            with self.assertRaisesRegex((ValueError, KeyError), reason):
                pair.recompute(report, folder)

    def changed(self, change, reason, rehash=True):
        """The directory as it is changed, with new hashes for it or the old ones."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name) / "run"
            shutil.copytree(self.directory, folder)
            change(folder)
            if rehash:
                (folder / "hashes.txt").write_text("".join(f"{pair.sha256(folder / name)}  {name}\n" for name in pair.kept_files(folder)))
            with self.assertRaisesRegex(ValueError, reason):
                pair.replay(folder)

    def test_a_good_run_passes_both_commands(self):
        run, attempt, base, head, rattle, servers = accepted(self.report)
        for command in (["replay", str(self.directory)], ["gate", str(self.directory), "--run-id", run, "--run-attempt", attempt, "--base", base, "--head", head,
                                                          "--rattle-commit", rattle, "--servers", *servers]):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(pair.main(command), 0)
            self.assertIn("128 samples agree", output.getvalue())
        kept = json.loads(output.getvalue().splitlines()[1])
        self.assertEqual((kept["accepted"], kept["id"], kept["attempt"], kept["servers"]["head-2"], kept["server_bytes"]), ("A/A", "123", "1", servers[3], 6))

    def test_the_gate_accepts_only_the_run_that_its_caller_names(self):
        good = accepted(self.report)
        pair.gate(self.directory, *good)
        for place, value, reason in ((0, "124", "the run are"), (1, "2", "the run are"), (2, "3" * 40, "the commits are"), (3, "3" * 40, "the commits are"),
                                     (4, "4" * 40, "the compiler are"), (5, [*good[5][:3], "f" * 64], "the servers are")):
            with self.subTest(place=place), self.assertRaisesRegex(ValueError, reason):
                pair.gate(self.directory, *good[:place], value, *good[place + 1:])
        with self.assertRaises(ValueError):
            pair.gate(self.directory, *good[:5], good[5][:3])
        # A local trial can be replayed, also without the logs of the workflow, but it is no hosted run even for a caller who names it.
        local, name = json.loads(self.saved.replace(TOKEN, f"{pair.LOCAL}/{pair.LOCAL}/{SEED}")), dict(id=pair.LOCAL, attempt=pair.LOCAL)
        local["metadata"]["run"] = name
        local["metadata"]["provenance"]["pair source"] = pair.LOCAL
        with tempfile.TemporaryDirectory() as folder:
            trial = Path(folder) / "run"
            shutil.copytree(self.directory, trial)
            for arm, found in local["metadata"]["builds"].items():
                found["run"] = name
                (trial / pair.stream_build.record_name(arm)).write_text(json.dumps(found))
            for path in ("progress.jsonl", "provenance.txt"):
                (trial / path).write_text((trial / path).read_text().replace(TOKEN, f"{pair.LOCAL}/{pair.LOCAL}/{SEED}").replace("source=dispatch", f"source={pair.LOCAL}"))
            for path in pair.BUILD_LOGS:
                (trial / path).unlink()
            pair.publish(local, trial)
            pair.replay(trial)
            with self.assertRaisesRegex(ValueError, "no hosted run"):
                pair.gate(trial, pair.LOCAL, pair.LOCAL, *good[2:])
        self.assertIn("a local trial, which is no evidence", pair.summary(local))

    def test_every_file_is_bound_to_the_run(self):
        line = lambda text: lambda folder: (folder / "hashes.txt").write_text(text((folder / "hashes.txt").read_text().splitlines(keepends=True)))
        for change, reason in (
                (line(lambda lines: "".join(lines[1:])), "exactly the files"), (line(lambda lines: "".join([*lines, lines[0]])), "malformed or repeated"),
                (line(lambda lines: "".join([*lines, "0" * 64 + "  other.txt\n"])), "exactly the files"), (line(lambda lines: "x" + "".join(lines)), "malformed or repeated"),
                (line(lambda lines: "".join([*lines, lines[0].replace(lines[0][:64], "0" * 64)])), "malformed or repeated"), (line(lambda lines: ""), "exactly the files"),
                (lambda folder: (folder / "extra.txt").write_text("x"), "exactly the files"), (lambda folder: (folder / "progress.jsonl").unlink(), "exactly the files"),
                (lambda folder: (folder / "build-head-1.json").unlink(), "exactly the files"), (lambda folder: (folder / "witness-head-1.json.xz").unlink(), "exactly the files"),
                *((lambda folder, name=name: (folder / name).write_text((folder / name).read_text() + " "), f"{name} does not have")
                  for name in ("results.json", "summary.md", "progress.jsonl", "provenance.txt", "build-base-2.json"))):
            with self.subTest(reason=reason):
                self.changed(change, reason, rehash=False)
        rows = lambda change: lambda folder: (folder / "progress.jsonl").write_text("".join(change((folder / "progress.jsonl").read_text().splitlines(keepends=True))))

        def swapped(folder):
            (folder / "build-base-1.json").write_text((folder / "build-base-2.json").read_text())

        def exchanged(folder):
            """The witness of another build, although it is a good one."""
            (folder / "witness-base-1.json.xz").write_bytes((folder / "witness-base-2.json.xz").read_bytes())
        for change, reason in (
                (exchanged, "the witness of base-1 gives another record"), (lambda folder: (folder / "witness-head-2.json.xz").write_bytes(b"x"), "the witness of head-2 cannot be read"), (lambda folder: (folder / "witness-base-2.json.xz").unlink(), "the witness of base-2 cannot be read"),
                (lambda folder: (folder / "summary.md").write_text("x"), "saved summary"), (rows(lambda lines: lines[1:]), "progress.jsonl does not"),
                (rows(lambda lines: [*lines, lines[-1]]), "progress.jsonl does not"), (rows(lambda lines: [lines[1], lines[0], *lines[2:]]), "progress.jsonl does not"),
                (rows(lambda lines: [lines[0].replace('"sequence": 1', '"sequence": 2'), *lines[1:]]), "progress.jsonl does not"),
                (lambda folder: (folder / "provenance.txt").write_text(PROVENANCE + "more=x\n"), "provenance.txt is not"), (swapped, "evidence of the build base-1"),
                *((lambda folder, name=name: (folder / name).write_text("x"), f"belong to no run: .*{name}") for name in (
                    "progress-2.jsonl", "build-head-3.json", "results-old.json", "trace-raw-base-1-once.txt", "raw-16-09-base-1.stderr.log")),
                *((lambda folder, name=name: (folder / name).unlink(), f"missing: .*{name}") for name in (
                    "raw-16-01-base-1.stderr.log", "slow-head-2.stderr.log", "fang-build.log", "go-build.log", "base-1-fang.txt")),
                (lambda folder: (folder / "link").symlink_to("summary.md"), "plain file")):
            with self.subTest(reason=reason):
                self.changed(change, reason, rehash="plain file" != reason)

    def test_missing_copied_reordered_and_edited_samples_are_refused(self):
        def swap(report):
            rows = report["samples"]
            rows[4], rows[5] = rows[5], rows[4]

        def twice(report):
            report["samples"][9] = report["samples"][8]

        def copied(report):
            rows = [row for row in report["samples"] if row["cell"] == "raw-16"][:2]
            first, second = sorted(rows, key=lambda row: row["measurement"]["elapsed_ns"])
            second["measurement"]["latency_ns"] = first["measurement"]["latency_ns"]
            second["metrics"] = pair.metrics(second, 4, 100)

        def overlap(report):
            row = report["samples"][6]
            row["started_seconds"] = report["samples"][5]["finished_seconds"] - 0.0005

        def sequence(report):
            report["samples"][3]["sequence"] = 5

        def warm_up(target, source):
            def change(report):
                rows = [row for row in report["samples"] if row["cell"] == "raw-16"]
                rows[1][target] = copy.deepcopy(rows[0][source])
            return change
        for change, reason in (
            (lambda report: report["samples"].pop(), "whole schedule"), (lambda report: report["samples"].pop(20), "whole schedule"),
            (lambda report: report["samples"].append(report["samples"][-1]), "whole schedule"), (swap, "whole schedule"), (twice, "whole schedule"),
            (copied, "is a copy"), (overlap, "recorded times"), (sequence, "recorded times"), (warm_up("warm_up", "warm_up"), "warm_up is a copy"),
            (lambda report: report["samples"][3].update(logs="other"), "recorded times"),
            (lambda report: report["samples"][3].update(run="124/1/" + SEED), "sample of another run"), (lambda report: report["samples"][3].pop("run"), "run"),
            (lambda report: report["metadata"]["run"].update(id="124"), "sample of another run"), (lambda report: report["metadata"]["run"].update(attempt="2"), "sample of another run"),
            (lambda report: report["samples"][11]["measurement"]["latency_ns"].__setitem__(-1, 31_000_000), "do not follow from the sample|does not follow from the samples|do not fit"),
            (lambda report: report["samples"][11]["server"]["after"].update(ticks=report["samples"][11]["server"]["after"]["ticks"] + 1), "saved metrics"),
            (lambda report: report["samples"][11]["measurement"].update(received_units=3), "received_units"),
        ):
            with self.subTest(reason=reason):
                self.damaged(change, reason)

    def test_what_is_derived_must_follow_from_the_samples(self):
        for change, reason in (
            (lambda report: report["samples"][2]["metrics"].update(p50_ms=1), "saved metrics"),
            (lambda report: report["comparison"]["raw-16"]["changes"]["p50_ms"]["head_base"].update(percent=-3.0), "saved comparison"),
            (lambda report: report["comparison"]["raw-16"].update(client_limited_samples=2), "saved comparison"),
            (lambda report: report["comparison"]["raw-16"]["changes"]["p50_ms"]["head_base"].update(higher=8, lower=0), "saved comparison"),
            (lambda report: report["comparison"]["raw-16"]["changes"]["p50_ms"]["base_copies"].update(tied=1), "saved comparison"),
            (lambda report: report["comparison"]["raw-16"].update(eligible=False), "saved comparison"),
            (lambda report: report["comparison"]["raw-16"].update(withheld=["p50_ms"]), "saved comparison"),
            (lambda report: report["metadata"].update(identical_builds=False), "wrongly"),
            (lambda report: report["metadata"]["binaries"]["base-2"].update(sha256="d" * 64), "two builds of the base commit differ"),
            (lambda report: report["metadata"]["binaries"]["base-2"].update(sha256="a"), "no size and SHA-256"), (lambda report: report["metadata"]["binaries"]["client"].update(bytes=0), "no size and SHA-256"),
            (lambda report: report["metadata"]["binaries"].pop("client"), "client and the four builds"),
            (lambda report: [image.update(bytes=7) for image in report["metadata"]["binaries"].values()], "not the server that its build made"),
            (lambda report: report["metadata"].update(cpu_affinity=[]), "CPUs of the run"), (lambda report: report["metadata"].update(cpu_affinity=[0, 0]), "CPUs of the run"),
            (lambda report: report["metadata"].update(cpu_affinity=[0, True]), "CPUs of the run"), (lambda report: report["metadata"].update(ticks_per_second=0), "ticks of a second"),
            (lambda report: report["metadata"].update(ticks_per_second=100.0), "ticks of a second"), (lambda report: report["metadata"]["kernel_limits"].update({"core/somaxconn": None}), "limit of a listener"),
            (lambda report: report["metadata"]["run"].update(id=None), "the run is"), (lambda report: report["metadata"]["run"].update(id=pair.LOCAL), "the run is"),
            (lambda report: report["metadata"]["provenance"].update({"pair source": pair.LOCAL}), "the provenance is"),
            (lambda report: report["metadata"]["revisions"].update(head="1" * 40), "must differ"), (lambda report: report["metadata"]["revisions"].update(head="main"), "head commit"),
            (lambda report: report["metadata"].update(harness_commit=None), "harness commit"), (lambda report: report["metadata"].update(rattle_commit="x"), "Rattle commit"),
            (lambda report: report["metadata"]["provenance"].pop("bazel"), "the provenance is"), (lambda report: report["metadata"]["provenance"].update(bazel="bazel 1.0.0"), "version of bazel"), (lambda report: report["metadata"]["provenance"].update(go="go1"), "version of go"),
            (lambda report: report["metadata"]["harness"].update({"controlled.py": "0" * 64}), "harness that measured"), (lambda report: report["metadata"]["fixture"].popitem(), "fixture that measured"),
            (lambda report: report["metadata"]["builds"].pop("head-2"), "four builds"), (lambda report: report["metadata"]["builds"]["head-2"].update(log_sha256="0" * 64), "build head-2 is not that"),
            (lambda report: report["metadata"]["builds"]["head-2"].update(log_sha256=report["metadata"]["builds"]["head-1"]["log_sha256"]), "copy of another"),
            (lambda report: report["metadata"]["provenance"].update(more="x"), "the provenance is"), (lambda report: report["metadata"]["provenance"].update({"pair source": "pull request"}), "provenance.txt is not"),
            (lambda report: report["tracing"].update(reason="no luck"), "without a reason"), (lambda report: report["tracing"].update(available=None), "neither there nor unavailable"),
            (lambda report: report["tracing"].update(results=[]), "without a reason"), (lambda report: report["metadata"]["binaries"]["client"].update(more=1), "no size and SHA-256"),
            (lambda report: report["comparison"]["raw-16"]["changes"]["p50_ms"]["head_base"].update(higher=report["comparison"]["raw-16"]["changes"]["p50_ms"]["head_base"]["higher"] + 1), "saved comparison"),
            (lambda report: report["settings"].update(seed="f" * 16), "whole schedule"),
            (lambda report: report["settings"]["cells"]["raw-16"].update(clients=8), "another design"), (lambda report: report["settings"]["slow_readers"].update(pause_us=0), "another design"), (lambda report: report["settings"].update(repetitions=4), "another design"),
            (lambda report: report.update(schema_version=0), "another report format"),
            (lambda report: report["samples"][0].pop("server"), "server"),
        ):
            with self.subTest(reason=reason):
                self.damaged(change, reason)


class Builds(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.originals = {name: self.directory / name for name in ("client", *ARMS)}
        for name, path in self.originals.items():
            path.write_bytes(build_of(name).encode())
        self.images = pair.controlled.run.binary_identity(self.originals)
        self.copies = self.directory / "copies"
        self.copies.mkdir()

    def test_two_builds_of_a_commit_must_be_identical(self):
        self.assertIs(pair.same_builds(self.images), False)
        self.images["head-1"] = self.images["head-2"] = self.images["base-1"]
        self.assertIs(pair.same_builds(self.images), True)
        for arm in ("base-2", "head-1"):
            with self.assertRaisesRegex(ValueError, f"two builds of the {build_of(arm)} commit differ"):
                pair.same_builds(self.images | {arm: dict(sha256="0")})

    def test_every_renewal_makes_new_separate_files(self):
        first = pair.renew(self.originals, self.copies, self.images)
        before = {arm: first[arm].stat().st_ino for arm in ARMS}
        held = [first[arm].open("rb") for arm in ARMS]
        second = pair.renew(self.originals, self.copies, self.images)
        for file in held:
            file.close()
        self.assertTrue(all(second[arm].stat().st_ino != before[arm] for arm in ARMS))
        self.assertEqual(second["client"], self.originals["client"])
        # Two arms that are one file on the disk are refused, although their bytes are right.
        self.originals["base-2"] = self.originals["base-1"]
        with mock.patch.object(pair.shutil, "copy", side_effect=lambda source, target: target.hardlink_to(source)), self.assertRaisesRegex(ValueError, "two arms share a file"):
            pair.renew(self.originals, self.copies, self.images)
        self.originals["head-2"].write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "a copy differs"):
            pair.renew(self.originals, self.copies, self.images)

    def test_the_command_refuses_a_bad_request(self):
        output = self.directory / "output"
        output.mkdir()
        good = ["measure", "--base", "1" * 40, "--head", "2" * 40, "--rattle-commit", builds.RATTLE, "--bin-dir", str(self.directory), "--output", str(output)]

        def refused(arguments, reason):
            with contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                pair.main(arguments, sampler=mock.Mock(side_effect=AssertionError))
            self.assertIn(reason, errors.getvalue())
        refused([*good[:4], "1" * 40, *good[5:]], "must differ")
        refused([*good[:4], "main", *good[5:]], "full lowercase commit hash")
        refused([*good, "--repetitions", "12"], "invalid choice")
        refused([*good, "--seed", "xyz"], "16 hexadecimal digits")
        refused(good, "provenance.txt")
        evidence(output)
        (output / "build-head-2.json").unlink()
        refused(good, "build-head-2.json")
        evidence(output)
        (output / "witness-head-2.json.xz").write_bytes(WITNESSES[True]["base-1"])
        refused(good, "the witness of head-2 gives another record")
        evidence(output)
        (output / "progress.jsonl").write_text("")
        refused(good, "already holds a run")
        (output / "progress.jsonl").unlink()
        (output / "results.json").write_text("")
        refused(good, "already holds a run")
        (output / "results.json").unlink()
        hosted = dict(GITHUB_SHA="5" * 40, GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1")
        with mock.patch.dict(pair.os.environ, hosted):
            refused(good, "is not the server that its build made")
        with mock.patch.dict(pair.os.environ, hosted | dict(GITHUB_RUN_ATTEMPT="2")):
            refused(good, "was built in another run")
        with mock.patch.dict(pair.os.environ):
            pair.os.environ.pop("GITHUB_SHA", None)
            refused(good, "harness commit is None")
        self.originals["base-2"].write_bytes(b"other")
        refused(good, "two builds of the base commit differ")


class Client(unittest.TestCase):
    def client(self, *lines, code=0):
        """A client that prints these lines, waiting for the start after the first, and ends with this code."""
        program = f"import sys\nprint({lines[0]!r}, flush=True)\nsys.stdin.readline()\nprint({chr(10).join(lines[1:])!r}, flush=True)\nsys.exit({code})\n"
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "client"
            script.write_text(f"#!{sys.executable} -I\n{program}")
            script.chmod(0o755)
            return pair.run_client(script, 1, "raw", 1, 1, subprocess.DEVNULL, lambda: None, lambda: None)

    def test_a_client_that_says_nothing_or_something_else_is_a_failure(self):
        with self.assertRaisesRegex(pair.Failure, "'STARTED' instead of READY"):
            self.client("STARTED", "DONE", "{}")
        with self.assertRaisesRegex(pair.Failure, "'STOPPED' instead of DONE"):
            self.client("READY", "STOPPED", "{}")
        with subprocess.Popen([sys.executable, "-I", "-c", "input()"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as silent:
            with self.assertRaisesRegex(pair.Failure, "no READY within 0.05 seconds"):
                pair.line_of(silent, "READY", 0.05)
            silent.stdin.write(b"\n")

    def pipe(self, raw, *, open_writer=False, polls=None):
        read, write = os.pipe()
        stdout = self.enterContext(os.fdopen(read, "rb", buffering=0))
        writer = self.enterContext(os.fdopen(write, "wb", buffering=0))
        writer.write(raw)
        if open_writer:
            guard = threading.Timer(2, writer.close)
            guard.start()
            self.addCleanup(guard.cancel)
        else:
            writer.close()
        return mock.Mock(stdout=stdout, poll=mock.Mock(return_value=None, side_effect=polls))

    def test_control_lines_need_a_newline_and_one_deadline(self):
        for word in ("READY", "DONE", "SUBMITTED"):
            with self.subTest(word=word):
                with self.assertRaisesRegex(pair.Failure, "EOF"):
                    pair.line_of(self.pipe(word.encode()), word, 1)
                with self.assertRaisesRegex(pair.Failure, "within"):
                    pair.line_of(self.pipe(word.encode(), open_writer=True), word, 0.02)
        with mock.patch.object(pair.time, "monotonic", side_effect=[0, 0.3, 0.6, 1.1]), self.assertRaisesRegex(pair.Failure, "within"):
            pair.line_of(self.pipe(b"READY\n"), "READY", 1)

    def test_ready_ports_and_process_exit(self):
        for number in (b"0", b"65536", b"+42", b"4 2", b"\xff", b""):
            with self.subTest(number=number), self.assertRaisesRegex(pair.Failure, "invalid"):
                pair.line_of(self.pipe(b"READY " + number + b"\n"), "READY", 1, port=True)
        for polls in ([1], [None, 0]):
            with self.subTest(polls=polls), self.assertRaisesRegex(pair.Failure, "exited"):
                pair.line_of(self.pipe(b"READY 12\n", polls=polls), "READY", 1, port=True)
        self.assertEqual(int(pair.line_of(self.pipe(b"READY 65535 \t\r\n"), "READY", 1, port=True)), 65535)
        self.assertEqual(int(pair.line_of(self.pipe(b"SUBMITTED 0\n", polls=[0]), "SUBMITTED", 1)), 0)

    def test_control_line_limits_preserve_the_next_record(self):
        exact = b"READY" + b" " * (128 - len(b"READY\n")) + b"\n"
        self.assertFalse(pair.line_of(self.pipe(exact), "READY", 1).strip())
        with self.assertRaisesRegex(pair.Failure, "exceeds"):
            pair.line_of(self.pipe(exact[:-1] + b" \n"), "READY", 1)
        client = self.pipe(b"DONE\n{}\n", polls=[0])
        self.assertEqual(pair.line_of(client, "DONE", 1), "")
        self.assertEqual(client.stdout.read(), b"{}\n")

    def test_the_exit_code_comes_from_the_process(self):
        self.assertEqual(self.client("READY", "DONE", '{"errors": {}}'), {"errors": {}, "exit_code": 0})
        self.assertEqual(self.client("READY", "DONE", '{"errors": {}}', code=3), {"errors": {}, "exit_code": 3})
        for text in ('{"errors": {}, "exit_code": 0}', "[]"):
            with self.assertRaisesRegex(pair.Failure, "not one"):
                self.client("READY", "DONE", text, code=1)

    def test_the_kernel_counters_are_all_read_or_unknown(self):
        found = pair.kernel_counters()
        self.assertEqual(set(found), set(pair.COUNTERS))
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(pair.kernel_counters(Path(folder)), dict.fromkeys(pair.COUNTERS))
        if sys.platform == "linux":
            self.assertTrue(all(pair.whole(value) for value in found.values()), found)


# The digest of the order for seed 0 and sixteen repetitions.
ORDER = "7364111be56227c6"

if __name__ == "__main__":
    unittest.main()
