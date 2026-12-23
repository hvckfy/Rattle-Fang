#!/usr/bin/env python3
"""Compare disabled, synchronous and queued JSON Lines sinks using one proof-enabled binary."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess

# Reuse the canonical request generator and measured-window helpers, without
# altering the ordinary benchmark workload or its trusted matrix selection.
HARNESS = runpy.run_path(str(Path(__file__).resolve().parents[3] / "benchmarks" / "run.py"))
REQUESTS = 16384
REPETITIONS = 6
CLIENTS = (16, 64, 256)
ARMS = ("disabled", "inline", "queued")


def sample(server_binary, client, output, env, arm, workload, mode, clients, repetition, calibration):
    logs = output / f"{workload}-{mode}-{clients}-{repetition}-{arm}"
    logs.mkdir()
    batch = 1 if mode == "new-tcp" else 16
    row = dict(framework=arm, workload=workload, clients=clients, mode=mode, repetition=repetition,
               logs=logs.name, status="failed", reason=None, measurement=None,
               diagnostic=dict(variant="request-log-queued", requests=REQUESTS, trace=False, stagger_ms=0))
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
                    row["measurement"], row["server_cpu_percent"] = HARNESS["request_phase"](
                        client, port, workload, clients, REQUESTS // clients, batch, logs,
                        "measurement", env, process.pid, row["diagnostic"])
                    row["server_peak_rss_bytes"] = HARNESS["peak_rss"](process.pid)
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
        records = [line.split() for line in stdout.read_text().splitlines() if line.startswith("LOG_RECORDS ")]
        if len(records) != 1 or len(records[0]) != 9:
            raise RuntimeError("missing or ambiguous log sink witness")
        names = ("accepted", "written", "contention", "full", "oversize", "closed", "uncertain", "discarded")
        counters = dict(zip(names, map(int, records[0][1:])))
        expected = 1 + clients * max(4, 1024 // clients) + REQUESTS if arm != "disabled" else 0
        admission_drops = sum(counters[name] for name in ("contention", "full", "oversize", "closed"))
        row["log_events"] = dict(expected=expected, admission_drops=admission_drops, **counters)
        if counters["accepted"] + admission_drops != expected:
            raise RuntimeError("sink admission witness differs from successful requests")
        if counters["accepted"] != counters["written"] + counters["uncertain"] + counters["discarded"]:
            raise RuntimeError("accepted record accounting is inconsistent")
        if counters["uncertain"] or counters["discarded"] or counters["oversize"] or counters["closed"]:
            raise RuntimeError("unexpected failure or abandoned records")
        if arm != "queued" and admission_drops:
            raise RuntimeError("unexpected synchronous admission drops")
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
                  sink="same JSON Lines per-record write to /dev/null; inline mutex vs queued worker; queued drops are measured",
                  requests_per_sample=REQUESTS, repetitions=REPETITIONS, metadata=metadata,
                  samples=[], comparisons=[])
    calibration = HARNESS["calibrate_send_q"]()
    report["send_q_calibration"] = calibration
    target = args.output / "queued-log-results.json"

    def publish():
        target.write_text(json.dumps(report, indent=2) + "\n")

    for repetition in range(1, REPETITIONS + 1):
        offset = (repetition - 1) % len(ARMS)
        order = ARMS[offset:] + ARMS[:offset]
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
    publish()
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
