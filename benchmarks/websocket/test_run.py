import contextlib
import copy
import functools
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import run

SESSIONS = 64
BACKLOG = 4096
METADATA = {"commit": "a" * 40, "cpu_model": "test", "placement": {"shared": ((0,), (0,))}, "replayed_samples": 0}
SERVER = """#!{python}
import sys
print("READY 4321", flush=True)
sys.stdin.read()
"""
CLIENT = """#!{python}
from pathlib import Path
import sys
arguments = dict(zip(sys.argv[1::2], sys.argv[2::2]))
if {checkpoint}:
    Path(arguments["-ready"]).write_text("ready\\n")
    sys.stdin.buffer.read(1)
if {payload!r} is not None:
    Path(arguments["-output"]).write_bytes({payload!r})
sys.exit({code})
"""


def make_report(cpu=0, going_away=SESSIONS, abrupt=0, invalid=0):
    process = {"Ticks": 1, "RSS": 2**20, "PeakRSS": 2**21, "Threads": 3, "Affinity": str(cpu)}
    phases = []
    for name in run.PHASES:
        latencies = None if name == "idle" else [100, 200]
        phases.append({
            "Name": name, "Expected": len(latencies or []), "Success": len(latencies or []), "WallSeconds": 1, "RPS": 2.5,
            "P50NS": 100, "P95NS": 200, "P99NS": 200, "LatencyNS": latencies, "Errors": None,
            "ServerBefore": process, "ServerAfter": process, "ClientBefore": process, "ClientAfter": process,
            "ServerCPUSeconds": 0.5, "ClientCPUSeconds": 0.25, "CPUStatus": "measured",
            "ServerCPUFraction": 0.5, "ClientCPUFraction": 0.25, "ClientNearBudget": False,
        })
    return {
        "Status": "failed" if invalid else "passed",
        "Error": "invalid shutdown frame or timeout" if invalid else "",
        "Sessions": SESSIONS, "ReadyServer": process, "ReadyClient": process, "Phases": phases,
        "OriginStatus": 403, "MaximumEcho": True, "OversizeCloseCode": 1009, "OversizeResult": "1009",
        "OverflowStatus": 0, "ShutdownObserved": True, "ShutdownGoingAway": going_away, "ShutdownAbrupt": abrupt,
        "ShutdownInvalid": invalid, "ShutdownSeconds": 0.1,
        "SlowReaderFrames": 1, "SlowReaderOutcome": "client_write_timeout", "SlowReaderHTTPNS": 5,
    }


def early_failure():
    """The report of a client that failed before its first phase."""
    process = {"Ticks": 0, "RSS": 0, "PeakRSS": 0, "Threads": 0, "Affinity": ""}
    return {**make_report(), "Status": "failed", "Error": "upgrade status 500", "ReadyServer": process, "ReadyClient": process,
            "Phases": None, "ShutdownObserved": False, "ShutdownGoingAway": 0, "ShutdownSeconds": 0}


def make_row(report=None, runner_error=None, repetition=0):
    """Build a row as `sample` does, without processes. No report means that the client wrote none."""
    row = {"Framework": "fang", "Budget": "shared", "Repetition": repetition, "Sessions": SESSIONS,
           "RequestedServerCPUs": [0], "RequestedClientCPUs": [0], "Status": "failed"}
    if runner_error is None:
        row["ShutdownWallSeconds"] = (repetition + 1) / 100
    if report is None:
        row["ReportError"] = "no client report: No such file or directory"
    else:
        row["Metrics"] = run.parse_report(json.dumps(report).encode(), SESSIONS)
    run.settle(row, runner_error)
    return row


