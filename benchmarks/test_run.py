import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import call, patch

from run import (SERVER_TIMEOUT, adaptive_cases, keratine_cases, accept_cases, accept_measurement_covered, accept_overhead, accept_samples_passed,
                 accept_trace, backlog_cases, binary_identity, calibrate_send_q, connection_tracking, context_switches,
                 diagnostic_cases, latency_cases, latency_comparisons, listener_cases, listener_context, main,
                 observe_client, observed, queue_row, run_matrix_cases, sample, shutdown_classification, tcp_snapshot,
                 memory_cases, process_memory, stack_mapping_residency, server_command, sse_cases, trace_overhead, unavailable,
                 verify_backlog, waiting_cases, waiting_async_cases)


class DiagnosticTests(unittest.TestCase):
    def test_backlog_pairs_hold_load_fixed_and_reverse_order(self):
        cases = list(backlog_cases())
        self.assertEqual(len(cases), 16)
        cells = set()
        for a, b in zip(cases[::2], cases[1::2], strict=True):
            self.assertEqual(a[:5], b[:5])
            self.assertEqual(a[:4], ("fang", "json", 1024, "new-tcp"))
            self.assertEqual([x[-1]["requested_backlog"] for x in (a, b)],
                             [128, 4096] if a[4] == 1 else [4096, 128])
            for key in ("requests", "stagger_ms", "trace", "sampling"):
                self.assertEqual(a[-1][key], b[-1][key])
            self.assertTrue(a[-1]["trace"] and a[-1]["sampling"])
            cells.add((a[4], a[-1]["requests"], a[-1]["stagger_ms"]))
        self.assertEqual(cells, {(r, n, s) for r in (1, 2) for n in (4096, 16384) for s in (0, 50)})

    def test_backlog_requires_measured_distinct_limits(self):
        listener = {"identity": observed({"send_q": 1024}), "sysctls": {"net/core/somaxconn": observed(1024)}}
        verify_backlog(listener, 4096)
        with self.assertRaisesRegex(ValueError, "differs"):
            verify_backlog(listener, 128)
        listener["sysctls"]["net/core/somaxconn"] = observed(128)
        listener["identity"] = observed({"send_q": 128})
        with self.assertRaisesRegex(ValueError, "distinct"):
            verify_backlog(listener, 4096)
        listener["identity"] = unavailable("inode mismatch")
        with self.assertRaisesRegex(ValueError, "inode mismatch"):
            verify_backlog(listener, 128)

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

    def test_backlog_matrix_retains_all_samples_after_failed_sample(self):
        cases = list(backlog_cases())
        seen = []

        def fake_sample(framework, workload, clients, mode, repetition, binaries, output, env,
                        diagnostic, calibration):
            index = len(seen)
            seen.append((framework, workload, clients, mode, repetition, diagnostic["requested_backlog"]))
            return {
                "framework": framework, "workload": workload, "clients": clients, "mode": mode,
                "repetition": repetition, "diagnostic": diagnostic,
                "status": "failed" if index == 0 else "passed",
                "reason": "measured workload failed" if index == 0 else None,
                "logs": f"sample-{index}",
                "measurement": {"status": "failed" if index == 0 else "passed",
                                "errors": 4 if index == 0 else 0, "unattempted": 3 if index == 0 else 0},
            }

        with tempfile.TemporaryDirectory() as temp, \
                patch("run.metadata", return_value={"fang_commit": "test"}), \
                patch("run.binary_identity", return_value={}), \
                patch("run.calibrate_send_q", return_value={"status": "passed", "probes": []}), \
                patch("run.sample", side_effect=fake_sample) as sample, \
                patch.object(sys, "argv", ["run.py", "--matrix", "backlog", "--bin-dir", temp, "--output", temp]):
            status = main()
            result = json.loads((Path(temp) / "backlog-results.json").read_text())
            summary_text = (Path(temp) / "summary.md").read_text()
        self.assertEqual(status, 1)
        self.assertEqual(sample.call_count, len(cases))
        self.assertEqual(seen, [(f, w, c, m, r, d["requested_backlog"]) for f, w, c, m, r, d in cases])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["samples"]), 16)
        self.assertEqual([row["status"] for row in result["samples"]], ["failed"] + ["passed"] * 15)
        self.assertEqual(result["samples"][0]["measurement"]["errors"], 4)
        self.assertEqual(result["samples"][0]["measurement"]["unattempted"], 3)
        self.assertIn("16 process records", summary_text)

    def test_non_backlog_matrix_stops_after_first_failed_sample(self):
        cases = [("fang", "json", 1, "new-tcp", 1, {}), ("fang", "json", 1, "new-tcp", 2, {})]
        seen, published = [], []
        report = {"samples": [], "status": "incomplete"}

        def run_sample(*case):
            seen.append(case)
            return {"status": "failed", "logs": "sample-0", "reason": "measured workload failed"}

        status = run_matrix_cases("diagnostic", cases, report, lambda: published.append(True), run_sample)
        self.assertEqual(status, 1)
        self.assertEqual(seen, [cases[0]])
        self.assertEqual(len(report["samples"]), 1)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(len(published), 1)

    def test_backlog_shutdown_classification(self):
        self.assertEqual(shutdown_classification(False, 0), "clean")
        self.assertEqual(shutdown_classification(True, -9), "harness-timeout/forced-kill")
        self.assertEqual(shutdown_classification(True, None), "harness-timeout/forced-kill")
        self.assertEqual(shutdown_classification(False, 1), "server-exited-nonzero")

    def _sample_with_shutdown(self, diagnostic, waits):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            binary = output / "fang"
            binary.write_bytes(b"x")
            with patch("run.subprocess.Popen") as popen, \
                    patch("run.await_port", return_value=4096), \
                    patch("run.request_phase", return_value=({"status": "passed"}, None)), \
                    patch("run.peak_rss", return_value=observed(1)), \
                    patch("run.listener_context", return_value={"identity": observed({"send_q": 128})}):
                server = popen.return_value
                server.wait.side_effect = waits
                report = sample("fang", "json", 1, "new-tcp", 1,
                                {"fang": binary, "client": binary}, output, {}, diagnostic)
                return report, server

    def test_only_the_128_arm_overrides_the_default_backlog(self):
        for requested, options in ((128, ["--backlog=128"]), (4096, [])):
            with self.subTest(requested=requested):
                diagnostic = {"variant": "backlog", "requested_backlog": requested, "requests": 4096}
                with patch("run.subprocess.Popen", side_effect=OSError("not started")) as popen, \
                        tempfile.TemporaryDirectory() as temp:
                    binary = Path(temp) / "fang"
                    binary.write_bytes(b"x")
                    sample("fang", "json", 1, "new-tcp", 1, {"fang": binary, "client": binary}, Path(temp), {},
                           diagnostic)
                self.assertEqual(popen.call_args.args[0], [binary, *options])

    def test_sample_backlog_shutdown_paths_and_schema_gate(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        for waits, status, exit_code, shutdown, reason in (
            ([0], "passed", 0, "clean", None),
            ([1], "failed", 1, "server-exited-nonzero", "server did not shut down cleanly: 1"),
            ([subprocess.TimeoutExpired([], SERVER_TIMEOUT), -9], "failed", -9,
             "harness-timeout/forced-kill", "server did not shut down cleanly: -9"),
        ):
            with self.subTest(shutdown=shutdown):
                report, server = self._sample_with_shutdown(backlog, waits)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["server_exit_code"], exit_code)
                self.assertEqual(report["shutdown"], shutdown)
                self.assertIsNotNone(report["shutdown_ms"])
                self.assertGreaterEqual(report["shutdown_ms"], 0)
                self.assertEqual(report["reason"], reason)
                if shutdown == "harness-timeout/forced-kill":
                    server.kill.assert_called_once_with()
                    self.assertEqual(server.wait.call_args_list, [call(timeout=SERVER_TIMEOUT), call()])
                else:
                    server.kill.assert_not_called()
                    self.assertEqual(server.wait.call_args_list, [call(timeout=SERVER_TIMEOUT)])
        for diagnostic in (None, {"variant": "baseline", "requests": 4096, "trace": True},
                           {"variant": "stock", "requests": 4096, "trace": True, "sampling": True}):
            with self.subTest(diagnostic=diagnostic):
                report, server = self._sample_with_shutdown(diagnostic, [0])
                self.assertEqual(report["status"], "passed")
                self.assertNotIn("shutdown", report)
                self.assertIsNotNone(report["shutdown_ms"])
                server.kill.assert_not_called()
                self.assertEqual(server.wait.call_args_list, [call(timeout=SERVER_TIMEOUT)])

    def test_backlog_records_a_failed_sample_shutdown_result(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            binary = output / "fang"
            binary.write_bytes(b"x")
            with patch("run.subprocess.Popen") as popen, \
                    patch("run.await_port", return_value=4096), \
                    patch("run.request_phase", side_effect=[
                        ({"status": "passed"}, None), ({"status": "passed"}, None), ({"status": "failed"}, None)
                    ]), \
                    patch("run.peak_rss", return_value=observed(1)), \
                    patch("run.listener_context", return_value={"identity": observed({"send_q": 128})}):
                server = popen.return_value
                server.wait.return_value = 0
                report = sample("fang", "json", 1, "new-tcp", 1,
                                {"fang": binary, "client": binary}, output, {}, backlog)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "measured workload failed")
        self.assertEqual(report["shutdown"], "clean")
        self.assertIsNotNone(report["shutdown_ms"])
        server.kill.assert_not_called()

    def test_backlog_records_pre_start_failure(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            binary = output / "fang"
            binary.write_bytes(b"x")
            with patch("run.subprocess.Popen", side_effect=OSError("cannot start")), \
                    patch("run.await_port", return_value=4096):
                report = sample("fang", "json", 1, "new-tcp", 1,
                                {"fang": binary, "client": binary}, output, {}, backlog)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "cannot start")
        self.assertEqual(report["shutdown"], "not-started")
        self.assertIsNone(report["shutdown_ms"])

    def test_backlog_reports_unknown_shutdown_after_server_starts(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        report, server = self._sample_with_shutdown(backlog, [OSError("wait failed")])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "wait failed")
        self.assertEqual(report["shutdown"], "started/unknown")
        self.assertIsNone(report["shutdown_ms"])
        server.kill.assert_not_called()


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


