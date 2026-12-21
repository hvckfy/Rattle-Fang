import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from run import (accept_cases, accept_measurement_covered, accept_overhead, accept_samples_passed, accept_trace,
                 binary_identity, calibrate_send_q, diagnostic_cases, listener_cases, listener_context, main, observe_client,
                 observed, queue_row, sample, tcp_snapshot, trace_overhead, unavailable)


class DiagnosticTests(unittest.TestCase):
    def test_namespace_counters_match_names(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "netstat").write_text("TcpExt: Extra ListenDrops ListenOverflows\nTcpExt: 7 11 0\n")
            counters = tcp_snapshot(root)
            self.assertEqual(counters["ListenOverflows"]["value"], 0)
            self.assertEqual(counters["ListenDrops"]["value"], 11)
            self.assertIn("reason", counters["TCPSynRetrans"])
            self.assertIn("reason", counters["RetransSegs"])
            (root / "snmp").write_text("Tcp: RetransSegs Other\nTcp: 8\n")
            self.assertIsNone(tcp_snapshot(root)["RetransSegs"]["value"])

    def test_matrix_has_matched_controls(self):
        cases = list(diagnostic_cases())
        self.assertEqual(len(cases), 72)
        samples = []
        for framework, workload, clients, mode, repetition, config in cases:
            self.assertEqual(config["requests"] % clients, 0)
            samples.append(dict(framework=framework, workload=workload, clients=clients, mode=mode,
                                repetition=repetition, diagnostic=config,
                                measurement={"elapsed_seconds": 3 if config["trace"] else 2}))
        pairs = trace_overhead(samples)
        self.assertEqual(len(pairs), 8)
        self.assertTrue(all(pair["batch_elapsed_delta_percent"] == 50 for pair in pairs))


