"""Tests of the stream comparison. Each check of a record is shown to refuse a planted change."""

import contextlib
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stream_pair as pair
from stream_pair import ARMS, CELLS, WORKLOADS, build_of

SEED = "0123456789abcdef"
STRACE = """% time     seconds  usecs/call     calls    errors syscall
------ ----------- ----------- --------- --------- ----------------
 60.00    0.001000           1      {sendto}           sendto
 40.00    0.000500           2      {futex}         3 futex
------ ----------- ----------- --------- --------- ----------------
100.00    0.001500           1      1000         3 total
"""


def record(workload, requests, clients=16, salt="", slower=1.0, **reading):
    """A client's record of a perfect phase. Its latencies depend on the salt."""
    design = WORKLOADS[workload]
    start = int(hashlib.sha256(salt.encode()).hexdigest()[:6], 16) % 100_000
    least = 30_000_000 if design["units"] else 3_000_000
    latency = [int(slower * (least + start + 7 * index)) for index in range(requests)]
    elapsed = sum(latency) // clients + max(latency)
    return dict(
        workload=workload, clients=clients, requests_per_connection=design["batch"], units_per_request=design["units"],
        wire_bytes_per_unit=design["unit_bytes"], wire_bytes_per_response=design["response_bytes"] or 116, offered_requests=requests,
        offered_units=requests * design["units"], completed_requests=requests, received_units=requests * design["units"],
        unattempted_requests=0, connections=requests // design["batch"], **(dict(read_bytes=65536, pause_ns=0, receive_buffer=0) | reading), errors={}, details=[], elapsed_ns=elapsed,
        client_cpu_ns=elapsed, latency_ns=latency)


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
        warm_up, requests = plan["warm_up"], plan["measurement"]
        slower = self.slower(arm, f"{workload}-{clients}")
        measured = record(workload, requests, clients, salt=f"{self.count}", slower=slower)
        seconds = measured["elapsed_ns"] / 1e9
        begin = self.clock()
        row = dict(
            server=dict(listen_queue=dict(waiting=0, limit=128), before=dict(ticks=50, seconds=begin),
                        after=dict(ticks=50 + int(250 * seconds * slower), seconds=begin + seconds + 0.001), peak_rss_kib=20480, end_rss_kib=20000,
                        submitted_units=(warm_up + requests) * WORKLOADS[workload]["units"], exit_code=0),
            error=None, warm_up=record(workload, warm_up, clients), measurement=measured, kernel={})
        self.now = begin + seconds + 0.01
        self.spoil(row, self.count)
        return row


def metadata(identical=True):
    images = {arm: dict(bytes=1, sha256="a" * 64 if identical or build_of(arm) == "base" else "b" * 64) for arm in ARMS}
    return dict(revisions=dict(base="1" * 40, head="2" * 40), binaries=images | {"client": dict(bytes=1, sha256="c" * 64)},
                identical_builds=identical, cpu_affinity=[0, 1, 2, 3], ticks_per_second=100)


def slow_rows(full=30, **server):
    """Perfect runs of slow readers."""
    slow, design = pair.SLOW, WORKLOADS["slow"]
    pauses = design["response_bytes"] / slow["read_bytes"] * slow["pause_us"] * 1000 / 30_000_000
    return [dict(arm=arm, watched=dict(looks=50, seen=50, full=full, most=min(full, 9)), error=None,
                 measurement=record("slow", slow["requests"], slow["clients"], salt=arm, slower=pauses, read_bytes=8192, pause_ns=1_000_000, receive_buffer=65536),
                 server=dict(exit_code=0, submitted_units=32 * 8192, peak_rss_kib=20480, before=dict(ticks=0, seconds=0),
                             after=dict(ticks=32, seconds=1)) | server) for arm in pair.SLOW_ARMS]


def run(directory, machine, identical=True, slow=slow_rows):
    report = dict(schema_version=pair.SCHEMA, status="incomplete", reason=None, metadata=metadata(identical),
                  settings=pair.settings(8, SEED), samples=[], comparison=None, tracing=None, slow_readers=None)
    with contextlib.redirect_stderr(io.StringIO()) as errors:
        code = pair.measure(report, directory, machine.renew, machine.sample,
                            lambda binaries, output: dict(available=False, reason="strace is not installed"), machine.clock, lambda binaries, output: slow())
    return code, report, errors.getvalue()


class SavedRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Four of the cells and a small control keep these tests quick. One sample of the control still supports P99.9.
        few = {name: CELLS[name] for name in ("raw-16", "lines-1", "long-64")}
        cls.small = mock.patch.dict(CELLS, few | {"plaintext-16": CELLS["plaintext-16"] | dict(requests=10240, warm_up=256)}, clear=True)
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
        pair.check_sample(row)
        change(row)
        with self.assertRaisesRegex((ValueError, KeyError, TypeError), reason):
            pair.check_sample(row)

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
            (("measurement", "latency_ns"), lambda values: [str(values[0]), *values[1:]], "latencies"),
            (("measurement", "elapsed_ns"), 5, "elapsed time"), (("measurement", "elapsed_ns"), lambda value: value // 2, "do not fit"),
            (("measurement", "client_cpu_ns"), 0, "processor time"),
            (("server", "exit_code"), 1, "ended with 1"), (("server", "exit_code"), None, "ended with None"), (("server", "exit_code"), False, "ended with False"),
            (("server", "submitted_units"), less, "submitted"), (("server", "submitted_units"), None, "submitted None"),
            # The units of the warm-up are submitted too, and leaving them out must not pass.
            (("server", "submitted_units"), 1024 * 512, "submitted"),
            (("server", "after", "ticks"), 50, "no measurable"), (("server", "after", "ticks"), 40, "no measurable"),
            (("server", "peak_rss_kib"), 0, "memory"), (("server", "peak_rss_kib"), None, "memory"),
            (("server", "after", "seconds"), less, "window"), (("server", "before", "seconds"), lambda value: value - 1000, "window"),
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

    def test_a_plain_request_has_no_unit_and_a_supported_tail(self):
        found = next(row["metrics"] for row in self.report["samples"] if row["cell"] == "plaintext-16")
        self.assertIsNone(found["units_per_second"])
        self.assertIsNone(found["server_cpu_us_per_unit"])
        self.assertGreater(found["p999_ms"], found["p99_ms"])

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
                pair.replay(Path(folder), True)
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
                row["measurement"]["client_cpu_ns"] *= 3
        with tempfile.TemporaryDirectory() as folder:
            code, report, _ = run(Path(folder), Machine(spoil=spoil))
            text = (Path(folder) / "summary.md").read_text()
        self.assertEqual(code, 0)
        limited = [name for name, found in report["comparison"].items() if found["client_limited_samples"]]
        self.assertEqual(limited, [report["samples"][2]["cell"]])
        self.assertEqual(text.count("The load client limited 1 of 32 samples"), 1)
        self.assertEqual(text.count("The load client limited none of 32 samples"), 3)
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
                     "Slow readers, in a separate run", "| 30 of 50 | 9 |"):
            self.assertIn(part, text)
        # A sample of streams does not support P99.9, and one with a single client does not support P99.
        self.assertEqual((text.count("| P99.9 | "), text.count("| P99 | ")), (1, 3))

    def test_system_calls_come_from_the_difference_of_two_traces(self):
        counts, broken = iter(range(100)), {}
        with tempfile.TemporaryDirectory() as folder:
            calls = []

            def sampler(binaries, arm, workload, log, plan, clients, tracer):
                requests, = plan.values()
                calls.append((workload, arm, requests, bool(tracer)))
                if tracer:
                    self.assertEqual(tracer[1:4], ("-f", "-c", "-o"))
                    Path(tracer[4]).write_text(STRACE.format(sendto=70 + 1536 * requests, futex=40))
                measured = record(workload, requests, clients, salt=str(next(counts)))
                return dict(error=None, measurement=measured | dict(elapsed_ns=measured["elapsed_ns"] * (5 if tracer else 1)),
                            server=dict(exit_code=0, submitted_units=requests * WORKLOADS[workload]["units"]) | broken)
            with mock.patch.object(pair.subprocess, "run", return_value=mock.Mock(stdout="strace -- version 6.8\n")):
                found = pair.trace({}, Path(folder), sampler, "/usr/bin/strace")
                for broken in (dict(exit_code=1), dict(submitted_units=1)):
                    bad = pair.trace({}, Path(folder), sampler, "/usr/bin/strace")
                    self.assertEqual((bad["available"], "the server " in bad["reason"]), (False, True))
        self.assertTrue(found["available"], found)
        self.assertEqual(len(calls), 4 * 2 * 3 + 2)
        self.assertEqual(found["results"][0]["calls_per_request"], {"futex": 0, "sendto": 1536})
        self.assertTrue(4 < found["results"][0]["elapsed_factor"] < 6)
        report = dict(self.report, tracing=found)
        self.assertIn("| raw | base | 1,536.0 | 3.00 | sendto 1,536.0, futex 0.0 | 5.0 |", pair.summary(report))
        pair.recompute(json.loads(json.dumps(report)))
        for change, reason in ((lambda rows: rows[0]["calls_per_request"].update(sendto=1), "two traces"), (lambda rows: rows[3].update(elapsed_factor=1.0), "two traces"),
                               (lambda rows: rows[2]["twice"].update(sendto=5), "two traces"), (lambda rows: rows.pop(), "every workload and build")):
            damaged = json.loads(json.dumps(report))
            change(damaged["tracing"]["results"])
            with self.assertRaisesRegex(ValueError, reason):
                pair.recompute(damaged)

    def test_slow_readers_run_once_with_each_copy(self):
        calls, done = [], {row["arm"]: row for row in slow_rows()}

        def sampler(binaries, arm, workload, log, plan, clients, tracer, reading, watch):
            calls.append((arm, workload, plan, clients, tracer, reading))
            if arm == "head-2":
                return dict(error="Failure: did not start", server={}, measurement=None)
            with watch(77) as watched:
                self.assertEqual(watched.tasks, Path("/proc/77/task"))
                watched.found = done[arm]["watched"]
            return {name: value for name, value in done[arm].items() if name not in ("arm", "watched")}
        with mock.patch.object(pair.Watch, "look"):
            rows = pair.slow_readers({}, Path(), sampler)
        self.assertEqual([call[0] for call in calls], ["base-1", "head-1", "head-2", "base-2"])
        self.assertEqual(calls[0][1:], ("slow", dict(measurement=32), 16, (), ("-read-bytes=8192", "-pause=1000us", "-receive-buffer=65536")))
        self.assertEqual((rows[0], rows[3]), (done["base-1"], done["base-2"]))
        self.assertIsNone(rows[2]["watched"])
        with self.assertRaisesRegex(ValueError, "did not start"):
            pair.check_slow(rows)

    def test_a_slow_stream_does_not_fit_into_a_send_buffer(self):
        self.assertGreater(WORKLOADS["slow"]["response_bytes"], 2 * 4 * 1024 * 1024)
        self.assertNotIn("slow", {cell["workload"] for cell in CELLS.values()})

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
        pair.check_slow(report["slow_readers"])
        look = lambda **values: lambda rows: rows[0]["watched"].update(values)
        for change, reason in (
                (lambda rows: rows.pop(), "every copy"), (lambda rows: rows.clear(), "every copy"), (lambda rows: rows[1].update(arm="base-1"), "every copy"),
                (lambda rows: rows[2]["measurement"].update(received_units=1), "received_units"), (lambda rows: rows[2]["measurement"].update(pause_ns=0), "pause_ns"),
                (lambda rows: rows[2]["measurement"].update(workload="long"), "workload"), (lambda rows: rows[2]["measurement"].update(errors=dict(timeout=1)), "timeout"),
                (lambda rows: rows[2]["measurement"]["latency_ns"].__setitem__(0, 1_000_000), "faster than its pauses"),
                (lambda rows: rows[2]["measurement"].update(latency_ns=rows[1]["measurement"]["latency_ns"], elapsed_ns=rows[1]["measurement"]["elapsed_ns"]), "copy of another"),
                (lambda rows: rows[0]["server"].update(submitted_units=1), "submitted 1"), (lambda rows: rows[0]["server"].update(exit_code=1), "ended with 1"),
                (lambda rows: rows[0]["server"].update(peak_rss_kib=0), "unknown"), (lambda rows: rows[0]["server"]["after"].update(ticks=0), "unknown"),
                (lambda rows: rows[3].update(error="Failure: no DONE"), "no DONE"),
                *((look(**values), "impossible") for values in (dict(looks=0), dict(full=51), dict(most=17), dict(seen=29), dict(seen=51), dict(full=True, most=1),
                                                                dict(full=2.5), dict(most=1.5), dict(most=0), dict(full=0), dict(full=-1)))):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                damaged = json.loads(json.dumps(self.report))
                change(damaged["slow_readers"])
                pair.recompute(damaged)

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

    def test_a_missing_or_failing_tracer_is_unavailable_and_never_zero(self):
        with mock.patch.object(pair.shutil, "which", return_value=None):
            self.assertEqual(pair.trace({}, Path()), dict(available=False, reason="strace is not installed"))
        with mock.patch.object(pair.subprocess, "run", return_value=mock.Mock(stdout="strace -- version 6.8\n")):
            found = pair.trace({}, Path(), lambda *_: dict(error="Failure: Operation not permitted"), "/usr/bin/strace")
        self.assertEqual((found["available"], found["reason"]), (False, "ValueError: Failure: Operation not permitted"))
        for text in ("", "strace: attach: Operation not permitted\n", STRACE.format(sendto="x", futex=1), STRACE.format(sendto=1, futex=1) * 2):
            with self.assertRaises(ValueError):
                pair.strace_calls(text)


