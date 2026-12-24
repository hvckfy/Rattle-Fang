#!/usr/bin/env python3
"""Independent fixtures for the opt-in controlled new-TCP profile."""

import contextlib
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import controlled
import controlled_tcp as tcp
import run


def calibration():
    return dict(status="passed", netns="net:[17]", somaxconn=4096,
                probes=[dict(requested=value, expected=value, send_q=value, recv_q=0, inode=value,
                             endpoint=f"127.0.0.1:{10000 + value}", fd=3) for value in (64, 256)])


def policy():
    return {name: run.observed(value) for name, value in (
        ("net/core/somaxconn", 4096), ("net/ipv4/tcp_max_syn_backlog", 1024),
        ("net/ipv4/tcp_syncookies", 1), ("net/ipv4/tcp_abort_on_overflow", 0))}


def listener():
    before = {name: run.observed(17) for name in tcp.TCP_COUNTERS}
    after = {name: run.observed(20) for name in tcp.TCP_COUNTERS}
    return dict(pid=42, endpoint="127.0.0.1:12345", observer_netns=run.observed("net:[17]"),
                server_netns=run.observed("net:[17]"), sysctls=policy(),
                identity=run.observed(dict(inode=52, fd="3", recv_q=0, send_q=4096)),
                sampling=dict(samples=[], truncated=False, stop_reason="sampling disabled by condition"),
                tcp_before=before, tcp_after=after)


def metadata():
    images = {arm: dict(bytes=8, sha256=("a" if arm.startswith("base") else "b") * 64) for arm in controlled.ARMS}
    images["client"] = dict(bytes=9, sha256="c" * 64)
    return dict(revisions=dict(base="a" * 40, head="b" * 40), pair_source="direct", pair_manifest_sha256=None, harness_commit="c" * 40, rattle_commit="d" * 40,
                fang_optimization="rattle_binary o3 = True", fang_workers=64, fang_queue_capacity=1024,
                fang_server_connection_request_cap=100, go_max_procs=4, open_file_limit=10240,
                cpu_model="Processor A", cpu_affinity=[0, 1, 2, 3], root_cgroup_cpu_max="max 100000",
                topology={str(cpu): dict(physical_package_id="0", core_id=str(cpu), thread_siblings_list=str(cpu))
                          for cpu in range(4)}, send_q_calibration=calibration(), run_id="17", run_attempt="1",
                runner_image="image", uname=dict(release="kernel"), go_version="go", bazel_version="bazel",
                python_version="python", identical_builds=False, binaries=images,
                harness=dict.fromkeys(tcp.HARNESS, "e" * 64))


