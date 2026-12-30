"""The fixture uses complete batches. No clocks or live listeners are required."""

from collections import Counter, defaultdict
from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare
import observations as obs


MODES = [dict(open=o, reconnect=r)
         for o in ("inline", "preopen") for r in ("aligned", "shifted")]


def sample(mode, trace=False):
    pre = mode["open"] == "preopen"
    sizes = [obs.lengths(i, mode["reconnect"] == "shifted") for i in range(1024)]
    raw = dict(**mode, latency_ns=[100] * 65536, elapsed_ns=8000, setup_ns=40 if pre else 0,
               connections=4096, dial_attempts=4096, segments=sizes, preopen_errors=0, errors=[])
    if trace:
        raw["workers"] = []
        for lengths in sizes:
            w = dict(ready_ns=-50, released_ns=3, started_ns=5, completed_ns=7800, requests=[])
            if pre:
                w.update(preopen_start_ns=-39, preopen_end_ns=-1)
            for i, length in enumerate(lengths):
                for j in range(length):
                    t = 10 + 120 * len(w["requests"])
                    req = dict(start_ns=t, exchange_start_ns=t+10, first_response_byte_ns=t+30, validated_ns=t+100)
                    if j == 0 and (i or not pre):
                        req.update(dial_start_ns=t+1, dial_end_ns=t+8)
                    if j == length - 1:
                        req.update(close_start_ns=t+101, close_end_ns=t+102)
                    w["requests"].append(req)
            raw["workers"].append(w)
    return raw


class TestObservations(unittest.TestCase):
    def test_shift(self):
        boundaries = Counter()
        for worker in range(1024):
            row = obs.phases(True)[worker*64:worker*64+64]
            boundaries.update(i for i, phase in enumerate(row) if phase == "reconnect")
        self.assertEqual(boundaries, {i: 32 if i in (8, 56) else 64 for i in range(8, 57)})
        self.assertEqual(sum(obs.lengths(i, True) == [16] * 4 for i in range(1024)), 64)
        for shifted in (True, False):
            self.assertEqual(Counter(obs.phases(shifted)), obs.DENOMINATORS)

    def test_raw_p99_and_strict_counts(self):
        raw = sample(MODES[0])
        raw["latency_ns"] = list(range(1, 65537))
        raw["elapsed_ns"] = 65536 * 64
        data, groups = obs.analyze(raw, MODES[0], False)
        self.assertEqual(data["p99_ns"], 64881)
        self.assertEqual(sum(v["tail_count"] for v in data["phases"].values()), 656)
        counts = obs.above(groups, 64881)
        self.assertEqual(sum(c["above"] for c in counts.values()), 655)
        self.assertEqual(sum(c["equal"] for c in counts.values()), 1)
        raw = {k: raw[k] for k in ("connections", "latency_ns", "elapsed_ns", "errors")}
        self.assertEqual(obs.analyze(raw, None, False)[0], data)

    def test_impossible_sequential_timings(self):
        raw = sample(MODES[0])
        raw["elapsed_ns"] = 6400
        obs.analyze(raw, MODES[0], False)
        raw["latency_ns"][-1] += 1
        with self.assertRaisesRegex(ValueError, "worker"):
            obs.analyze(raw, MODES[0], False)

    def test_fail_closed(self):
        mode = MODES[-1]
        raw = sample(mode)
        for updates in (dict(dial_attempts=4097), dict(preopen_errors=1), dict(setup_ns=0),
                        dict(errors=["late"]), dict(late_ns=[]), dict(open="inline"),
                        dict(close_errors=1), dict(workers=[]), dict(connections=4095),
                        dict(latency_ns=raw["latency_ns"][:-1])):
            with self.assertRaises(ValueError):
                obs.analyze(dict(raw, **updates), mode, False)
        raw["segments"][0] = [16] * 4
        with self.assertRaisesRegex(ValueError, "socket lengths"):
            obs.analyze(raw, mode, False)

    def test_trace(self):
        for mode in MODES:
            pre = mode["open"] == "preopen"
            raw = sample(mode, True)
            data, groups = obs.analyze(raw, mode, True)
            self.assertEqual(data["dials_before_release"], 1024 if pre else 0)
            self.assertEqual(data["elapsed_with_setup_ns"], 8040 if pre else 8000)
            stages = data["trace"]["requests"]
            self.assertEqual(stages["last"]["close"]["count"], 4096)
            self.assertEqual("dial" in stages["initial"], not pre)
            self.assertEqual(stages["reconnect"]["dial"]["count"], 3072)
            self.assertEqual(data["phases"]["initial"]["tail_count"], 11)
            self.assertEqual(obs.above(groups, 100)["interior"]["equal"], 57344)
            w = raw["workers"][0]
            if pre:
                with patch.dict(w, preopen_end_ns=1), self.assertRaisesRegex(ValueError, "preopen"):
                    obs.analyze(raw, mode, True)
            first = w["requests"][0]
            for change in (dict(validated_ns=111), dict(first_response_byte_ns=8),
                           dict(close_start_ns=110), dict(dial_start_ns=9, dial_end_ns=12)):
                with patch.dict(first, change), self.assertRaises(ValueError):
                    obs.analyze(raw, mode, True)