class ReportTest(unittest.TestCase):
    def test_accepts_the_client_reports(self):
        for report in (make_report(), make_report(going_away=60, abrupt=4), make_report(going_away=60, invalid=4), early_failure()):
            self.assertEqual(run.parse_report(json.dumps(report).encode(), SESSIONS), report)

    def test_rejects_any_other_report(self):
        valid = make_report()
        raw = json.dumps(valid).encode()

        def changed(**fields):
            return json.dumps({**valid, **fields}).encode()

        def changed_phase(**fields):
            phases = copy.deepcopy(valid["Phases"])
            phases[0].update(fields)
            return changed(Phases=phases)

        missing = {key: value for key, value in valid.items() if key != "ShutdownInvalid"}
        cases = {
            "empty": b"", "truncated": raw[:-20], "not UTF-8": b"\xff" + raw, "array": b"[]", "null": b"null",
            "deep": b"[" * 200_000, "two values": raw + raw, "missing field": json.dumps(missing).encode(),
            "extra field": changed(Extra=1), "flag as count": changed(ShutdownAbrupt=False), "negative": changed(OriginStatus=-1),
            "infinite": changed(ShutdownSeconds=float("inf")), "not a number": changed(ShutdownSeconds=float("nan")),
            "huge integer": changed(ShutdownSeconds=10**400), "lone surrogate": changed(OversizeResult="\ud800"),
            "bad affinity": changed(ReadyServer={**valid["ReadyServer"], "Affinity": "0-"}),
            "other sessions": changed(Sessions=SESSIONS + 1), "unknown status": changed(Status="ok"),
            "failure without a reason": changed(Status="failed"), "passed with a reason": changed(Error="x"),
            "missing phase": changed(Phases=valid["Phases"][:-1]), "no phases": changed(Phases=None),
            "phase is not an object": changed(Phases=[1]), "extra phase field": changed_phase(Extra=1),
            "text latency": changed_phase(LatencyNS=["1", "2"]), "latency count": changed_phase(LatencyNS=[1]),
            "uncounted shutdown": changed(ShutdownGoingAway=SESSIONS - 1),
            "counts without observation": changed(ShutdownObserved=False),
        }
        for name, payload in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                run.parse_report(payload, SESSIONS)


