import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import call, patch

from run import (SERVER_TIMEOUT, backlog_cases, binary_identity, calibrate_send_q, diagnostic_cases, listener_cases,
                 listener_context, main, observe_client, observed, queue_row, sample, shutdown_classification,
                 run_matrix_cases, tcp_snapshot, trace_overhead, unavailable, verify_backlog)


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