class TestHarness(unittest.TestCase):
    """Use the real sample and request paths, with subprocess and Linux counters replaced."""

    def exercise(self, mode, measured, exit_code=0, malformed=None, shutdown_timeout=False):
        run = compare.run
        seen = []
        cpus = {"server": [0, 1], "client": [2, 3]}
        options = next(opts for _, opts, _ in compare.schedule({"split": cpus})
                       if opts.get("open_phase") == mode and not opts["trace"])

        def execute(command, stdout, stderr, env, timeout):
            self.assertEqual(command[:3], ["taskset", "-c", "2,3"])
            self.assertEqual(env["GOMAXPROCS"], "2")
            seen.append(command[3:])
            phase = Path(stdout.name).stem
            if phase == malformed:
                json.dump(dict(latency_ns=[1, None], connections=1, elapsed_ns=100, errors=[]), stdout)
                return Mock(returncode=0)
            if phase == "measurement":
                json.dump(measured, stdout)
                return Mock(returncode=exit_code)
            workers, requests = (1, 1) if phase == "readiness" else (1024, 4)
            json.dump(dict(latency_ns=[1] * workers * requests, connections=workers,
                           elapsed_ns=5000, errors=[]), stdout)
            return Mock(returncode=0)

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            binaries = {name: Path(tmp) / name for name in ("base", "client", "phase_client")}
            binaries["base"].touch()
            server = Mock(pid=7)
            if shutdown_timeout:
                server.wait.side_effect = [run.subprocess.TimeoutExpired("server", run.SERVER_TIMEOUT), 0]
            else:
                server.wait.return_value = 0
            popen = stack.enter_context(patch.object(run.subprocess, "Popen", return_value=server))
            stack.enter_context(patch.object(run.subprocess, "run", side_effect=execute))
            stack.enter_context(patch.object(run.resource, "getrlimit", return_value=(8192, 8192)))
            limits = stack.enter_context(patch.object(run.resource, "prlimit", create=True, return_value=(8192, 8192)))
            listener = dict(identity=run.observed(dict(send_q=4096)),
                            sysctls={"net/core/somaxconn": run.observed(4096)})
            for name, value in dict(await_port=4321, listener_context=listener, tcp_snapshot={},
                                    context_switches=run.observed(12), peak_rss=run.observed(2048),
                                    process_memory={}, children_cpu_seconds=1).items():
                stack.enter_context(patch.object(run, name, return_value=value))
            stack.enter_context(patch.object(run, "cpu_snapshot", side_effect=[(10, 1), (12, 2)]))
            row = run.sample("base", "json", 1024, "keep-alive", 1, binaries, Path(tmp), {}, options, {})
            limits.assert_called_once_with(server.pid, run.resource.RLIMIT_NOFILE)
            self.assertEqual(row["descriptor_budget"]["server_soft"], 8192)
            self.assertEqual(popen.call_args.args[0], ["taskset", "-c", "0,1", binaries["base"]])
            server.stdin.close.assert_called_once()
            if shutdown_timeout:
                server.kill.assert_called_once()
                self.assertEqual(row["shutdown"], "harness-timeout/forced-kill")
                self.assertEqual(row["server_exit_code"], 0)
            else:
                self.assertEqual(row["shutdown"], "clean")
            if malformed:
                self.assertEqual(len(seen), 1 if malformed == "readiness" else 2)
                self.assertTrue((Path(tmp) / row["logs"] / f"{malformed}.json").is_file())
                self.assertTrue(all(cmd[0] == binaries["client"] and "-open" not in cmd for cmd in seen))
                return row
            self.assertEqual((Path(tmp) / row["logs"] / "measurement.json").read_text(), json.dumps(measured))
            self.assertEqual(len(seen), 3)
            for cmd in seen[:2]:
                self.assertEqual(cmd[0], binaries["client"])
                self.assertNotIn("-open", cmd)
                self.assertNotIn("-reconnect", cmd)
            client = binaries["phase_client" if mode else "client"]
            command = [client, "-port", "4321", "-workload", "json", "-clients", "1024",
                       "-requests", "64", "-batch", "16", "-stagger", "0ms"]
            if mode:
                command.extend(["-open", mode["open"], "-reconnect", mode["reconnect"]])
            self.assertEqual(seen[2], command)
            return row

    def test_measurement_only(self):
        for mode in [None, *MODES]:
            raw = sample(mode or MODES[0])
            if mode is None:
                raw = {k: raw[k] for k in ("connections", "latency_ns", "elapsed_ns", "errors")}
            row = self.exercise(mode, raw)
            self.assertEqual(row["status"], "passed")
            shifted = mode and mode["reconnect"] == "shifted"
            self.assertEqual(row["max_requests_per_connection"], 24 if shifted else 16)
            self.assertEqual(row["measurement"]["unattempted"], 0)
            compare.inspect(row, raw)
            self.assertEqual(row["metrics"]["p99_ms"], 0.0001)
            self.assertEqual(row["metrics"]["including_setup_rps"], 65536e9 / (8000 + raw.get("setup_ns", 0)))

    def test_failed_preopen_and_close_are_not_requests(self):
        raw = dict(latency_ns=[1], connections=1, elapsed_ns=2, dial_attempts=1024,
                   preopen_errors=1023, close_errors=1, errors=["preopen"] * 1023 + ["request", "close"])
        row = self.exercise(MODES[2], raw, 1)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["measurement"]["unattempted"], 65534)
        self.assertEqual(row["measurement"]["dial_attempts"], 1024)
        self.assertEqual(row["measurement"]["client_exit_code"], 1)
        self.assertIsNone(row["measurement"]["latency_ms"])

    def test_wrong_client_keeps_logs_and_shutdown(self):
        raw = dict(latency_ns=[1] * 65536, connections=4096, elapsed_ns=2, errors=[])
        row = self.exercise(MODES[0], raw)
        self.assertEqual(row["status"], "failed")
        self.assertIn("preopen_errors", row["reason"])
        for change in (dict(preopen_errors=1, dial_attempts=4096), dict(preopen_errors=0),
                       dict(preopen_errors=0, dial_attempts=4096, close_errors=-1)):
            self.assertEqual(self.exercise(MODES[0], dict(raw, **change))["status"], "failed")

    def test_malformed_latency_keeps_logs_and_shutdown(self):
        for mode in (MODES[0], None):
            raw = sample(MODES[0])
            if mode is None:
                raw = {k: raw[k] for k in ("connections", "latency_ns", "elapsed_ns", "errors")}
            raw["latency_ns"][-1] = None
            row = self.exercise(mode, raw)
            self.assertEqual(row["status"], "failed")
            self.assertIn("latency", row["reason"])

    def test_malformed_preparation_never_starts_measurement(self):
        for mode in (MODES[1], None):
            for phase in ("readiness", "warmup"):
                with self.subTest(mode=mode, phase=phase):
                    row = self.exercise(mode, None, malformed=phase)
                    self.assertEqual(row["status"], "failed")
                    self.assertIsNone(row["measurement"])
                    self.assertIn("latency", row["reason"])

    def test_timeout_followed_by_zero_exit_invalidates_the_pair(self):
        raw = sample(MODES[0])
        timeout = self.exercise(MODES[0], raw, shutdown_timeout=True)
        clean = self.exercise(MODES[0], raw)
        visit = (1, clean["diagnostic"], ("base", "candidate"))
        report = dict(send_q_calibration={}, status="incomplete", samples=[], pairs=[])
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            output = Path(tmp)
            for arm, row in (("base", clean), ("candidate", timeout)):
                row.update(framework=arm, logs=arm)
                (output / arm).mkdir()
                (output / arm / "measurement.json").write_text(json.dumps(raw))
            with patch.object(compare, "schedule", return_value=[visit]):
                result = compare.measure(report, {}, {}, output, Mock(side_effect=[clean, timeout]))
            saved = json.loads((output / "pairs.json").read_text())
            self.assertEqual(result, 1)
            self.assertEqual(saved["status"], "failed")
            self.assertEqual(saved["samples"][0]["status"], "passed")
            self.assertEqual(saved["samples"][1]["status"], "failed")
            self.assertEqual(saved["samples"][1]["logs"], "candidate")
            self.assertIn("shutdown", saved["samples"][1]["reason"])
            self.assertIsNone(saved["pairs"][0]["change_percent"])
            self.assertIsNone(saved["pairs"][0]["common_threshold"])

    def test_summary_keeps_both_clocks(self):
        rows = {}
        groups = {}
        for arm, setup, duration in (("base", 100, 9000), ("candidate", 2000, 8000)):
            raw = dict(sample(MODES[2]), setup_ns=setup, elapsed_ns=duration)
            row = self.exercise(MODES[2], raw)
            row["framework"] = arm
            rows[arm] = row
            groups[arm] = compare.inspect(row, raw)
        pair = compare.pair(rows, groups, ("base", "candidate"))
        text = compare.summary(dict(samples=[], status="passed", pairs=[pair] * 6))
        self.assertIn("| Req/s from release | Req/s including setup |", text)
        self.assertIn("| +12.50 [+12.50, +12.50] | -9.00 [-9.00, -9.00] |", text)