class SampleTest(unittest.TestCase):
    """Run `sample` with real processes. Only the listener observation is replaced."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cpu = min(os.sched_getaffinity(0))
        self.server = self.script("server", SERVER)
        observation = patch.object(run, "listener_backlog", return_value=BACKLOG)
        observation.start()
        self.addCleanup(observation.stop)

    def script(self, name, text, **values):
        path = self.root / name
        path.write_text(text.format(python=sys.executable, **values))
        path.chmod(0o700)
        return path

    def execute(self, name, payload, code=0, checkpoint=True, server=None):
        client = self.script(name + "-client", CLIENT, payload=payload, code=code, checkpoint=checkpoint)
        return functools.partial(run.sample, server or self.server, client, framework="fang", budget="shared", repetition=0,
                                 clients=SESSIONS, server_cpus=[self.cpu], client_cpus=[self.cpu], ticks=100, backlog=BACKLOG)

    def valid(self, **values):
        return json.dumps(make_report(self.cpu, **values)).encode()

    def test_malformed_reports_fail_only_their_own_sample(self):
        valid = self.valid()
        schedule = {
            "truncated": self.execute("truncated", valid[:100]),
            "empty": self.execute("empty", b""),
            "malformed": self.execute("malformed", b"{}"),
            "missing": self.execute("missing", None),
            "valid": self.execute("valid", valid),
        }
        output = self.root / "output"
        with contextlib.redirect_stdout(io.StringIO()):
            entries, _ = run.run_series(output, METADATA, schedule)
        self.assertEqual([entry["Sample"] for entry in entries], list(schedule))
        for entry in entries[:-1]:
            row = json.loads((output / entry["Sample"] / "sample.json").read_bytes())
            self.assertEqual((row["Status"], row["FailureCategory"]), ("failed", "report"))
            self.assertEqual(row["Error"], row["ReportError"])
            self.assertEqual((row["ServerExitCode"], row["ClientExitCode"]), (0, 0))
            self.assertNotIn("Metrics", row)
        self.assertEqual(entries[0]["Row"]["RawReport"], valid[:100].decode())
        self.assertEqual((output / "truncated" / "report.json").read_bytes(), valid[:100])
        self.assertEqual(entries[1]["Row"]["RawReport"], "")
        self.assertEqual(entries[2]["Row"]["RawReport"], "{}")
        self.assertNotIn("RawReport", entries[3]["Row"])
        self.assertEqual(entries[4]["Row"]["Status"], "passed")
        stored = json.loads((output / "valid" / "sample.json").read_bytes())
        self.assertEqual(stored["Metrics"], json.loads(valid))
        self.assertFalse((output / "valid" / "report.json").exists())

    def test_raw_evidence_is_bounded(self):
        with patch.object(run, "REPORT_LIMIT", 5000):
            row = self.execute("large", b"\xff" * 9000)(self.root / "large")
        self.assertIn("exceeds 5000 bytes", row["ReportError"])
        self.assertEqual(row["RawReport"], "\\xff" * run.EXCERPT_LIMIT)
        self.assertEqual((self.root / "large" / "report.json").stat().st_size, 5000)

    def test_failed_shutdown_keeps_the_client_reason(self):
        row = self.execute("shutdown", self.valid(going_away=60, invalid=4), code=1)(self.root / "shutdown")
        self.assertEqual((row["Status"], row["FailureCategory"]), ("failed", "shutdown"))
        self.assertEqual(row["Error"], "invalid shutdown frame or timeout")
        self.assertEqual(row["RunnerError"], "client exited with 1")
        self.assertEqual((row["ServerExitCode"], row["ClientExitCode"]), (0, 1))
        self.assertEqual(row["Metrics"]["ShutdownInvalid"], 4)
        self.assertNotIn("ShutdownWallSeconds", row)

    def test_client_failure_before_shutdown_has_no_observation(self):
        payload = json.dumps(early_failure()).encode()
        row = self.execute("early", payload, code=1, checkpoint=False)(self.root / "early")
        self.assertEqual((row["FailureCategory"], row["Error"]), ("client", "upgrade status 500"))
        self.assertEqual(row["RunnerError"], "client failed before shutdown checkpoint")
        self.assertFalse(row["Metrics"]["ShutdownObserved"])

    def test_malformed_report_does_not_hide_a_process_failure(self):
        row = self.execute("exit", b"{", code=1)(self.root / "exit")
        self.assertEqual((row["FailureCategory"], row["Error"]), ("runner", "client exited with 1"))
        self.assertIn("malformed client report", row["ReportError"])

    def test_server_failure_is_reported_after_a_passed_client(self):
        server = self.script("failing-server", SERVER + "sys.exit(3)\n")
        row = self.execute("server", self.valid(), server=server)(self.root / "failed-server")
        self.assertEqual((row["Status"], row["FailureCategory"], row["Error"]), ("failed", "runner", "server exited with 3"))
        self.assertEqual(row["Metrics"]["ShutdownGoingAway"], SESSIONS)

    def test_changed_affinity_fails(self):
        payload = json.dumps(make_report(self.cpu + 1)).encode()
        row = self.execute("affinity", payload)(self.root / "affinity")
        self.assertEqual((row["Status"], row["Error"]), ("failed", "server affinity changed"))


class LifecycleTest(unittest.TestCase):
    def cells(self, *rows):
        """Return the lifecycle cells of the matched arm, after its budget, sessions and server."""
        lifecycle = run.summarize(list(rows), METADATA).split("## Lifecycle")[1]
        line, = (line for line in lifecycle.splitlines() if line.startswith(f"| shared | {SESSIONS} | fang |"))
        return [cell.strip() for cell in line.strip("|").split("|")][3:]

    def test_failed_shutdown_counts_but_gives_no_stop_time(self):
        failed = make_row(make_report(going_away=60, invalid=4), "client exited with 1", 2)
        rows = [make_row(make_report(), repetition=0), make_row(make_report(), repetition=1), failed]
        self.assertEqual(self.cells(*rows), ["3", "3", "188", "0", "4", "2", "15.00"])
        self.assertIn("- Failed (shutdown) fang / shared / 64 / repetition 2: invalid shutdown frame or timeout",
                      run.summarize(rows, METADATA))

    def test_all_failed(self):
        rows = [make_row(make_report(going_away=0, invalid=SESSIONS), "client exited with 1", n) for n in range(3)]
        self.assertEqual(self.cells(*rows), ["3", "3", "0", "0", "192", "0", "n/a"])

    def test_unobserved_shutdown_is_not_zero(self):
        rows = [make_row(early_failure(), "client failed before shutdown checkpoint"), make_row(None, "client did not reach shutdown checkpoint")]
        self.assertEqual(self.cells(*rows), ["2", "0", "n/a", "n/a", "n/a", "0", "n/a"])

    def test_disconnects_stay_separate(self):
        self.assertEqual(self.cells(make_row(make_report(going_away=60, abrupt=4))), ["1", "1", "60", "4", "0", "1", "10.00"])

    def test_failed_samples_have_no_phase_values(self):
        summary = run.summarize([make_row(make_report(going_away=60, invalid=4), "client exited with 1")], METADATA)
        self.assertIn(f"| shared | {SESSIONS} | fang | text | 0 | n/a |", summary)


class SeriesTest(unittest.TestCase):
    """Interrupt a series of successes and failures at every step and resume it."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name) / "output"
        self.rows = {
            "first": make_row(make_report()),
            "second": make_row(make_report(going_away=60, invalid=4), "client exited with 1", 1),
            "third": make_row(None, "client did not terminate", 2),
            "fourth": make_row(make_report(), repetition=3),
        }

    def run_series(self, stop_before=None, resume=False):
        executed = []

        def execute(name, directory):
            directory.mkdir()
            if name == stop_before:
                raise KeyboardInterrupt
            executed.append(name)
            return self.rows[name]

        schedule = {name: functools.partial(execute, name) for name in self.rows}
        with contextlib.redirect_stdout(io.StringIO()):
            entries, replayed = run.run_series(self.output, METADATA, schedule, resume)
        return entries, replayed, executed

    def interrupt(self, name):
        with self.assertRaises(KeyboardInterrupt):
            self.run_series(stop_before=name)

    def assert_complete(self, entries):
        run.write_results(self.output, METADATA, entries)
        result = json.loads((self.output / "results.json").read_bytes())
        self.assertEqual(result["samples"], list(self.rows.values()))
        self.assertEqual(result["metadata"], json.loads(json.dumps(METADATA)))
        self.assertEqual(list(self.output.rglob("*.partial")), [])

    def test_interruption_after_any_row_keeps_all_completed_rows(self):
        names = list(self.rows)
        for completed, name in enumerate(names):
            with self.subTest(completed=completed), tempfile.TemporaryDirectory() as temporary:
                self.output = Path(temporary) / "output"
                self.interrupt(name)
                index = [json.loads(line) for line in (self.output / run.INDEX).read_bytes().splitlines()[1:]]
                self.assertEqual([json.loads(run.read_sample(self.output, entry)) for entry in index],
                                 list(self.rows.values())[:completed])
                entries, replayed, executed = self.run_series(resume=True)
                self.assertEqual((replayed, executed), (completed, names[completed:]))
                self.assert_complete(entries)

    def test_resume_adopts_a_sample_with_a_torn_index_line(self):
        self.interrupt("fourth")
        (self.output / "fourth").rmdir()
        index = self.output / run.INDEX
        index.write_bytes(index.read_bytes()[:-10])
        entries, replayed, executed = self.run_series(resume=True)
        self.assertEqual((replayed, executed), (3, ["fourth"]))
        self.assert_complete(entries)
        self.assertEqual(len(index.read_bytes().splitlines()), 5)

    def test_resume_rejects_a_changed_series(self):
        self.interrupt("third")
        with self.assertRaisesRegex(RuntimeError, "different metadata"):
            run.resume_index(self.output, {**METADATA, "commit": "b" * 40}, list(self.rows))
        with self.assertRaisesRegex(RuntimeError, "different sample order"):
            run.resume_index(self.output, METADATA, ["second", "first"])
        member = self.output / "first" / "sample.json"
        member.write_bytes(member.read_bytes().replace(b"[100,200]", b"[100,201]", 1))
        with self.assertRaisesRegex(RuntimeError, "differs from its index entry"):
            run.resume_index(self.output, METADATA, list(self.rows))

    def test_changed_sample_leaves_no_final_file(self):
        entries, _, _ = self.run_series()
        (self.output / "second" / "sample.json").write_bytes(b"{}")
        with self.assertRaisesRegex(RuntimeError, "second/sample.json differs"):
            run.write_results(self.output, METADATA, entries)
        self.assertFalse((self.output / "results.json").exists())

    def test_latencies_are_serialized_once(self):
        encoded = []

        def encode(value, original=run.encode):
            encoded.append(original(value))
            return encoded[-1]

        with patch.object(run, "encode", encode):
            entries, _, _ = self.run_series()
            run.write_results(self.output, METADATA, entries)
        self.assertEqual(sum(b'"LatencyNS"' in raw for raw in encoded), sum("Metrics" in row for row in self.rows.values()))
        self.assertNotIn(b"LatencyNS", (self.output / run.INDEX).read_bytes())
        members = sum(entry["Bytes"] for entry in entries)
        framing = len(b'{"metadata":' + run.encode(METADATA) + b',"samples":[' + b"," * (len(entries) - 1) + b"]}\n")
        self.assertEqual((self.output / "results.json").stat().st_size, members + framing)


if __name__ == "__main__":
    unittest.main()