class Replay(SavedRun):
    def damaged(self, change, reason, hashed=True):
        report = json.loads(self.saved)
        change(report)
        if hashed:
            with self.assertRaisesRegex((ValueError, KeyError), reason):
                pair.recompute(report)
            return
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            pair.publish(report, directory)
            (directory / "results.json").write_text(json.dumps(report) + " \n")
            with self.assertRaisesRegex(ValueError, reason):
                pair.replay(directory)

    def test_a_good_run_passes_both_commands(self):
        for command in ("replay", "gate"):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(pair.main([command, str(self.directory)]), 0)
            self.assertIn("128 samples agree", output.getvalue())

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
        for change, reason in (
            (lambda report: report["samples"].pop(), "whole schedule"), (lambda report: report["samples"].pop(20), "whole schedule"),
            (lambda report: report["samples"].append(report["samples"][-1]), "whole schedule"), (swap, "whole schedule"), (twice, "whole schedule"),
            (copied, "is a copy"), (overlap, "recorded times"), (sequence, "recorded times"),
            (lambda report: report["samples"][11]["measurement"]["latency_ns"].__setitem__(-1, 31_000_000), "do not follow from the sample|does not follow from the samples|do not fit"),
            (lambda report: report["samples"][11]["server"]["after"].update(ticks=9999), "saved metrics"),
            (lambda report: report["samples"][11]["measurement"].update(received_units=3), "received_units"),
        ):
            with self.subTest(reason=reason):
                self.damaged(change, reason)

    def test_what_is_derived_must_follow_from_the_samples(self):
        for change, reason in (
            (lambda report: report["samples"][2]["metrics"].update(p50_ms=1), "saved metrics"),
            (lambda report: report["comparison"]["raw-16"]["changes"]["p50_ms"]["head_base"].update(percent=-3.0), "saved comparison"),
            (lambda report: report["comparison"]["raw-16"].update(client_limited_samples=2), "saved comparison"),
            (lambda report: report["metadata"].update(identical_builds=False), "wrongly"),
            (lambda report: report["metadata"]["binaries"]["base-2"].update(sha256="d" * 64), "two builds of the base commit differ"),
            (lambda report: report["settings"].update(seed="f" * 16), "whole schedule"),
            (lambda report: report["settings"]["cells"]["raw-16"].update(clients=8), "another design"), (lambda report: report["settings"]["slow_readers"].update(pause_us=0), "another design"), (lambda report: report["settings"].update(repetitions=4), "another design"),
            (lambda report: report.update(schema_version=0), "another report format"),
            (lambda report: report["samples"][0].pop("server"), "server"),
        ):
            with self.subTest(reason=reason):
                self.damaged(change, reason)

    def test_the_files_must_have_their_recorded_hashes(self):
        self.damaged(lambda report: None, "recorded hash", hashed=False)
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            pair.publish(self.report, directory)
            text = (directory / "summary.md").read_text() + "x"
            (directory / "summary.md").write_text(text)
            with self.assertRaisesRegex(ValueError, "summary.md does not have"):
                pair.replay(directory)
            lines = (directory / "hashes.txt").read_text().splitlines()
            (directory / "hashes.txt").write_text(f"{lines[0]}\n{hashlib.sha256(text.encode()).hexdigest()}  summary.md\n")
            with self.assertRaisesRegex(ValueError, "saved summary"):
                pair.replay(directory)
            (directory / "hashes.txt").write_text(lines[0] + "\n")
            with self.assertRaisesRegex(ValueError, "two results"):
                pair.replay(directory)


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
        self.originals["head-2"].write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "a copy differs"):
            pair.renew(self.originals, self.copies, self.images)

    def test_the_command_refuses_a_bad_request(self):
        output = self.directory / "output"
        good = ["measure", "--base", "1" * 40, "--head", "2" * 40, "--bin-dir", str(self.directory), "--output", str(output)]

        def refused(arguments, reason):
            with contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                pair.main(arguments, sampler=mock.Mock(side_effect=AssertionError))
            self.assertIn(reason, errors.getvalue())
        refused([*good[:4], "1" * 40, *good[5:]], "must differ")
        refused([*good[:4], "main", *good[5:]], "full lowercase commit hash")
        refused([*good, "--repetitions", "12"], "invalid choice")
        refused([*good, "--seed", "xyz"], "16 hexadecimal digits")
        output.mkdir()
        (output / "progress.jsonl").write_text("")
        refused(good, "already holds a run")
        (output / "progress.jsonl").unlink()
        self.originals["base-2"].write_bytes(b"other")
        refused(good, "two builds of the base commit differ")

    def test_a_build_from_a_cache_is_not_independent(self):
        def log(**cached):
            return "\n".join(json.dumps(dict(targetLabel=label, mnemonic=mnemonic, cacheHit=cached.get(mnemonic, False)), indent=2) for label, mnemonic in (
                ("@@rattle+//library/std:std", "RattleTyping"), ("@@fang+//:fang", "RattleTheorem"), ("//stream:stream_server", "RattleVerdict")))
        self.assertEqual(pair.independent(log()), 2)
        self.assertEqual(pair.independent(log(RattleTyping=True) + "\n"), 2)
        for text, reason in ((log(RattleTheorem=True), "RattleTheorem of @@fang.* came from a cache"), (log(RattleVerdict=True), "came from a cache"),
                             ("", "does not hold"), (log().replace("//stream:", "//other:"), "does not hold"), (log().replace("@@fang", "@@gnaf"), "does not hold")):
            with self.assertRaisesRegex(pair.Failure, reason):
                pair.independent(text)

    def test_the_verdict_is_that_of_this_server(self):
        def graph(label, *arguments):
            return dict(targets=[dict(id=1, label=label)], actions=[dict(
                mnemonic="RattleVerdict", targetId=1, arguments=["bin/rattle", "verdict", *arguments])])
        self.assertEqual(pair.verdict(graph("//stream:stream_server", "--no-fallback"))["arguments"], 3)
        for bad in (graph("//:h2_server", "--no-fallback"), graph("//stream:stream_server"), graph("//stream:stream_server", "--no-fallback", "--axiom=x")):
            with self.assertRaises(pair.Failure):
                pair.verdict(bad)
        self.assertEqual(pair.h2_pair.VERDICT[0], "//:h2_server")


# The digest of the order for seed 0 and sixteen repetitions.
ORDER = "7364111be56227c6"

if __name__ == "__main__":
    unittest.main()