class AcceptTests(unittest.TestCase):
    def test_pairs_and_process_logs(self):
        cases = list(accept_cases())
        self.assertEqual(len(cases), 24)
        pairs, logs, first_arms = set(), set(), {}
        for first, second in zip(cases[::2], cases[1::2], strict=True):
            arm, payload, clients, mode, rep, d = first
            self.assertEqual(first[1:5], second[1:5])
            self.assertEqual({arm, second[0]}, {"stock", "probe"})
            self.assertEqual(d["order"], 1)
            self.assertEqual(second[-1], dict(d, order=2))
            pairs.add(d["pair"])
            first_arms.setdefault((payload, clients, mode, d["variant"]), set()).add(arm)
            for name in (arm, second[0]):
                logs.add(f"{d['variant']}-{payload}-{mode}-{clients}-{rep}-{name}")
        self.assertEqual(len(pairs), 12)
        self.assertEqual(len(logs), 24)
        self.assertTrue(all(arms == {"stock", "probe"} for arms in first_arms.values()))

    def test_trace_caps_windows_and_missing(self):
        with tempfile.TemporaryDirectory() as temp, patch("run.TRACE_CAPS", (3, 1)):
            path = Path(temp) / "server.stdout.log"
            prefix = ("READY 42\nFANG_EVENT 2 0 2 accepted 4 0 1 -1\nFANG_EVENT 2 0 10 accepted 4 0 2 -1\n"
                      "FANG_EVENT 2 0 25 accepted 4 0 3 -1\n")
            suffix = "FANG_END 1 0 3 3 2 0\nFANG_EVENT 2 1 -1 dequeue 5 0 3 -1\nFANG_END 1 1 1 1 0 1\n"
            path.write_text(prefix + suffix)
            trace = accept_trace(path, [5, 28], [dict(start_ns=12, end_ns=20, recv_q=1)])["value"]
            self.assertEqual((trace["overflow"], trace["missing_clock"]), (2, 1))
            self.assertEqual(trace["measurement_events"], {"accepted": 2})
            self.assertEqual(trace["measurement_coverage"]["value"],
                             dict(timestamped_events=2, accepted_events=2))
            stats = trace["measurement_intervals_ns"]
            self.assertEqual(stats["accept_gap_with_positive_queue_observation"]["value"]["maximum"], 15)
            self.assertIsNone(stats["dequeue_to_exchange"]["value"])
            for bad in (prefix, prefix + "FANG_EVENT 2 0 26 accepted 4 0 4 -1\n" + suffix,
                        prefix + suffix.replace("-1 dequeue", "-1 accepted"),
                        prefix + suffix.replace("1 1 0 1\n", "1 1 0 0\n"),
                        prefix.replace("2 0 10", "2 0 1") + suffix,
                        prefix.replace("0 3 -1", "0 2 -1") + suffix,
                        prefix + suffix.replace("3 3 2 0\n", "3 3 2 0 0\n"),
                        prefix + suffix.replace("FANG_END 1 1", "FANG_END 2 1")):
                path.write_text(bad)
                self.assertIsNone(accept_trace(path, [5, 28])["value"])

    def test_trace_requires_accept_in_host_clock_window(self):
        start = 80_000_000_000_000
        with tempfile.TemporaryDirectory() as temp, patch("run.TRACE_CAPS", (2,)):
            path = Path(temp) / "trace"
            for timestamp in (start + 10, 10):
                path.write_text(f"FANG_EVENT 2 0 {timestamp} accepted 4 0 1 -1\n"
                                f"FANG_EVENT 2 0 {start + 20} would_block -1 0 0 -1\nFANG_END 1 0 2 2 0 0\n")
                trace = accept_trace(path, [start, start + 30])
                if timestamp < start:
                    self.assertEqual(trace["value"]["measurement_events"], {"would_block": 1})
                    self.assertEqual(trace["value"]["measurement_coverage"]["reason"],
                                     "no timestamped accepted event in measurement window")
                    self.assertFalse(accept_measurement_covered(trace))
                else:
                    self.assertEqual(trace["value"]["measurement_events"], {"accepted": 1, "would_block": 1})
                    self.assertTrue(accept_measurement_covered(trace))

    def test_empty_measurement_coverage_preserves_recorder_health(self):
        start = 80_000_000_000_000
        with tempfile.TemporaryDirectory() as temp, patch("run.TRACE_CAPS", (1,)):
            path = Path(temp) / "trace"
            path.write_text(f"FANG_EVENT 2 0 {start - 10} accepted 4 0 1 -1\n"
                            "FANG_END 1 0 1 1 0 0\n")
            trace = accept_trace(path, [start, start + 100])
        self.assertEqual(trace["status"], "measured")
        self.assertEqual(trace["value"]["measurement_events"], {})
        self.assertEqual(trace["value"]["overflow"], 0)
        coverage = trace["value"]["measurement_coverage"]
        self.assertEqual(coverage["status"], "unavailable")
        self.assertEqual(coverage["reason"], "no timestamped events in measurement window")
        self.assertFalse(accept_measurement_covered(trace))
        probe = dict(status="passed", framework="probe", server_trace=trace)
        stock = dict(status="passed", framework="stock")
        self.assertFalse(accept_samples_passed([stock, probe]))
        self.assertTrue(accept_samples_passed([stock]))

    def test_admission_outcome_survives_phase_cutoff(self):
        prefix = "FANG_EVENT 2 0 5 accepted 4 0 1 -1\n"
        for kind, fd, seq, errno in (("normal_stop", -1, 0, -1), ("accepted_stop", 4, 1, -1),
                                     ("accept_fatal", -1, 0, 24), ("wait_fatal", -1, 0, 9),
                                     ("accepted_time_failure", 4, 2, -1)):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp, patch("run.TRACE_CAPS", (3,)):
                path = Path(temp) / "trace"
                path.write_text(prefix + f"FANG_EVENT 2 0 30 {kind} {fd} 0 {seq} {errno}\n"
                                + "FANG_END 1 0 3 2 0 0\n")
                trace = accept_trace(path, [5, 10])["value"]
                self.assertNotIn(kind, trace["measurement_events"])
                self.assertEqual(trace["admission_outcome"]["value"], dict(
                    kind=kind, accept_id=seq or None, monotonic_ns=30, errno=None if errno == -1 else errno))

    def test_clock_failure_does_not_close_an_accept_gap(self):
        with tempfile.TemporaryDirectory() as temp, patch("run.TRACE_CAPS", (3,)):
            path = Path(temp) / "trace"
            path.write_text(
                "FANG_EVENT 2 0 5 accepted 4 0 1 -1\n"
                "FANG_EVENT 2 0 7 accepted_time_failure 5 0 2 -1\n"
                "FANG_END 1 0 3 2 0 0\n"
            )
            trace = accept_trace(path, [1, 10])["value"]
        self.assertEqual(trace["measurement_events"]["accepted"], 1)
        self.assertEqual(trace["measurement_events"]["accepted_time_failure"], 1)
        self.assertIsNone(trace["measurement_intervals_ns"]["consecutive_accept_gap"]["value"])

    def test_empty_probe_coverage_fails_and_publishes_the_matrix(self):
        pair = "empty-coverage"
        cases = [
            ("stock", "json", 64, "new-tcp", 1, dict(pair=pair, requests=4096)),
            ("probe", "json", 64, "new-tcp", 1, dict(pair=pair, requests=4096)),
        ]
        empty_trace = observed(dict(
            lanes=[dict(lane=0, retained=1, overflow=0, missing_clock=0)],
            overflow=0,
            measurement_events={},
            measurement_coverage=unavailable("no timestamped events in measurement window"),
        ))
        rows = [
            dict(framework="stock", status="passed", diagnostic=cases[0][-1],
                 measurement=dict(elapsed_seconds=2.0)),
            dict(framework="probe", status="passed", diagnostic=cases[1][-1],
                 measurement=dict(elapsed_seconds=2.1), server_trace=empty_trace),
        ]
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(sys, "argv", ["run.py", "--matrix", "accept", "--bin-dir", temp, "--output", temp]), \
                patch("run.os.sched_getaffinity", return_value={0}), \
                patch("run.metadata", return_value={}), \
                patch("run.binary_identity", return_value={}), \
                patch("run.calibrate_send_q", return_value={"status": "passed"}), \
                patch("run.accept_cases", return_value=iter(cases)), \
                patch("run.sample", side_effect=rows):
            status = main()
            report = json.loads((Path(temp) / "accept-results.json").read_text())

        self.assertEqual(status, 1)
        self.assertEqual(report["status"], "failed")
        probe = report["samples"][1]
        self.assertEqual(probe["server_trace"]["value"]["measurement_events"], {})
        self.assertEqual(probe["server_trace"]["value"]["overflow"], 0)
        self.assertEqual(probe["server_trace"]["value"]["measurement_coverage"]["reason"],
                         "no timestamped events in measurement window")

    def test_queue_handoff_uses_id_not_recycled_descriptor(self):
        with tempfile.TemporaryDirectory() as temp, patch("run.TRACE_CAPS", (4, 1, 1)):
            path = Path(temp) / "trace"
            path.write_text("FANG_EVENT 2 0 3 accepted 9 0 1 -1\nFANG_EVENT 2 0 4 enqueued 9 1 1 -1\n"
                            "FANG_EVENT 2 0 30 accepted 9 0 2 -1\nFANG_EVENT 2 0 36 enqueued 9 1 2 -1\n"
                            "FANG_END 1 0 4 4 0 0\nFANG_EVENT 2 1 50 dequeue 9 0 2 -1\nFANG_END 1 1 1 1 0 0\n"
                            "FANG_EVENT 2 2 12 dequeue 9 0 1 -1\nFANG_END 1 2 1 1 0 0\n")
            stats = accept_trace(path, [1, 50])["value"]["measurement_intervals_ns"]
            self.assertEqual(stats["enqueue_to_dequeue"]["value"], dict(count=2, p50=8, p99=14, maximum=14))
            stats = accept_trace(path, [12, 30])["value"]["measurement_intervals_ns"]
            self.assertIsNone(stats["enqueue_to_dequeue"]["value"])

    def test_failed_or_absent_pair_is_not_overhead(self):
        stock = dict(framework="stock", diagnostic={"pair": "x"}, status="passed",
                     measurement={"elapsed_seconds": 2})
        probe = dict(stock, framework="probe", status="failed", measurement={"elapsed_seconds": 1})
        self.assertIsNone(accept_overhead([stock])["x"]["value"])
        self.assertIsNone(accept_overhead([stock, probe])["x"]["value"])
        probe["status"] = "passed"
        self.assertEqual(accept_overhead([probe, stock])["x"]["value"]["elapsed_delta_percent"], -50)

    def test_missing_trace_preserves_server_failure_and_identity(self):
        with tempfile.TemporaryDirectory() as temp, patch("run.subprocess.Popen") as popen, \
                patch("run.await_port", side_effect=RuntimeError("server exited before readiness")):
            root = Path(temp)
            executable = root / "probe"
            executable.touch()
            popen.return_value.pid = 42
            popen.return_value.wait.return_value = 7
            row = sample("probe", "json", 64, "new-tcp", 1, {"probe": executable}, root, {},
                         {"variant": "test", "pair": "matched", "order": 2})
            self.assertEqual((row["pid"], row["server_exit_code"], row["status"]), (42, 7, "failed"))
            self.assertIn("before readiness", row["reason"])
            self.assertIsNone(row["server_trace"]["value"])
            self.assertIsNone(row["measurement"])
            self.assertEqual(row["phase_windows_monotonic_ns"], {})