def raw_fixture(path, phase, count):
    # A known distribution. The maximum, >=100 ms and >=1 s are independent exact witnesses.
    # The measured fixture puts the 99.9th percentile above P99, not at either of the two tail witnesses.
    times = [1_000_000] * count
    if phase == "measurement":
        for i in range(count // 40):
            times[i] = 2_000_000
        # About 0.2% exceed P99; exactly two requests reach the 100 ms threshold.
        for i in range(count // 500):
            times[i] = 10_000_000
        times[0], times[1] = 100_000_000, 1_000_000_000
    raw = dict(elapsed_ns=2_000_000_000, latency_ns=times, connections=count, errors=[])
    path.write_text(json.dumps(raw))
    result = dict(status="passed", client_exit_code=0, expected_requests=count, successes=count,
                  errors=0, unattempted=0, connections=count, expected_connections=count,
                  elapsed_seconds=2.0, requests_per_second=count / 2)
    if phase == "measurement":
        average = (count + count // 40 + 8 * (count // 500) + 1080) / count
        result.update(latency_ms={"average": average, "p50": 1.0, "p95": 1.0, "p99": 2.0, "p99.9": 10.0},
                      max_latency_ms=1000.0, requests_ge_100ms=2, requests_ge_1s=1)
    else:
        result["latency_ms"] = dict(average=1.0, p50=1.0, p95=1.0, p99=1.0)
    return raw, result


def sample_fixture(root):
    row = dict(framework="base-1", workload="json", mode="new-tcp", clients=16, repetition=1, lead_in=False,
               status="passed", reason=None, shutdown="clean", server_exit_code=0, executable_bytes=8,
               max_requests_per_connection=1, diagnostic=tcp.options_of(False), started_seconds=0.0,
               finished_seconds=8.0, logs="controlled-new-tcp-json-new-tcp-16-1-base-1",
               listener=listener(), server_cpu_percent=run.observed(50.0),
               server_peak_rss_bytes=run.observed(4 * 2**20))
    logs = root / row["logs"]
    logs.mkdir()
    for phase, count in (("readiness", 1), ("warmup", 1024), ("measurement", 65536)):
        _, row[phase] = raw_fixture(logs / f"{phase}.json", phase, count)
    row["measurement"].update(server_cpu_window=dict(seconds=2.0, delta_ticks=100, ticks_per_second=100),
                              server_context_switches=dict(before=run.observed(1), after=run.observed(17)),
                              client_cpu=dict(seconds=1.0),
                              tcp=dict(before=row["listener"]["tcp_before"], after=row["listener"]["tcp_after"]))
    return row


class ProfileTests(unittest.TestCase):
    def test_fixed_research_pair_only_accepts_the_reviewed_exact_historical_commits(self):
        pair = dict(base="e0b6516add9370b86b97f6d9119b1e9b65da0b25", head="7228cd9663c45c91b331385d0a020e9fa07fdcc2")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "research-pair.json"
            content = (json.dumps(pair, indent=2) + "\n").encode()
            path.write_bytes(content)
            digest = hashlib.sha256(content).hexdigest()
            self.assertEqual(tcp.read_research_pair(path), (pair, digest))
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(tcp.main(["fixed-pair", "--manifest", str(path)]), 0)
            self.assertEqual(stdout.getvalue().splitlines(),
                             [f"BASE={pair['base']}", f"CANDIDATE={pair['head']}",
                              "CONTROLLED_PAIR_SOURCE=fixed-research", f"CONTROLLED_PAIR_MANIFEST_SHA256={digest}"])
            for name, value in (
                    ("other full SHA", dict(pair, head="a" * 40)),
                    ("reversed", dict(base=pair["head"], head=pair["base"])),
                    ("same", dict(pair, head=pair["base"])),
                    ("short", dict(pair, head=pair["head"][:8])),
                    ("uppercase", dict(pair, head=pair["head"].upper())),
                    ("nonstring", dict(pair, head=True)),
                    ("inject", dict(pair, head=pair["head"] + "\nINJECTED=value")),
                    ("extra key", dict(pair, profile="keep-alive")),
                    ("missing key", dict(base=pair["base"])),
                    ("wrong shape", [pair])):
                path.write_text(json.dumps(value))
                with self.subTest(name=name), self.assertRaises(ValueError):
                    tcp.read_research_pair(path)
            for raw in (b"{", b'{"base":"foo","base":"bar","head":"baz"}', content + b" " * 4097):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    tcp.read_research_pair(path)
            path.write_bytes(content)
            alias = root / "alias"
            alias.symlink_to(path)
            with self.assertRaises(ValueError):
                tcp.read_research_pair(alias)
            path.unlink()
            with self.assertRaises(ValueError):
                tcp.read_research_pair(path)

    def test_fixed_research_pair_identity_is_replayed_with_the_artifact(self):
        pair = dict(base="e0b6516add9370b86b97f6d9119b1e9b65da0b25", head="7228cd9663c45c91b331385d0a020e9fa07fdcc2")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            content = (json.dumps(pair) + "\n").encode()
            digest = hashlib.sha256(content).hexdigest()
            meta = dict(metadata(), revisions=pair, pair_source="fixed-research", pair_manifest_sha256=digest)
            tcp.check_metadata(meta)
            with self.assertRaises(ValueError):
                tcp.check_pair_evidence(meta, root)
            path = root / "research-pair.json"
            path.write_bytes(content)
            tcp.check_pair_evidence(meta, root)
            path.write_bytes(content + b" ")
            with self.assertRaisesRegex(ValueError, "retained manifest"):
                tcp.check_pair_evidence(meta, root)
            for bad in (dict(meta, revisions=dict(pair, head="a" * 40)),
                        dict(meta, pair_manifest_sha256=None),
                        dict(meta, pair_source="pull-request")):
                with self.assertRaises(ValueError):
                    tcp.check_metadata(bad)
            with self.assertRaisesRegex(ValueError, "unexpected retained research manifest"):
                tcp.check_pair_evidence(metadata(), root)
            path.unlink()
            tcp.check_pair_evidence(metadata(), root)

    def test_existing_default_remains_keep_alive(self):
        self.assertEqual((controlled.settings()["mode"], controlled.settings()["requests_per_connection"]),
                         ("keep-alive", 16))
        self.assertEqual((tcp.settings()["mode"], tcp.settings()["requests_per_connection"]), ("new-tcp", 1))
        self.assertEqual(tcp.settings()["cells"], controlled.settings()["cells"])
        self.assertEqual(tcp.settings()["repetitions"], 16)

    def test_real_sampler_uses_one_connection_per_request_in_every_phase(self):
        for clients, warmup in ((16, 64), (256, 4), (1024, 4)):
            with self.subTest(clients=clients), tempfile.TemporaryDirectory() as directory:
                seen = []

                def request(client, port, workload, count, per_client, batch, logs, phase, env, *args, **kwargs):
                    seen.append((phase, count, per_client, batch, args))
                    return dict(status="passed"), run.observed(1)

                root = Path(directory)
                binary = root / "binary"
                binary.touch()
                cal = calibration()
                observed = listener()
                with patch.object(run, "request_phase", request), patch.object(run, "await_port", return_value=12345), \
                        patch.object(run, "peak_rss", return_value=run.observed(8)), \
                        patch.object(run, "listener_context", return_value=observed) as identity, \
                        patch.object(run.subprocess, "Popen") as process:
                    process.return_value.pid = 42
                    process.return_value.wait.return_value = 0
                    row = run.sample("base-1", "json", clients, "new-tcp", 1, {"base-1": binary, "client": binary},
                                     root, {}, tcp.options_of(False), cal)
                self.assertEqual((row["status"], row["shutdown"]), ("passed", "clean"))
                self.assertEqual([phase[:4] for phase in seen],
                                 [("readiness", 1, 1, 1), ("warmup", clients, warmup, 1),
                                  ("measurement", clients, 65536 // clients, 1)])
                self.assertEqual(seen[-1][4][1]["sampling"], False)
                self.assertEqual(seen[-1][4][1]["requested_backlog"], 4096)
                self.assertTrue(seen[-1][4][1]["extended_tail"])
                self.assertIs(seen[-1][4][2], observed)
                identity.assert_called_once_with(42, 12345, cal)

    def test_actual_listener_identity_is_required(self):
        row = dict(listener=listener())
        row["measurement"] = dict(tcp=dict(before=row["listener"]["tcp_before"], after=row["listener"]["tcp_after"]))
        self.assertEqual(tcp.check_listener(row, calibration()), dict.fromkeys(tcp.TCP_COUNTERS, 3))
        for name, corrupt in (
                ("backlog", lambda r: r["listener"]["identity"]["value"].update(send_q=128)),
                ("inode", lambda r: r["listener"]["identity"]["value"].update(inode=0)),
                ("namespace", lambda r: r["listener"].update(server_netns=run.observed("net:[18]"))),
                ("polls", lambda r: r["listener"]["sampling"]["samples"].append(1)),
                ("cap", lambda r: r["listener"]["sysctls"].update({"net/core/somaxconn": run.observed(128)})),
                ("counter", lambda r: r["listener"]["tcp_after"].update(ListenDrops=run.observed(9)))):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bad = copy.deepcopy(row)
                corrupt(bad)
                tcp.check_listener(bad, calibration())
        for bad in (dict(calibration(), status="unavailable"), dict(calibration(), somaxconn=1024)):
            with self.assertRaises(ValueError):
                tcp.check_calibration(bad)
        bad = calibration()
        bad["probes"][1]["send_q"] = 64
        with self.assertRaises(ValueError):
            tcp.check_calibration(bad)

    def test_recorded_cpu_rss_and_time_ranges_are_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            row = sample_fixture(root)
            images = metadata()["binaries"]
            tcp.validate_resources(row, 4)

            def window(sample, **changes):
                sample["measurement"]["server_cpu_window"].update(changes)

            def client(sample, seconds):
                sample["measurement"]["client_cpu"]["seconds"] = seconds

            # This pair used to yield a positive ratio and reproduce the saved CPU % exactly.
            impossible = copy.deepcopy(row)
            window(impossible, delta_ticks=-100, ticks_per_second=-100)
            with self.assertRaisesRegex(ValueError, "CPU ticks or frequency"):
                tcp.validate_sample(impossible, root, calibration(), 4, images)

            for field in ("delta_ticks", "ticks_per_second"):
                for value in (0, -1, True, 100.0, math.nan, math.inf):
                    bad = copy.deepcopy(row)
                    window(bad, **{field: value})
                    with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                        tcp.validate_resources(bad, 4)

            for name, changes in (
                    ("duration", [dict(seconds=value) for value in
                                  (0, -1, True, math.nan, math.inf, 1.99, 8.01)]),
                    ("server usage", [dict(delta_ticks=10000), dict(delta_ticks=750)])):
                for change in changes:
                    bad = copy.deepcopy(row)
                    window(bad, **change)
                    with self.subTest(name=name, change=change), self.assertRaises(ValueError):
                        tcp.validate_resources(bad, 4)
            for value in (0, -1, True, math.nan, math.inf, 8.01 + 1):
                bad = copy.deepcopy(row)
                client(bad, value)
                with self.subTest(client_seconds=value), self.assertRaises(ValueError):
                    tcp.validate_resources(bad, 4)

            for field, value in (("started_seconds", -1), ("started_seconds", False), ("finished_seconds", math.inf),
                                 ("finished_seconds", math.nan), ("finished_seconds", 1.99)):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    tcp.validate_resources(dict(row, **{field: value}), 4)

            for value in (0, -4096, True, 0.5, 1025, math.nan, math.inf, 2**64):
                with self.subTest(rss=value), self.assertRaises(ValueError):
                    tcp.validate_resources(dict(row, server_peak_rss_bytes=run.observed(value)), 4)
            with self.assertRaises(ValueError):
                tcp.validate_resources(dict(row, server_peak_rss_bytes=run.unavailable("missing VmHWM")), 4)
            for cpus in (0, -1, True, 4.0):
                with self.subTest(cpus=cpus), self.assertRaises(ValueError):
                    tcp.validate_resources(row, cpus)

            with self.assertRaisesRegex(ValueError, "saved server CPU percentage"):
                tcp.validate_resources(dict(row, server_cpu_percent=run.observed(49.0)), 4)
            # The CPU window includes the entire client subprocess, while Go times only the workload.
            valid = copy.deepcopy(row)
            window(valid, seconds=2.1, delta_ticks=740)
            client(valid, 1.0)
            valid["server_cpu_percent"] = run.observed(100 * 7.4 / 2.1)
            tcp.validate_resources(valid, 4)

    def test_raw_validation_recomputes_phase_counts_and_tail_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            row = sample_fixture(root)
            images = metadata()["binaries"]
            tcp.validate_sample(row, root, calibration(), 4, images)
            self.assertEqual(row["metrics"]["p99.9_ms"], 10.0)
            self.assertEqual(row["metrics"]["server_peak_rss_mib"], 4.0)
            self.assertAlmostEqual(row["metrics"]["server_cpu_us_per_request"], 1e6 / 65536)
            self.assertEqual(row["tcp_delta"], dict.fromkeys(tcp.TCP_COUNTERS, 3))
            self.assertEqual(row["measurement"]["requests_ge_100ms"], 2)
            self.assertEqual(row["measurement"]["requests_ge_1s"], 1)
            path = root / row["logs"] / "measurement.json"
            original = json.loads(path.read_text())
            self.assertEqual(row["raw_evidence"]["measurement"]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            for key, value in (("connections", 65535), ("elapsed_ns", 0), ("errors", ["response body"]),
                               ("latency_ns", [1]), ("latency_ns", [True] * 65536)):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    path.write_text(json.dumps(dict(original, **{key: value})))
                    tcp.validate_sample(copy.deepcopy(row), root, calibration(), 4, images)
            path.write_text(json.dumps(original))
            for key, value in (("connections", 65535), ("requests_ge_100ms", 0), ("requests_ge_1s", 0),
                               ("successes", 65535), ("latency_ms", dict(row["measurement"]["latency_ms"], **{"p99.9": 1.0}))):
                bad = copy.deepcopy(row)
                bad["measurement"][key] = value
                with self.subTest(key=key), self.assertRaises(ValueError):
                    tcp.validate_sample(bad, root, calibration(), 4, images)
            bad = copy.deepcopy(row)
            bad["warmup"]["connections"] = 64
            with self.assertRaises(ValueError):
                tcp.validate_sample(bad, root, calibration(), 4, images)
            bad = dict(row, executable_bytes=9)
            with self.assertRaises(ValueError):
                tcp.validate_sample(bad, root, calibration(), 4, images)
            # Old summary artifacts and an omitted raw file cannot be accepted by replay.
            old = dict(matrix="controlled", schema_version=1, settings=controlled.settings())
            with self.assertRaisesRegex(ValueError, "not a controlled new-TCP report"):
                tcp.recompute(old, root)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                tcp.validate_sample(row, root, calibration(), 4, images)


def scheduled_rows():
    rows = []
    for index, (arm, workload, clients, repetition, lead) in enumerate(controlled.schedule()):
        ratio = 1.2 if arm.startswith("head") else 1.0
        # Excluded lead-ins deliberately contain extreme values.
        if lead:
            ratio = 100.0
        metrics = dict.fromkeys(tcp.METRICS, ratio)
        metrics.update(server_cpu_share=0.4, client_cpu_share=0.5)
        rows.append(dict(framework=arm, workload=workload, clients=clients, repetition=repetition, lead_in=lead,
                         logs=f"sample-{index}", started_seconds=index * 2, finished_seconds=index * 2 + 1,
                         listener=dict(sysctls=policy()), metrics=metrics,
                         measurement=dict(requests_ge_100ms=3 if not lead else 999, requests_ge_1s=1 if not lead else 999),
                         raw_evidence=dict(measurement=dict(latency_sha256=f"{index:064x}")),
                         tcp_delta=dict.fromkeys(tcp.TCP_COUNTERS, 2)))
    return rows


class ReplayTests(unittest.TestCase):
    def test_canonical_schedule_tail_counts_and_contrasts(self):
        rows = scheduled_rows()
        coverage, result = tcp.complete(rows)
        self.assertEqual(len(rows), 400)
        self.assertEqual(sum(row["lead_in"] for row in rows), 16)
        self.assertEqual(len(result["repetitions"]), 96)
        self.assertEqual(coverage, controlled.check_order(rows))
        for cell in result["cells"]:
            self.assertEqual(cell["requests_ge_100ms"], dict(base=96, head=96))
            self.assertEqual(cell["requests_ge_1s"], dict(base=32, head=32))
            self.assertEqual(cell["tcp_delta"]["head"], dict.fromkeys(tcp.TCP_COUNTERS, 64))
        for metric in tcp.METRICS:
            for name in ("base_copies", "head_copies"):
                self.assertAlmostEqual(result["overall"][metric][name]["percent"], 0)
            self.assertAlmostEqual(result["overall"][metric]["head_base"]["percent"], 20.0)
        identical = scheduled_rows()
        for row in identical:
            row["metrics"].update(dict.fromkeys(tcp.METRICS, 1.0))
        _, control = tcp.complete(identical)
        for metric in tcp.METRICS:
            for name in controlled.CONTRASTS:
                self.assertAlmostEqual(control["overall"][metric][name]["percent"], 0)
        meta = metadata()
        meta["identical_builds"] = True
        self.assertIn("Every comparison below is an A/A control", tcp.summary(
            dict(status="passed", metadata=meta, comparison=control)))

    def test_incomplete_copied_reordered_or_overlapping_runs_fail(self):
        for name, corrupt in (
                ("omit", lambda rows: rows.pop()),
                ("overlap", lambda rows: rows[1].update(started_seconds=0.5)),
                ("order", lambda rows: rows.reverse()),
                ("wrong arm", lambda rows: rows[1].update(framework="head-2")),
                ("copied", lambda rows: rows[30].update(raw_evidence=rows[3]["raw_evidence"])),
                ("changed sysctl", lambda rows: rows[100]["listener"]["sysctls"].update(
                    {"net/ipv4/tcp_syncookies": run.observed(0)}))):
            rows = scheduled_rows()
            corrupt(rows)
            with self.subTest(name=name), self.assertRaises(ValueError):
                tcp.complete(rows)

    def test_metadata_and_host_configuration_do_not_mix(self):
        meta = metadata()
        tcp.check_metadata(meta)
        for name, corrupt in (
                ("copy", lambda m: m["binaries"]["base-2"].update(sha256="f" * 64)),
                ("identity", lambda m: m.update(identical_builds=True)),
                ("optimizer", lambda m: m.update(fang_optimization="O0")),
                ("topology", lambda m: m["topology"].pop("1")),
                ("attempt", lambda m: m.update(run_attempt=None))):
            invalid = copy.deepcopy(meta)
            corrupt(invalid)
            with self.subTest(name=name), self.assertRaises(ValueError):
                tcp.check_metadata(invalid)
        same = copy.deepcopy(meta)
        same["binaries"].update({arm: dict(meta["binaries"]["base-1"]) for arm in ("head-1", "head-2")})
        same["identical_builds"] = True
        tcp.check_metadata(same)

        key = tcp.host_key(meta, "17 attempt 1", policy())
        self.assertEqual(key, tcp.host_key(meta, "18 attempt 1", policy()))
        for name, value in (("runner_image", "different"), ("uname", dict(release="different")),
                            ("root_cgroup_cpu_max", "200000 100000"), ("cpu_model", "other"),
                            ("run_id", None), ("open_file_limit", 2048),
                            ("harness", dict.fromkeys(tcp.HARNESS, "f" * 64))):
            self.assertNotEqual(key, tcp.host_key(dict(meta, **{name: value}), "18 attempt 1", policy()))
        self.assertNotEqual(tcp.host_key(meta, "1", dict(policy(), **{"net/ipv4/tcp_syncookies": run.observed(0)})), key)
        local = dict(meta, run_id=None, run_attempt=None)
        self.assertNotEqual(tcp.host_key(local, "local-a", policy()), tcp.host_key(local, "local-b", policy()))

    def test_saved_derived_values_and_cross_run_duplicate_copies_fail(self):
        rows = scheduled_rows()
        coverage, comparison = tcp.complete(rows)
        report = dict(matrix=tcp.MATRIX, schema_version=tcp.SCHEMA, settings=tcp.settings(), status="passed", reason=None,
                      metadata=metadata(), samples=rows, coverage=coverage, comparison=comparison)
        # Exercise all 400 scheduled records without manufacturing 25 million raw latencies. The raw fixture
        # above exercises the real validator; here only that validation is replaced with known results.
        derived = {r["logs"]: {key: copy.deepcopy(r[key]) for key in ("metrics", "raw_evidence", "tcp_delta")} for r in rows}

        def synthetic_validator(row, *_):
            row.update(copy.deepcopy(derived[row["logs"]]))

        with tempfile.TemporaryDirectory() as directory, patch.object(tcp, "validate_sample", synthetic_validator):
            path = Path(directory) / "controlled-results.json"
            path.write_text(json.dumps(report))
            self.assertEqual(tcp.recompute(report, path.parent), comparison)
            self.assertIn("Controlled new-TCP runs", tcp.combine([path]))
            for name, corrupt in (
                    ("metrics", lambda r: r["samples"][17]["metrics"].update(p99_ms=10)),
                    ("order", lambda r: r["samples"][17]["order"].update(position=99)),
                    ("hash", lambda r: r["samples"][17]["raw_evidence"]["measurement"].update(latency_sha256="wrong")),
                    ("summary", lambda r: r["comparison"]["cells"][0]["requests_ge_100ms"].update(base=0))):
                bad = copy.deepcopy(report)
                corrupt(bad)
                with self.subTest(name=name), self.assertRaises(ValueError):
                    tcp.recompute(bad, path.parent)
            with self.assertRaisesRegex(ValueError, "duplicate run"):
                tcp.combine([path, path])
            copied = Path(directory) / "copy.json"
            second = copy.deepcopy(report)
            second["metadata"]["run_id"] = "18"
            copied.write_text(json.dumps(second))
            with self.assertRaisesRegex(ValueError, "copied measurement"):
                tcp.combine([path, copied])


if __name__ == "__main__":
    unittest.main()