def latency_row(arm, repetition, rps=1000.0, p99=1.0, status="passed", clients=16, cpu_ticks=50):
    failed = status != "passed"
    return dict(
        framework=arm, workload="json", clients=clients, mode="new-tcp", repetition=repetition, status=status,
        reason="measured workload failed" if failed else None, logs=f"{arm}-{repetition}",
        server_peak_rss_bytes=observed(4 * 2**20),
        measurement=dict(
            successes=1000, errors=2 if failed else 0, unattempted=3 if failed else 0,
            requests_ge_100ms=1, requests_ge_1s=0, requests_per_second=None if failed else rps,
            latency_ms=None if failed else dict(p50=0.5, p95=0.8, p99=p99),
            server_cpu_window=dict(delta_ticks=cpu_ticks, ticks_per_second=100),
            server_context_switches=dict(before=observed(500), after=observed(2500)),
            client_cpu=dict(seconds=0.25)))


class WaitingTests(unittest.TestCase):
    def test_memory_matrix_rotates_worker_counts(self):
        cases = list(memory_cases())
        self.assertEqual(len(cases), 75)
        positions = {}
        for start in range(0, 75, 5):
            block = cases[start:start + 5]
            self.assertEqual({case[5]["workers"] for case in block}, {64, 256, 512, 768, 1024})
            self.assertEqual(len({(case[2], case[4], case[5]["wait_ms"]) for case in block}), 1)
            for position, case in enumerate(block):
                self.assertTrue(case[5]["memory_profile"])
                positions.setdefault((case[2], case[5]["wait_ms"], case[5]["workers"]), []).append(position)
        self.assertEqual(len(positions), 15)
        self.assertTrue(all(sorted(seen) == list(range(5)) for seen in positions.values()))

    def test_memory_snapshot_reports_bytes_and_thread_count(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "42").mkdir()
            (root / "42/status").write_text("VmRSS:\t128 kB\nVmSize:\t1024 kB\nThreads:\t66\n")
            (root / "42/smaps_rollup").write_text("Rss: 128 kB\nPrivate_Dirty: 64 kB\n")
            (root / "42/smaps").write_text("example mapping\n")
            result = process_memory(42, root, "ready", keep_maps=True, proc=root)
            self.assertEqual(result["status"]["value"], dict(VmRSS=131072, VmSize=1048576, Threads=66))
            self.assertEqual(result["smaps_rollup"]["value"]["Private_Dirty"], 65536)
            self.assertEqual((root / "ready.smaps").read_text(), "example mapping\n")
            self.assertEqual(process_memory(43, root, "missing", proc=root)["status"]["status"], "unavailable")

    def test_stack_mapping_attribution_deduplicates_and_reports_coverage(self):
        maps = (
            "1000-3000 rw-p 00000000 00:00 0\nRss: 8 kB\nPss: 6 kB\nPrivate_Dirty: 4 kB\n"
            "4000-8000 rw-p 00000000 00:00 0 [stack]\nRss: 4 kB\nPss: 4 kB\nPrivate_Dirty: 4 kB\n"
            "9000-a000 rw-p 00000000 08:02 2 /file\nRss: 4 kB\n"
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tasks = root / "42/task"
            for tid, line in enumerate(("0 0x0 0x0 0x0 0x0 0x0 0x0 0x2000 0x10",
                                        "-1 0x2100 0x10", "-1 0x7000 0x10",
                                        "running", "-1 0x9500 0x10", "bad record", None)):
                task = tasks / str(tid)
                task.mkdir(parents=True)
                if line is not None:
                    (task / "syscall").write_text(line)
            result = stack_mapping_residency(42, maps, root)
            self.assertEqual(result["status"], "measured")
            value = result["value"]
            self.assertEqual(value["coverage"], dict(threads=7, sampled=7, matched=3, running=1,
                                                     inaccessible=1, malformed=1, outside_candidate=1, capped=0))
            self.assertEqual(value["unique_mappings"], 2)
            self.assertEqual(value["size_bytes"], 24576)
            self.assertEqual(value["rss_bytes"], 12288)
            self.assertEqual(value["pss_bytes"], 10240)
            self.assertEqual(value["private_dirty_bytes"], 8192)
            empty = stack_mapping_residency(42, "1000-3000 r--p 00000000 00:00 0", root)
            self.assertEqual(empty["status"], "unavailable")
            self.assertEqual(empty["coverage"]["matched"], 0)

    def test_sse_matrix_rotates_all_four_arms(self):
        cases = list(sse_cases())
        self.assertEqual(len(cases), 16)
        for start in range(0, 16, 4):
            block = cases[start:start + 4]
            self.assertEqual({case[:2] for case in block}, {('fang', 64), ('fang', 256), ('fang', 1024), ('gin', None)})
            self.assertEqual(len({case[2] for case in block}), 1)
        for arm in {case[:2] for case in cases}:
            self.assertEqual(sorted(i % 4 for i, case in enumerate(cases) if case[:2] == arm), [0, 1, 2, 3])

    def test_waiting_matrix_covers_worker_counts_delays_and_rotates(self):
        cases = list(waiting_cases())
        self.assertEqual(len(cases), 400)
        positions = {}
        for start in range(0, len(cases), 4):
            block = cases[start:start + 4]
            self.assertEqual(len({(case[1:5], case[5]["wait_ms"], case[5]["requests"])
                                  for case in block}), 1)
            arms = {(case[0], case[5].get("workers")) for case in block}
            self.assertEqual(arms, {("fang", 64), ("fang", 256), ("fang", 1024), ("gin", None)})
            for position, (framework, workload, clients, mode, _, options) in enumerate(block):
                self.assertEqual(options["requests"] % clients, 0)
                self.assertFalse(options["trace"])
                key = (framework, options.get("workers"), workload, mode, clients, options["wait_ms"])
                positions.setdefault(key, []).append(position)
        self.assertEqual(len(positions), 100)
        self.assertTrue(all(sorted(seen) == [0, 1, 2, 3] for seen in positions.values()))
        self.assertEqual({(case[5]["wait_ms"], case[2]) for case in cases if case[5]["wait_ms"]},
                         {(delay, clients) for delay in (1, 20, 100) for clients in (64, 256, 1024)})

    def test_adaptive_matrix_rotates_arms_and_preserves_burst_load(self):
        cases = list(adaptive_cases())
        self.assertEqual(len(cases), 36)
        self.assertEqual(len({(row[1:5], row[-1]["variant"]) for row in cases}), len(cases))
        order = ["fixed-64", "fixed-1024", "adaptive"]
        for start in range(0, len(cases), 3):
            group = cases[start:start + 3]
            first = group[0][4] - 1
            self.assertEqual([row[-1]["arm"] for row in group], order[first:] + order[:first])
            self.assertEqual(len({(row[1:5], row[-1]["requests"], row[-1]["wait_ms"]) for row in group}), 1)
            self.assertTrue(all(row[-1]["adaptive_profile"] for row in group))
        self.assertEqual(server_command("fang", {"adaptive": True, "wait_ms": 20}),
                         ["fang", "--adaptive", "--wait-ms=20"])

    def test_async_waiting_arms_and_equal_request_counts(self):
        cases = list(waiting_async_cases())
        self.assertEqual(len(cases), 225)
        order = [("fang", 64), ("fang", 256), ("fang", 1024), ("gin", None), ("axum", None)]
        for i in range(0, len(cases), 5):
            group = cases[i:i + 5]
            rep = group[0][4]
            first = (rep - 1) % len(order)
            self.assertEqual([(row[0], row[-1].get("workers")) for row in group], order[first:] + order[:first])
            self.assertEqual(len({(row[1:5], row[-1]["wait_ms"], row[-1]["requests"]) for row in group}), 1)
            self.assertEqual(group[0][-1]["requests"], 16384)
            self.assertTrue(all(row[-1]["extended_tail"] for row in group))

    def test_keratine_matrix_matches_backlog_workers_and_rotates(self):
        cases = list(keratine_cases())
        self.assertEqual(len(cases), 96)
        for start in range(0, len(cases), 2):
            a, b = cases[start:start + 2]
            self.assertEqual(a[1:], b[1:])
            self.assertEqual((a[0], b[0]), ("fang", "keratine") if a[4] % 2 else ("keratine", "fang"))
            self.assertEqual(a[-1]["workers"], 64)
            self.assertEqual(a[-1]["requested_backlog"], 128)
            self.assertFalse(a[-1]["sampling"])
            self.assertEqual(a[-1]["requests"], min(16384, a[2] * 4096))
            self.assertLessEqual(a[-1]["requests"] // a[2], 4096)

    def test_waiting_server_options_do_not_change_stock_command(self):
        self.assertEqual(server_command("server", None), ["server"])
        self.assertEqual(server_command("server", {"requested_backlog": 128}), ["server", "--backlog=128"])
        self.assertEqual(server_command("fang", {"wait_ms": 20, "workers": 256}),
                         ["fang", "--workers=256", "--wait-ms=20"])
        self.assertEqual(server_command("gin", {"wait_ms": 20}), ["gin", "--wait-ms=20"])


class LatencyTests(unittest.TestCase):
    def test_each_arm_holds_each_position_equally_often(self):
        arms = ("fang", "a" * 40, "gin")
        cases = list(latency_cases(arms))
        positions, cells = {}, set()
        for start in range(0, len(cases), len(arms)):
            block = cases[start:start + len(arms)]
            self.assertEqual(len({case[1:5] for case in block}), 1)
            self.assertEqual({case[0] for case in block}, set(arms))
            for position, (arm, workload, clients, mode, _, config) in enumerate(block):
                self.assertEqual(config["requests"] % clients, 0)
                self.assertFalse(config["trace"])
                cells.add((workload, clients, mode))
                positions.setdefault((arm, workload, clients, mode), []).append(position)
        self.assertEqual(len(cells), 16)
        self.assertEqual(len(positions), 48)
        self.assertTrue(all(sorted(seen) == [0, 0, 1, 1, 2, 2] for seen in positions.values()))

    def test_context_switches_cover_every_thread(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            for thread, counts in ((42, (5, 7)), (43, (11, 0))):
                task = proc / "42/task" / str(thread)
                task.mkdir(parents=True)
                (task / "status").write_text("Name:\tfang\nvoluntary_ctxt_switches:\t{}\n"
                                             "nonvoluntary_ctxt_switches:\t{}\n".format(*counts))
            self.assertEqual(context_switches(42, proc)["value"], 23)
            self.assertIn("reason", context_switches(41, proc))
            (task / "status").write_text("voluntary_ctxt_switches:\tunknown\n")
            self.assertIn("reason", context_switches(42, proc))

    def test_connection_tracking_reports_unreadable_counters(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "nf_conntrack_count").write_text("12\n")
            tracking = connection_tracking(Path(temp))
        self.assertEqual(tracking["nf_conntrack_count"], observed(12))
        self.assertIn("reason", tracking["nf_conntrack_max"])

    def test_comparison_pairs_repetitions_and_keeps_failures(self):
        rows = [latency_row("base", rep, rps, p99) for rep, rps, p99 in
                ((1, 1000.0, 10.0), (2, 2000.0, 20.0), (3, 1000.0, 40.0), (5, 1000.0, 1.0))]
        rows += [latency_row("fang", rep, rps, p99) for rep, rps, p99 in
                 ((1, 1100.0, 5.0), (2, 2000.0, 15.0), (3, 900.0, 20.0))]
        rows.append(latency_row("fang", 4, status="failed"))
        base, fang = latency_comparisons(rows, "base")
        self.assertIsNone(base["change_percent"])
        self.assertEqual((fang["samples"], fang["passed"], fang["errors"], fang["requests_ge_100ms"]), (4, 3, 5, 4))
        self.assertEqual(fang["values"]["p99_ms"], dict(median=15.0, minimum=5.0, maximum=20.0))
        self.assertEqual(fang["change_percent"]["p99_ms"], dict(median=-50.0, minimum=-50.0, maximum=-25.0))
        change = fang["change_percent"]["requests_per_second"]
        for name, percent in (("median", 0), ("minimum", -10), ("maximum", 10)):
            self.assertAlmostEqual(change[name], percent)
        self.assertAlmostEqual(fang["values"]["server_cpu_us_per_request"]["median"], 500)
        self.assertAlmostEqual(fang["values"]["client_cpu_us_per_request"]["median"], 250)
        self.assertAlmostEqual(fang["values"]["server_switches_per_request"]["median"], 2)

    def test_comparison_reports_missing_metrics_and_reference(self):
        rows = [latency_row("fang", 1, cpu_ticks=None), latency_row("gin", 1, status="failed")]
        fang, gin = latency_comparisons(rows, "gin")
        self.assertIsNone(fang["values"]["server_cpu_us_per_request"])
        self.assertIsNone(fang["change_percent"]["p99_ms"])
        self.assertEqual((gin["passed"], gin["values"]), (0, {}))

    def test_matrix_completes_after_a_failed_sample(self):
        revision, seen = "b" * 40, []

        def fake_sample(framework, workload, clients, mode, repetition, *_):
            seen.append(framework)
            return dict(latency_row(framework, repetition, status="failed" if len(seen) == 1 else "passed",
                                    clients=clients), workload=workload, mode=mode)

        with tempfile.TemporaryDirectory() as temp, \
                patch("run.metadata", return_value={"fang_commit": "test", "cpu_model": "test"}), \
                patch("run.binary_identity", return_value={}), \
                patch("run.sample", side_effect=fake_sample), \
                patch.object(sys, "argv", ["run.py", "--matrix", "latency", "--revision", revision,
                                           "--bin-dir", temp, "--output", temp]):
            status = main()
            result = json.loads((Path(temp) / "latency-results.json").read_text())
            text = (Path(temp) / "summary.md").read_text()
        self.assertEqual((status, result["status"], result["reference"]), (1, "failed", revision))
        self.assertEqual(set(result["metadata"]["connection_tracking"]), {"before", "after"})
        self.assertEqual(seen[:4], ["fang", revision, "gin", "axum"])
        self.assertEqual(len(result["samples"]), 384)
        self.assertEqual(len(result["comparisons"]), 64)
        self.assertIn("| plaintext | keep-alive | 16 | fang | 5/6 | 1,000 | 0.500 | 0.80 | 1.00 (1.00 to 1.00) "
                      "| 6 | 0 | 5 | 500.0 | 2.00 | 4.0 |", text)
        for target in ("gin", "axum"):
            self.assertIn(f"| json | new-tcp | 1024 | {target} | +0.0 (+0.0 to +0.0) |", text)

    def test_routine_matrix_compares_fang_with_each_target(self):
        seen = []

        def fake_sample(framework, workload, clients, mode, repetition, *args):
            seen.append(framework)
            self.assertEqual(args[-2]["requested_backlog"], 4096)
            self.assertFalse(args[-2]["sampling"])
            row = latency_row(framework, repetition, rps={"fang": 1000.0, "gin": 500.0, "axum": 2000.0, "keratine": 800.0}[framework],
                              clients=clients)
            return dict(row, workload=workload, mode=mode, executable_bytes=1, server_cpu_percent=observed(100))

        with tempfile.TemporaryDirectory() as temp, \
                patch("run.metadata", return_value={"fang_commit": "test"}), \
                patch("run.calibrate_send_q", return_value={}), \
                patch("run.sample", side_effect=fake_sample), \
                patch.object(sys, "argv", ["run.py", "--matrix", "routine", "--bin-dir", temp, "--output", temp]):
            self.assertEqual(main(), 0)
            result = json.loads((Path(temp) / "results.json").read_text())
            text = (Path(temp) / "summary.md").read_text()
        self.assertEqual(seen[:8], ["fang", "gin", "axum", "keratine", "keratine", "axum", "gin", "fang"])
        self.assertEqual((len(result["samples"]), len(result["comparisons"])), (64, 24))
        self.assertIn("| plaintext | keep-alive | 1 | Gin | 1000.00 | 500.00 | +100.00% | +0.00% |", text)
        self.assertIn("| plaintext | keep-alive | 1 | Axum | 1000.00 | 2000.00 | -50.00% | +0.00% |", text)
        self.assertIn("| plaintext | keep-alive | 1 | Keratine | 1000.00 | 800.00 | +25.00% | +0.00% |", text)

    def test_revision_requires_the_latency_matrix(self):
        with patch.object(sys, "argv", ["run.py", "--matrix", "routine", "--revision", "c" * 40,
                                        "--bin-dir", "unused", "--output", "unused"]), \
                patch("sys.stderr"), self.assertRaises(SystemExit):
            main()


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
