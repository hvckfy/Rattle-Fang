import contextlib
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


def identify(cpu=0, repetition=0):
    return {"Framework": "fang", "Budget": "shared", "Repetition": repetition, "Sessions": SESSIONS,
            "RequestedServerCPUs": [cpu], "RequestedClientCPUs": [cpu]}


def make_process(cpu=0):
    return {"Ticks": 1, "RSS": 2**20, "PeakRSS": 2**21, "Threads": 3, "Affinity": str(cpu)}


def make_phase(name, expected):
    process = make_process()
    return {
        "Name": name, "Expected": expected, "Success": expected, "WallSeconds": 1, "RPS": expected,
        "P50NS": 100 if expected else 0, "P95NS": 100 if expected else 0, "P99NS": 100 if expected else 0,
        "LatencyNS": [100] * expected or None, "Errors": None,
        "ServerBefore": process, "ServerAfter": process, "ClientBefore": process, "ClientAfter": process,
        "ServerCPUSeconds": 0.5, "ClientCPUSeconds": 0.25, "CPUStatus": "measured",
        "ServerCPUFraction": 0.5, "ClientCPUFraction": 0.25, "ClientNearBudget": False,
    }


def make_report(cpu=0, abrupt=0, invalid=0):
    return {
        "Status": "failed" if invalid else "passed",
        "Error": "invalid shutdown frame or timeout" if invalid else "",
        "Sessions": SESSIONS, "ReadyServer": make_process(cpu), "ReadyClient": make_process(cpu),
        "Phases": [make_phase(*phase) for phase in run.phase_operations(SESSIONS).items()],
        "OriginStatus": 403, "MaximumEcho": True, "OversizeCloseCode": 1009, "OversizeResult": "1009",
        "OverflowStatus": 503 if SESSIONS == 1024 else 0, "ShutdownObserved": True, "ShutdownGoingAway": SESSIONS - abrupt - invalid,
        "ShutdownAbrupt": abrupt, "ShutdownInvalid": invalid, "ShutdownSeconds": 0.1,
        "SlowReaderFrames": 1 if SESSIONS == 64 else 0, "SlowReaderOutcome": "client_write_timeout" if SESSIONS == 64 else "",
        "SlowReaderHTTPNS": 5 if SESSIONS == 64 else 0,
    }


def stopped_report(phases, error="failed"):
    """The report of a client that stopped before shutdown, after the given number of phases."""
    report = make_report()
    return {**report, "Status": "failed", "Error": error, "Phases": report["Phases"][:phases] or None,
            "ShutdownObserved": False, "ShutdownGoingAway": 0, "ShutdownSeconds": 0}


def with_phase(report, position, **fields):
    phases = list(report["Phases"])
    phases[position] = {**phases[position], **fields}
    return {**report, "Phases": phases}


def make_row(report=None, runner_error=None, repetition=0):
    """Build a row as `sample` does, without processes. No report means that the client wrote none."""
    row = {**identify(repetition=repetition), "ListenerSendQ": BACKLOG, "ServerExitCode": 0,
           "ClientExitCode": 1 if runner_error else 0}
    if runner_error:
        row["RunnerError"] = runner_error
    else:
        row["ShutdownWallSeconds"] = (repetition + 1) / 100
    if report is None:
        row["ReportError"] = "no client report: No such file or directory"
    else:
        row["Metrics"] = report
    return run.conclude(row)


class SmallPhases(unittest.TestCase):
    """Replace the operation counts of the long phases, so that the test reports stay small."""

    def setUp(self):
        counts = patch.multiple(run, HTTP_PROBES=2, PHASE_MESSAGES=2)
        counts.start()
        self.addCleanup(counts.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)


class ReportSizeTest(unittest.TestCase):
    def test_accepts_the_largest_report(self):
        with patch(f"{__name__}.SESSIONS", 1024):
            report = make_report()
            self.assertEqual(run.parse_report(json.dumps(report).encode(), 1024), report)