class ListenerTests(unittest.TestCase):
    endpoint = "127.0.0.1:4096"
    line = "LISTEN 0 128 127.0.0.1:4096 0.0.0.0:* ino:42 sk:10"

    def test_exact_single_listener(self):
        self.assertEqual(queue_row(self.line, self.endpoint), dict(inode=42, recv_q=0, send_q=128))
        for text in ("", self.line + "\n" + self.line, self.line.replace("4096", "40960"),
                     self.line.replace("LISTEN", "ESTAB"), self.line.replace("ino:42", "ino:0"),
                     self.line.replace("ino:42", "ino:42 ino:43"), self.line.replace("0 128", "? 128")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                queue_row(text, self.endpoint)

    def test_namespace_and_descriptor_required(self):
        with tempfile.TemporaryDirectory() as temp, patch("run.read_queue") as read:
            proc = Path(temp)
            for name in ("self", "17"):
                (proc / name / "ns").mkdir(parents=True)
                (proc / name / "ns/net").symlink_to("net:[1]")
            (proc / "17/fd").mkdir()
            somaxconn = proc / "sys/net/core/somaxconn"
            somaxconn.parent.mkdir(parents=True)
            somaxconn.write_text("128\n")
            calibration = dict(status="passed", netns="net:[1]", somaxconn=128)
            fd = proc / "17/fd/8"
            fd.symlink_to("socket:[420]")
            read.return_value = queue_row(self.line, self.endpoint)
            self.assertIn("reason", listener_context(17, 4096, calibration, proc)["identity"])
            fd.unlink()
            fd.symlink_to("socket:[42]")
            ctx = listener_context(17, 4096, calibration, proc)
            self.assertEqual(ctx["identity"]["value"]["fd"], "8")
            self.assertIn("reason", ctx["sysctls"]["net/ipv4/tcp_syncookies"])
            read.reset_mock()
            failed = dict(status="unavailable", reason="indistinguishable")
            self.assertIn("indistinguishable", listener_context(17, 4096, failed, proc)["identity"]["reason"])
            read.assert_not_called()
            somaxconn.write_text("512\n")
            self.assertIn("no longer matches", listener_context(17, 4096, calibration, proc)["identity"]["reason"])
            read.assert_not_called()
            somaxconn.write_text("128\n")
            somaxconn.unlink()
            self.assertIn("somaxconn unavailable", listener_context(17, 4096, calibration, proc)["identity"]["reason"])
            read.assert_not_called()
            somaxconn.write_text("128\n")
            observer_netns = proc / "self/ns/net"
            observer_netns.unlink()
            self.assertIn(
                "observer network namespace unavailable",
                listener_context(17, 4096, calibration, proc)["identity"]["reason"],
            )
            read.assert_not_called()
            observer_netns.symlink_to("net:[2]")
            read.reset_mock()
            server_netns = proc / "17/ns/net"
            server_netns.unlink()
            self.assertIn(
                "server network namespace unavailable",
                listener_context(17, 4096, calibration, proc)["identity"]["reason"],
            )
            read.assert_not_called()
            server_netns.symlink_to("net:[1]")
            self.assertIn("reason", listener_context(17, 4096, calibration, proc)["identity"])
            read.assert_not_called()

    def test_disposable_listener_calibration(self):
        for limit, queues, inode, reason in ((128, (64, 128), 42, None),
                                             (32, (32, 32), 42, "indistinguishable"),
                                             (128, (64, 256), 42, "differs"),
                                             (128, (64,), 43, "inode mismatch")):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temp, \
                    patch("run.socket.socket") as create, patch("run.read_queue") as read:
                proc = Path(temp)
                for directory in ("self/fd", "self/ns", "sys/net/core"):
                    (proc / directory).mkdir(parents=True)
                (proc / "self/ns/net").symlink_to("net:[1]")
                (proc / "self/fd/8").symlink_to("socket:[42]")
                (proc / "sys/net/core/somaxconn").write_text(str(limit))
                listener = create.return_value.__enter__.return_value
                listener.fileno.return_value = 8
                listener.getsockname.return_value = ("127.0.0.1", 4096)
                read.side_effect = [dict(recv_q=0, send_q=q, inode=inode) for q in queues]
                result = calibrate_send_q(proc)
                self.assertEqual(create.return_value.__exit__.call_count, len(queues))
                self.assertEqual([call.args[0] for call in listener.listen.call_args_list], [64, 256][:len(queues)])
                if reason is None:
                    self.assertEqual(result["status"], "passed")
                    self.assertEqual([p["send_q"] for p in result["probes"]], list(queues))
                else:
                    self.assertEqual(result["status"], "unavailable")
                    self.assertIn(reason, result["reason"])

    def test_queue_sampling_requires_identity_and_matching_inode(self):
        for enabled, identity, reason in ((True, unavailable("unknown owner"), "unknown owner"),
                                          (False, observed({"inode": 42}), "disabled"),
                                          (True, observed({"inode": 41}), "inode changed")):
            with patch("run.subprocess.Popen") as popen, patch("run.read_queue") as read:
                client = popen.return_value.__enter__.return_value
                client.poll.return_value = None
                read.return_value = queue_row(self.line, self.endpoint)
                data = {}
                observe_client([], None, None, {}, 4096, identity, enabled, data)
                self.assertEqual(read.call_count, int(enabled and identity["value"] is not None))
                self.assertEqual(data["samples"], [])
                self.assertIn(reason, data["stop_reason"])

    def test_sampler_spaces_calls_from_completion_and_caps(self):
        now = 0.0
        starts = []

        def read(port, timeout):
            nonlocal now
            starts.append(now)
            now += 0.030
            return queue_row(self.line, self.endpoint)

        def wait(timeout):
            nonlocal now
            if timeout < 1:
                now += timeout
                raise subprocess.TimeoutExpired([], timeout)
            client.poll.return_value = 0

        with patch("run.subprocess.Popen") as popen, patch("run.time.monotonic", lambda: now), \
                patch("run.read_queue", read), patch("run.SS_LIMIT", 3):
            client = popen.return_value.__enter__.return_value
            client.poll.return_value = None
            client.wait.side_effect = wait
            data = {}
            observe_client([], None, None, {}, 4096, observed({"inode": 42}), True, data)
            self.assertTrue(data["truncated"])
            self.assertEqual(len(starts), 3)
            self.assertAlmostEqual(starts[-1], 0.1)
            self.assertAlmostEqual(data["samples"][1]["start_gap_ms"], 50)
            self.assertAlmostEqual(data["samples"][1]["duration_ms"], 30)

    def test_client_timeout_reaps_process(self):
        with patch("run.subprocess.Popen") as popen:
            client = popen.return_value.__enter__.return_value
            client.poll.return_value = None
            client.wait.side_effect = [subprocess.TimeoutExpired([], 120), -9]
            data = {}
            with self.assertRaises(subprocess.TimeoutExpired):
                observe_client([], None, None, {}, 4096, unavailable("no identity"), True, data)
            client.kill.assert_called_once_with()
            client.wait.assert_called_with()
            self.assertIn("timed out", data["stop_reason"])

    def test_process_matrix_and_artifact_identity(self):
        cases = list(listener_cases())
        self.assertEqual(len(cases), 24)
        stock = set()
        for first, second in zip(cases[::2], cases[1::2], strict=True):
            framework, workload, clients, mode, rep, condition = first
            self.assertEqual(first[1:], second[1:])
            self.assertEqual((framework, second[0]), ("fang", "gin") if rep == 1 else ("gin", "fang"))
            self.assertEqual((workload, mode), ("json", "new-tcp"))
            cell = (clients, condition["requests"], condition["stagger_ms"])
            if condition["trace"] and condition["sampling"]:
                stock.add((rep, cell))
            else:
                self.assertEqual(cell, (1024, 4096, 0))
                self.assertNotEqual(condition["trace"], condition["sampling"])
        self.assertEqual(stock, {(rep, cell) for rep in (1, 2) for cell in
                                 ((64, 4096, 0), (1024, 4096, 0), (1024, 4096, 50), (1024, 16384, 0))})
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "client"
            binary.write_bytes(b"abc")
            self.assertEqual(binary_identity({"client": binary})["client"], {
                "bytes": 3, "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            })
