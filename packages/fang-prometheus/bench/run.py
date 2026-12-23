#!/usr/bin/env python3
"""Compare one proof-enabled binary with metrics off, on, or scraped at a synthetic 20 Hz."""
import argparse
import http.client
import itertools
import json
import os
from pathlib import Path
import runpy
import subprocess
import threading
import time

# Reuse the canonical request generator and measured-window helpers, without
# altering the ordinary benchmark workload or its trusted matrix selection.
HARNESS = runpy.run_path(str(Path(__file__).resolve().parents[3] / "benchmarks" / "run.py"))
REQUESTS = 65536
REPETITIONS = 6
CLIENTS = (16, 64, 256)
ARMS = ("disabled", "metrics", "scrape")


def scrape_loop(port, stop, started, evidence):
    started.set()
    while not stop.is_set():
        begin = time.monotonic()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/metrics", headers={"Authorization": "Bearer fang-fixture-token"})
            resp = conn.getresponse()
            body = resp.read(65_537)
            if resp.status == 200 and len(body) <= 65_536 and b"fang_dispatch_requests_total" in body:
                evidence["success"] += 1
            else:
                evidence["errors"] += 1
        except (OSError, http.client.HTTPException):
            evidence["errors"] += 1
        finally:
            conn.close()
        stop.wait(max(0.0, .05 - (time.monotonic() - begin)))


def sample(server_binary, client, output, env, arm, workload, mode, clients, repetition, calibration):
    logs = output / f"{workload}-{mode}-{clients}-{repetition}-{arm}"
    logs.mkdir()
    batch = 1 if mode == "new-tcp" else 16
    row = dict(framework=arm, workload=workload, clients=clients, mode=mode, repetition=repetition,
               logs=logs.name, status="failed", reason=None, measurement=None,
               diagnostic=dict(variant="prometheus", requests=REQUESTS, trace=False, stagger_ms=0))
    stdout = logs / "server.stdout.log"
    try:
        with stdout.open("w") as out, (logs / "server.stderr.log").open("w") as err:
            with subprocess.Popen([str(server_binary), f"--{arm}"], stdin=subprocess.PIPE,
                                  stdout=out, stderr=err, env=env) as process:
                try:
                    port = HARNESS["await_port"](process, stdout)
                    for phase, count in (("readiness", 1), ("warmup", max(4, 1024 // clients))):
                        row[phase], _ = HARNESS["request_phase"](
                            client, port, workload, 1 if phase == "readiness" else clients,
                            count, 1 if phase == "readiness" else batch, logs, phase, env)
                        if row[phase]["status"] != "passed":
                            raise RuntimeError(f"{phase} sample failed")
                    row["listener"] = HARNESS["listener_context"](process.pid, port, calibration)
                    HARNESS["verify_backlog"](row["listener"], 4096)
                    stop, started = threading.Event(), threading.Event()
                    scrapes = dict(success=0, errors=0)
                    scraper = None
                    if arm == "scrape":
                        ports = [line.split()[1] for line in stdout.read_text().splitlines() if line.startswith("ADMIN ")]
                        if len(ports) != 1:
                            raise RuntimeError("expected exactly one admin listener")
                        scraper = threading.Thread(target=scrape_loop,
                            args=(int(ports[0]), stop, started, scrapes), daemon=True)
                        scraper.start()
                    try:
                        if scraper and not started.wait(2):
                            raise RuntimeError("scraper startup timeout")
                        row["measurement"], row["server_cpu_percent"] = HARNESS["request_phase"](
                            client, port, workload, clients, REQUESTS // clients, batch, logs,
                            "measurement", env, process.pid, row["diagnostic"])
                        row["server_peak_rss_bytes"] = HARNESS["peak_rss"](process.pid)
                    finally:
                        stop.set()
                        if scraper:
                            scraper.join(3)
                            if scraper.is_alive():
                                raise RuntimeError("scraper stop timeout")
                    row["scrapes"] = scrapes
                    if arm == "scrape" and (scrapes["success"] == 0 or scrapes["errors"]):
                        raise RuntimeError("no successful scrapes or a scrape failed")
                    if row["measurement"]["status"] != "passed":
                        raise RuntimeError("measurement failed")
                finally:
                    process.stdin.close()
                    try:
                        row["server_exit_code"] = process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        row["server_exit_code"] = process.wait()
        if row["server_exit_code"] != 0:
            raise RuntimeError("server failed clean shutdown")
        records = [line.split() for line in stdout.read_text().splitlines() if line.startswith("METRIC_COUNTS ")]
        if len(records) != 1 or len(records[0]) != 3:
            raise RuntimeError("missing or ambiguous metrics witness")
        observed, missing_clock = map(int, records[0][1:])
        expected = 1 + clients * max(4, 1024 // clients) + REQUESTS if arm != "disabled" else 0
        row["metrics_events"] = dict(expected=expected, observed=observed, missing_clock=missing_clock)
        if observed != expected or missing_clock != 0:
            raise RuntimeError("metrics witness differs from successful requests")
        row["status"] = "passed"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        row["reason"] = str(error)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--client", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    cpus = sorted(os.sched_getaffinity(0))
    env = dict(os.environ, GOMAXPROCS=str(len(cpus)))
    binaries = dict(fang=args.server.resolve(), client=args.client.resolve())
    metadata = HARNESS["metadata"](cpus, binaries, args.output)
    metadata["binaries"] = HARNESS["binary_identity"](binaries)
    report = dict(schema_version=1, reference="disabled", status="incomplete",
                  observation="same four shared cores; synthetic authenticated loopback scrape target 20 Hz only in third arm; CPU/RSS include the admin worker in that arm",
                  requests_per_sample=REQUESTS, repetitions=REPETITIONS, metadata=metadata,
                  samples=[], comparisons=[])
    calibration = HARNESS["calibrate_send_q"]()
    report["send_q_calibration"] = calibration
    target = args.output / "prometheus-overhead-results.json"

    def publish():
        target.write_text(json.dumps(report, indent=2) + "\n")

    # Each arm is first/middle/last twice; each ordered adjacent pair is represented.
    orders = tuple(itertools.permutations(ARMS))
    assert REPETITIONS == len(orders)
    for repetition, order in enumerate(orders, start=1):
        for workload in ("plaintext", "json"):
            for mode in ("keep-alive", "new-tcp"):
                for clients in CLIENTS:
                    for arm in order:
                        row = sample(binaries["fang"], binaries["client"], args.output, env, arm,
                                     workload, mode, clients, repetition, calibration)
                        report["samples"].append(row)
                        publish()
                        print(workload, mode, clients, repetition, arm, row["status"], flush=True)
    report["status"] = "passed" if all(row["status"] == "passed" for row in report["samples"]) else "failed"
    report["comparisons"] = HARNESS["latency_comparisons"](report["samples"], "disabled")
    report["scrape_vs_metrics"] = [row for row in HARNESS["latency_comparisons"](report["samples"], "metrics") if row["framework"] == "scrape"]
    publish()
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