class ReportTest(SmallPhases):
    def test_accepts_every_way_the_client_stops(self):
        refused = "connection refused"
        cases = {
            "passed": make_report(), "disconnects": make_report(abrupt=4), "failed shutdown": make_report(invalid=4),
            "before the first phase": stopped_report(0),
            "some upgrades failed": with_phase(stopped_report(1), 0, Success=62, RPS=62, LatencyNS=[100] * 62, Errors=[refused] * 2),
            "all upgrades failed": with_phase(stopped_report(1), 0, Success=0, RPS=0, P50NS=0, P95NS=0, P99NS=0, LatencyNS=[], Errors=[refused] * SESSIONS),
            "overflow not refused": stopped_report(1),
            "process not readable before the phase": with_phase(stopped_report(3), 2, Success=0, RPS=0, P50NS=0, P95NS=0, P99NS=0, LatencyNS=None),
            "process not readable after the phase": stopped_report(3),
            "one session stopped early": with_phase(stopped_report(4), 3, Success=0, RPS=0, P50NS=0, P95NS=0, P99NS=0, LatencyNS=[], Errors=[refused]),
            "slow reader blocked HTTP": stopped_report(6),
        }
        for name, report in cases.items():
            with self.subTest(name):
                self.assertEqual(run.parse_report(json.dumps(report).encode(), SESSIONS), report)

    def test_recomputes_nearest_ranks_and_rate(self):
        values = list(range(SESSIONS, 0, -1))
        report = with_phase(make_report(), 0, LatencyNS=values, P50NS=32, P95NS=61, P99NS=64,
                            WallSeconds=0.25, RPS=256)
        run.check_report(report, SESSIONS)
        for key in ("P50NS", "P95NS", "P99NS", "RPS", "WallSeconds"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                run.check_report(with_phase(report, 0, **{key: 0}), SESSIONS)
        run.check_report(with_phase(stopped_report(1), 0, CPUStatus="", RPS=0, P50NS=0, P95NS=0, P99NS=0),
                         SESSIONS)

    def test_mandatory_probe_results(self):
        report = make_report()
        run.check_report({**report, "OversizeResult": "abrupt", "OversizeCloseCode": 0}, SESSIONS)
        for patch_fields in ({"OriginStatus": 200}, {"MaximumEcho": False}, {"OversizeCloseCode": 0},
                             {"OversizeResult": "abrupt"}, {"OverflowStatus": 503}, {"SlowReaderOutcome": ""},
                             {"SlowReaderFrames": 64}, {"SlowReaderHTTPNS": 0}):
            with self.subTest(fields=patch_fields), self.assertRaises(ValueError):
                run.check_report({**report, **patch_fields}, SESSIONS)
        with patch(f"{__name__}.SESSIONS", 1024):
            full = make_report()
            run.check_report(full, 1024)
            with self.assertRaisesRegex(ValueError, "extra session"):
                run.check_report({**full, "OverflowStatus": 0}, 1024)

    def test_rejects_any_other_report(self):
        valid = make_report()
        raw = json.dumps(valid).encode()
        missing = {key: value for key, value in valid.items() if key != "ShutdownInvalid"}
        incomplete = {"Success": 1, "LatencyNS": [1], "Errors": ["EOF"]}
        cases = {
            "empty": b"", "truncated": raw[:-20], "not UTF-8": b"\xff" + raw, "array": b"[]", "null": b"null",
            "deep": b"[" * 200_000, "two values": raw + raw, "missing field": missing, "extra field": {**valid, "Extra": 1},
            "flag as count": {**valid, "ShutdownAbrupt": False}, "negative": {**valid, "OriginStatus": -1},
            "infinite": {**valid, "ShutdownSeconds": float("inf")}, "not a number": {**valid, "ShutdownSeconds": float("nan")},
            "huge integer": {**valid, "ShutdownSeconds": 10**400}, "lone surrogate": {**valid, "OversizeResult": "\ud800"},
            "bad affinity": {**valid, "ReadyServer": {**make_process(), "Affinity": "0-"}},
            "other sessions": {**valid, "Sessions": SESSIONS + 1}, "unknown status": {**valid, "Status": "ok"},
            "failed without a failure": {**valid, "Status": "failed", "Error": "x"},
            "failure without a reason": {**stopped_report(1), "Error": ""}, "passed with a reason": {**valid, "Error": "x"},
            "passed with a failed shutdown": {**make_report(invalid=4), "Status": "passed", "Error": ""},
            "passed without shutdown": {**stopped_report(6), "Status": "passed", "Error": ""},
            "missing phase": {**valid, "Phases": valid["Phases"][:-1]}, "no phases": {**valid, "Phases": None},
            "too many phases": {**valid, "Phases": valid["Phases"] + valid["Phases"][-1:]},
            "phase is not an object": {**valid, "Phases": [1]}, "extra phase field": with_phase(valid, 0, Extra=1),
            "other phase": with_phase(valid, 3, Name="binary"), "other expected count": with_phase(valid, 3, Expected=3),
            "text latency": with_phase(valid, 3, LatencyNS=["1", "2"]), "latency count": with_phase(valid, 3, LatencyNS=[1]),
            "too many successes": with_phase(stopped_report(4), 3, Success=3, LatencyNS=[1] * 3),
            "more errors than failed operations": with_phase(stopped_report(4), 3, Errors=["EOF"]),
            "phase after an incomplete one": with_phase(stopped_report(5), 3, **incomplete),
            "shutdown after an incomplete phase": with_phase(make_report(invalid=4), 5, **incomplete),
            "uncounted shutdown": {**valid, "ShutdownGoingAway": SESSIONS - 1},
            "counts without observation": {**stopped_report(6), "ShutdownGoingAway": SESSIONS},
        }
        for name, report in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                run.parse_report(report if isinstance(report, bytes) else json.dumps(report).encode(), SESSIONS)


class SampleTest(SmallPhases):
    """Run `sample` with real processes. Only the listener observation is replaced."""

    def setUp(self):
        super().setUp()
        self.cpu = min(os.sched_getaffinity(0))
        self.identity = identify(self.cpu)
        self.server = self.script("server", SERVER)
        observation = patch.object(run, "listener_backlog", return_value=BACKLOG)
        observation.start()
        self.addCleanup(observation.stop)

    def script(self, name, text, **values):
        path = self.root / name
        path.write_text(text.format(python=sys.executable, **values))
        path.chmod(0o700)
        return path

    def execute(self, directory, payload, code=0, checkpoint=True, server=None):
        """Run one sample whose client writes `payload`, and require that its saved form can be replayed."""
        client = self.script(directory.name + "-client", CLIENT, payload=payload, code=code, checkpoint=checkpoint)
        children = []
        popen = run.subprocess.Popen

        def start(*args, **kwargs):
            child = popen(*args, **kwargs)
            children.append(child)
            return child

        with patch.object(run.subprocess, "Popen", side_effect=start):
            row = run.sample(self.identity, directory, {"fang": server or self.server, "client": client}, 100, BACKLOG)
        for child in children:
            self.assertIsNotNone(child.returncode)
            self.assertTrue(child.stdin.closed)
        self.assertEqual(run.parse_sample(run.encode(row), self.identity), row)
        return row

    def valid(self, **values):
        return json.dumps(make_report(self.cpu, **values)).encode()

    def test_malformed_reports_fail_only_their_own_sample(self):
        valid = self.valid()
        payloads = {"truncated": valid[:100], "empty": b"", "malformed": b"{}", "missing": None, "valid": valid}
        output = self.root / "output"
        with contextlib.redirect_stdout(io.StringIO()):
            entries, rows, _ = run.run_series(output, METADATA, dict.fromkeys(payloads, self.identity),
                                              lambda identity, directory: self.execute(directory, payloads[directory.name]))
        self.assertEqual([entry["Sample"] for entry in entries], list(payloads))
        for row in rows[:-1]:
            self.assertEqual((row["Status"], row["FailureCategory"]), ("failed", "report"))
            self.assertEqual(row["Error"], row["ReportError"])
            self.assertEqual((row["ServerExitCode"], row["ClientExitCode"]), (0, 0))
            self.assertNotIn("Metrics", row)
        self.assertEqual([row.get("RawReport") for row in rows], [valid[:100].decode(), "", "{}", None, None])
        self.assertEqual((output / "truncated" / "report.json").read_bytes(), valid[:100])
        self.assertEqual(rows[-1]["Status"], "passed")
        stored = json.loads((output / "valid" / "sample.json").read_bytes())
        self.assertEqual(stored["Metrics"], json.loads(valid))
        self.assertFalse((output / "valid" / "report.json").exists())

    def test_raw_evidence_is_bounded(self):
        with patch.object(run, "REPORT_LIMIT", 5000):
            row = self.execute(self.root / "large", b"\xff" * 9000)
        self.assertIn("exceeds 5000 bytes", row["ReportError"])
        self.assertEqual(row["RawReport"], "\\xff" * run.EXCERPT_LIMIT)
        self.assertEqual((self.root / "large" / "report.json").stat().st_size, 5000)

    def test_failed_shutdown_keeps_the_client_reason(self):
        row = self.execute(self.root / "shutdown", self.valid(invalid=4), code=1)
        self.assertEqual((row["Status"], row["FailureCategory"]), ("failed", "shutdown"))
        self.assertEqual(row["Error"], "invalid shutdown frame or timeout")
        self.assertEqual(row["RunnerError"], "client exited with 1")
        self.assertEqual((row["ServerExitCode"], row["ClientExitCode"]), (0, 1))
        self.assertEqual(row["Metrics"]["ShutdownInvalid"], 4)
        self.assertNotIn("ShutdownWallSeconds", row)

    def test_client_failure_before_shutdown_has_no_observation(self):
        payload = json.dumps(stopped_report(0, "upgrade status 500")).encode()
        row = self.execute(self.root / "early", payload, code=1, checkpoint=False)
        self.assertEqual((row["FailureCategory"], row["Error"]), ("client", "upgrade status 500"))
        self.assertEqual(row["RunnerError"], "client failed before shutdown checkpoint")
        self.assertFalse(row["Metrics"]["ShutdownObserved"])

    def test_malformed_report_does_not_hide_a_process_failure(self):
        row = self.execute(self.root / "exit", b"{", code=1)
        self.assertEqual((row["FailureCategory"], row["Error"]), ("runner", "client exited with 1"))
        self.assertIn("malformed client report", row["ReportError"])

    def test_server_failure_before_the_client_starts(self):
        server = self.script("early-server", "#!{python}\nraise SystemExit(3)\n")
        row = self.execute(self.root / "no-client", None, server=server)
        self.assertEqual((row["FailureCategory"], row["Error"]), ("runner", "server exited before ready: 3"))
        self.assertNotIn("ClientExitCode", row)

    def test_server_failure_is_reported_after_a_passed_client(self):
        server = self.script("failing-server", SERVER + "sys.exit(3)\n")
        row = self.execute(self.root / "failed-server", self.valid(), server=server)
        self.assertEqual((row["Status"], row["FailureCategory"], row["Error"]), ("failed", "runner", "server exited with 3"))
        self.assertEqual(row["Metrics"]["ShutdownGoingAway"], SESSIONS)

    def test_changed_affinity_fails(self):
        row = self.execute(self.root / "affinity", json.dumps(make_report(self.cpu + 1)).encode())
        self.assertEqual((row["Status"], row["Error"]), ("failed", "server affinity changed"))


class LifecycleTest(SmallPhases):
    def cells(self, *rows):
        """Return the lifecycle cells of the matched arm, after its budget, sessions and server."""
        lifecycle = run.summarize(list(rows), METADATA).split("## Lifecycle")[1]
        line, = (line for line in lifecycle.splitlines() if line.startswith(f"| shared | {SESSIONS} | fang |"))
        return [cell.strip() for cell in line.strip("|").split("|")][3:]

    def test_failed_shutdown_counts_but_gives_no_stop_time(self):
        rows = [make_row(make_report(), repetition=0), make_row(make_report(), repetition=1),
                make_row(make_report(invalid=4), "client exited with 1", 2)]
        self.assertEqual(self.cells(*rows), ["3", "0", "3", "188", "0", "4", "2", "15.00"])
        self.assertIn("- Failed (shutdown) fang / shared / 64 / repetition 2: invalid shutdown frame or timeout",
                      run.summarize(rows, METADATA))

    def test_all_failed(self):
        rows = [make_row(make_report(invalid=SESSIONS), "client exited with 1", n) for n in range(3)]
        self.assertEqual(self.cells(*rows), ["3", "0", "3", "0", "0", "192", "0", "n/a"])

    def test_unknown_shutdown_is_not_zero(self):
        rows = [make_row(stopped_report(0), "client failed before shutdown checkpoint"), make_row()]
        self.assertEqual(self.cells(*rows), ["2", "1", "0", "n/a", "n/a", "n/a", "0", "n/a"])

    def test_disconnects_stay_separate(self):
        self.assertEqual(self.cells(make_row(make_report(abrupt=4))), ["1", "0", "1", "60", "4", "0", "1", "10.00"])

    def test_failed_samples_have_no_phase_values(self):
        summary = run.summarize([make_row(make_report(invalid=4), "client exited with 1")], METADATA)
        self.assertIn(f"| shared | {SESSIONS} | fang | text | 0 | n/a |", summary)


class SeriesTest(SmallPhases):
    """Interrupt a series of successes and failures at every step and resume it."""

    def setUp(self):
        super().setUp()
        self.output = self.root / "output"
        self.rows = {
            "first": make_row(make_report()),
            "second": make_row(make_report(invalid=4), "client exited with 1", 1),
            "third": make_row(None, "client did not terminate", 2),
            "fourth": make_row(make_report(), repetition=3),
        }
        self.schedule = {name: identify(repetition=position) for position, name in enumerate(self.rows)}

    def run_series(self, stop_in=None, resume=False):
        executed = []

        def execute(identity, directory):
            row = self.rows[directory.name]
            self.assertEqual(identity, self.schedule[directory.name])
            directory.mkdir()
            if "Metrics" in row:
                (directory / "report.json").write_text(json.dumps(row["Metrics"]) + "\n")
            if directory.name == stop_in:
                raise KeyboardInterrupt
            executed.append(directory.name)
            return row

        with contextlib.redirect_stdout(io.StringIO()):
            entries, rows, replayed = run.run_series(self.output, METADATA, self.schedule, execute, resume)
        return entries, rows, replayed, executed

    def interrupt(self, name):
        with self.assertRaises(KeyboardInterrupt):
            self.run_series(stop_in=name)

    def interrupt_before_index(self, name):
        """Stop after the sample is saved and its report is removed, but before it has an index entry."""
        def append(output, value, original=run.append_index):
            if value.get("Sample") == name:
                raise KeyboardInterrupt
            original(output, value)

        with patch.object(run, "append_index", append), self.assertRaises(KeyboardInterrupt):
            self.run_series()

    def assert_resumes(self, replayed):
        """Resume, require the number of replayed samples, and require complete outputs of the original rows."""
        entries, rows, actual, executed = self.run_series(resume=True)
        self.assertEqual((actual, executed), (replayed, list(self.rows)[replayed:]))
        self.assertEqual(rows, [run.summary_row(row) for row in self.rows.values()])
        summary = run.write_outputs(self.output, METADATA, entries, rows)
        self.assertEqual((self.output / "comparison.md").read_text(), summary)
        result = json.loads((self.output / "results.json").read_bytes())
        self.assertEqual(result["samples"], list(self.rows.values()))
        self.assertEqual(result["metadata"], json.loads(json.dumps(METADATA)))
        index = [json.loads(line) for line in (self.output / run.INDEX).read_bytes().splitlines()[1:]]
        self.assertEqual(index, entries)
        left = [path for path in self.output.rglob("*") if path.name == "report.json" or path.name.endswith(".partial")]
        self.assertEqual(left, [])

    def assert_refused(self, message, schedule=None, metadata=METADATA):
        index = (self.output / run.INDEX).read_bytes()
        with self.assertRaisesRegex(ValueError, message):
            run.resume_series(self.output, metadata, schedule or self.schedule)
        self.assertEqual((self.output / run.INDEX).read_bytes(), index)

    def test_interruption_in_any_sample_keeps_all_completed_rows(self):
        for completed, name in enumerate(self.rows):
            with self.subTest(name):
                self.output = self.root / name
                self.interrupt(name)
                self.assert_resumes(completed)

    def test_interruption_before_the_sample_is_saved(self):
        def replace(path, target):
            raise KeyboardInterrupt

        with patch.object(Path, "replace", replace), self.assertRaises(KeyboardInterrupt):
            self.run_series()
        self.assertTrue((self.output / "first" / "sample.json.partial").exists())
        self.assert_resumes(0)

    def test_interruption_before_the_report_is_removed(self):
        def unlink(path, missing_ok=False):
            raise KeyboardInterrupt

        with patch.object(Path, "unlink", unlink), self.assertRaises(KeyboardInterrupt):
            self.run_series()
        self.assertTrue((self.output / "first" / "sample.json").exists())
        self.assertTrue((self.output / "first" / "report.json").exists())
        self.assert_resumes(1)

    def test_interruption_before_the_index_entry(self):
        for position, name in enumerate(self.rows):
            with self.subTest(name):
                self.output = self.root / name
                self.interrupt_before_index(name)
                self.assert_resumes(position + 1)

    def test_interruption_inside_the_index_entry(self):
        self.interrupt("second")
        index = self.output / run.INDEX
        index.write_bytes(index.read_bytes()[:-10])
        (self.output / "second" / "report.json").unlink()
        (self.output / "second").rmdir()
        self.assert_resumes(1)

    def test_interruption_of_the_final_files(self):
        for name in ("results.json", "comparison.md"):
            with self.subTest(name):
                self.output = self.root / name
                entries, rows, _, _ = self.run_series()

                def replace(path, target, original=Path.replace):
                    if target.name == name:
                        raise KeyboardInterrupt
                    return original(path, target)

                with patch.object(Path, "replace", replace), self.assertRaises(KeyboardInterrupt):
                    run.write_outputs(self.output, METADATA, entries, rows)
                self.assertFalse((self.output / name).exists())
                self.assert_resumes(4)

    def test_resume_refuses_a_changed_series(self):
        self.interrupt("third")
        self.assert_refused("different metadata", metadata={**METADATA, "commit": "b" * 40})
        self.assert_refused("different sample order", dict(reversed(self.schedule.items())))
        self.assert_refused("first: not the scheduled sample", {**self.schedule, "first": identify(repetition=5)})

    def test_resume_refuses_a_tampered_index_row(self):
        self.interrupt("third")
        index = self.output / run.INDEX
        header, first, second = index.read_bytes().splitlines()
        entry = json.loads(first)
        cases = {
            "exactly the expected fields": {**entry, "Row": {"Status": "passed"}},
            "different sample order": {**entry, "Sample": "second"},
            "differs from its index entry": {**entry, "SHA256": json.loads(second)["SHA256"]},
            "first/sample.json differs": {**entry, "Bytes": entry["Bytes"] + 1},
        }
        for message, changed in cases.items():
            with self.subTest(message):
                index.write_bytes(b"\n".join((header, run.encode(changed), second, b"")))
                self.assert_refused(message)

    def test_resume_refuses_a_tampered_sample(self):
        self.interrupt("third")
        member = self.output / "first" / "sample.json"
        member.write_bytes(member.read_bytes().replace(b"[100,100]", b"[100,101]", 1))
        self.assert_refused("differs from its index entry")

    def test_resume_refuses_a_wrong_orphan(self):
        first, second = self.rows["first"], self.rows["second"]
        without_time = {key: value for key, value in first.items() if key != "ShutdownWallSeconds"}
        cases = {
            "another sample": (first, "not the scheduled sample"),
            "not an object": ([], "not the scheduled sample"),
            "changed outcome": ({**second, "Status": "passed"}, "outcome does not follow"),
            "changed reason": ({**second, "Error": "other"}, "outcome does not follow"),
            "extra field": ({**second, "Extra": 1}, "outcome does not follow"),
            "changed counts": ({**second, "Metrics": {**second["Metrics"], "ShutdownInvalid": 3}}, "each observed shutdown once"),
            "no stop time": ({**without_time, "Repetition": 1}, "incomplete evidence"),
        }
        for position, (name, (row, message)) in enumerate(cases.items()):
            with self.subTest(name):
                self.output = self.root / str(position)
                self.interrupt_before_index("second")
                (self.output / "second" / "sample.json").write_bytes(run.encode(row))
                self.assert_refused("second: .*" + message)

    def test_mismatch_keeps_index_tail_and_every_duplicate_report(self):
        for orphan in (False, True):
            with self.subTest(orphan=orphan):
                self.output = self.root / str(orphan)
                if orphan:
                    self.interrupt_before_index("second")
                else:
                    self.interrupt("third")
                first = self.output / "first" / "report.json"
                first.write_bytes(run.encode(self.rows["first"]["Metrics"]))
                index = self.output / run.INDEX
                lines = index.read_bytes().splitlines(keepends=True)
                bad = self.output / "second" / "sample.json"
                sample = json.loads(bad.read_bytes())
                sample["Metrics"]["Phases"][0]["P99NS"] += 1
                bad.write_bytes(run.encode(sample))
                if not orphan:
                    # Even a correct digest cannot make inconsistent evidence admissible.
                    lines[-1] = run.encode(run.index_entry("second", bad.read_bytes())) + b"\n"
                index.write_bytes(b"".join(lines) + b'{"partial":')
                self.assert_refused("second: .*P99")
                self.assertEqual(first.read_bytes(), run.encode(self.rows["first"]["Metrics"]))

    def test_resume_retries_interrupted_index_repair_before_cleanup(self):
        self.interrupt_before_index("second")
        first = self.output / "first" / "report.json"
        first.write_bytes(run.encode(self.rows["first"]["Metrics"]))
        index = self.output / run.INDEX
        before = index.read_bytes()
        with patch.object(Path, "replace", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            run.resume_series(self.output, METADATA, self.schedule)
        self.assertEqual(index.read_bytes(), before)
        self.assertTrue(first.exists())
        self.assert_resumes(2)

    def test_resume_refuses_a_gap(self):
        self.interrupt("second")
        (self.output / "third").mkdir()
        self.assert_refused("unexpected sample")
        self.assertTrue((self.output / "second" / "report.json").exists())

    def test_resume_keeps_a_report_that_differs_from_the_saved_one(self):
        self.interrupt_before_index("second")
        report = self.output / "second" / "report.json"
        report.write_text(json.dumps(make_report(invalid=5)))
        self.assert_refused("second: report.json differs")
        self.assertTrue(report.exists())

    def test_changed_sample_leaves_no_final_file(self):
        entries, rows, _, _ = self.run_series()
        (self.output / "second" / "sample.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "second/sample.json differs"):
            run.write_outputs(self.output, METADATA, entries, rows)
        self.assertFalse((self.output / "results.json").exists())

    def test_latencies_are_serialized_once(self):
        encoded = []

        def encode(value, original=run.encode):
            encoded.append(original(value))
            return encoded[-1]

        with patch.object(run, "encode", encode):
            entries, rows, _, _ = self.run_series()
            run.write_outputs(self.output, METADATA, entries, rows)
        self.assertEqual(sum(b'"LatencyNS"' in raw for raw in encoded), sum("Metrics" in row for row in self.rows.values()))
        members = sum(entry["Bytes"] for entry in entries)
        framing = len(b'{"metadata":' + run.encode(METADATA) + b',"samples":[' + b"," * (len(entries) - 1) + b"]}\n")
        self.assertEqual((self.output / "results.json").stat().st_size, members + framing)


if __name__ == "__main__":
    unittest.main()