class TestControls(unittest.TestCase):
    def test_only_the_designed_placements(self):
        offered = dict(single=1, shared=2, split=3)
        with patch.object(compare.run, "placements", return_value=offered) as ask:
            self.assertEqual(compare.placements([0, 1, 2, 3]), dict(shared=2, split=3))
        ask.assert_called_once_with([0, 1, 2, 3])
        self.assertEqual(sum(2 for _ in compare.schedule(dict(shared={}, split={}))), 336)

    def test_the_long_run_is_opt_in(self):
        text = (Path(__file__).resolve().parents[2] / ".github/workflows/json-open-phase.yml").read_text()
        self.assertIn("contains(github.event.pull_request.labels.*.name, 'benchmark-json-phase')", text)
        self.assertNotIn("paths:", text)

    def test_schedule(self):
        visits = defaultdict(list)
        for rep, options, order in compare.schedule(dict(shared={}, split={})):
            visits[options["variant"]].append((rep, order))
            self.assertNotIn("rate", options)
            self.assertEqual(options["stagger_ms"], 0)
        self.assertEqual(len(visits), 28)
        for name, rows in visits.items():
            arms = ("base", "control" if name.endswith("-aa") else "candidate")
            self.assertEqual(rows, [(i, arms if i % 2 else arms[::-1]) for i in range(1, 7)])

    def test_balance_settings_across_passes(self):
        positions = defaultdict(dict)
        for rep, options, _ in compare.schedule(dict(shared={}, split={})):
            cells = positions[rep]
            cells[options["variant"]] = len(cells)
        self.assertEqual(len(positions), 6)
        for a in positions[1]:
            for b in positions[1]:
                if a == b:
                    continue
                first = [rep for rep, cells in positions.items() if cells[a] < cells[b]]
                self.assertEqual(len(first), 3, (a, b, first))
                # Both arm orders must occur when a precedes b.
                self.assertEqual({rep % 2 for rep in first}, {0, 1}, (a, b, first))

    def test_identity(self):
        images = {k: dict(sha256=v) for k, v in compare.IMAGES.items()}
        images.update(control=images["base"], phase_client=dict(sha256="x"))
        compare.verify(images)
        for name in images:
            bad = dict(images, **{name: images["client"] if name == "phase_client" else dict(sha256="bad")})
            with self.assertRaises(ValueError):
                compare.verify(bad)

    def test_reverse_pair_uses_the_base_cut(self):
        order = ("candidate", "base")
        rows = {arm: dict(status="passed", framework=arm, logs=arm, repetition=2, diagnostic=dict(variant="x"),
                          observations=dict(p99_ns=cut), metrics=dict(p99_ms=cut/1e6))
                for arm, cut in zip(order, (200, 100))}
        groups = dict(candidate=dict(initial=[99, 100, 101, 200]), base=dict(initial=[100, 100, 100, 110]))
        result = compare.pair(rows, groups, order)
        self.assertEqual(result["common_threshold"]["base_p99_ms"], 0.0001)
        self.assertEqual(result["common_threshold"]["other"]["initial"], dict(above=2, equal=1, count=4))
        self.assertEqual(result["change_percent"]["p99_ms"], 100)
        with self.assertRaises(ValueError):
            compare.pair(rows, groups, order[::-1])
        with patch.dict(rows["base"], framework="control"), self.assertRaises(ValueError):
            compare.pair(rows, groups, order)
        rows["base"]["repetition"] = 1
        with self.assertRaises(ValueError):
            compare.pair(rows, groups, order)

    def test_missing_measurements_are_never_replaced(self):
        def fail(arm, *args):
            raise ValueError(f"missing data in {arm}")

        visit = next(compare.schedule({"shared": {}}))
        report = dict(send_q_calibration={}, status="incomplete", samples=[], pairs=[])
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            with patch.object(compare, "schedule", return_value=[visit]):
                self.assertEqual(compare.measure(report, {}, {}, Path(tmp), fail), 1)
            saved = json.loads((Path(tmp) / "pairs.json").read_text())
            self.assertEqual(saved["status"], "failed")
            self.assertEqual(len(saved["samples"]), 2)
            self.assertIn("missing data", saved["samples"][1]["reason"])
            self.assertIsNone(saved["pairs"][0]["change_percent"])
            summary = (Path(tmp) / "summary.md").read_text()
            self.assertIn("2 sample records", summary)
            self.assertNotIn("fresh processes", summary)
            self.assertIn("0/6", summary)
            with patch.object(compare, "schedule", return_value=[visit, visit]), self.assertRaises(ValueError):
                compare.measure(report, {}, {}, Path(tmp), fail)


if __name__ == "__main__":
    unittest.main()
