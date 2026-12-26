#!/usr/bin/env python3
"""CI-only #531 end-to-end fixed-offer mixed completion experiment."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time

# Only this exact candidate's existing reviewed harness is imported.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run

BASE = "fc496a7f169ca639ddc6504baed5336853015b64"
HEAD = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
ARMS = ("base-1", "head-1", "base-2", "head-2")
SQUARE = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
# First reproduce the original 128-sample design without changing its order.
CONFIRM_CELLS = (
    ("mixed-20-low", "mixed", 20, 1000),
    ("mixed-20-high", "mixed", 20, 4000),
    ("mixed-zero", "mixed", 0, 4000),
    ("fast-only", "plaintext", 0, 4000),
)
# The prior mixed-zero control had two late-sends-limited samples. Run a
# separate, predetermined lower-offer control after confirmation, regardless
# of the confirmation result. Never adapt the rate or keep only lucky rows.
TARGET_CELLS = (("mixed-zero-low", "mixed", 0, 2000),)
PHASES = (("confirmation", CONFIRM_CELLS), ("targeted-low", TARGET_CELLS))
CELLS = CONFIRM_CELLS + TARGET_CELLS
CELL_PHASE = {cell[0]: phase for phase, cells in PHASES for cell in cells}
PRIOR_RESEARCH = "1e4056030a92028ef3243307461ea8eae77f4342"
PRIOR_RUN = "51879508036"
PRIOR_ARTIFACT = "17887878678"
REPETITIONS = 8
CLIENTS = 128
REQUESTS = 16384
BATCH = 16
T95_DF7 = 2.365
# Every decision here is recorded before the measurement. No adaptation based on
# partial timings. Fixed rates are intentionally below zero-think capacity.


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def tails(values):
    need(values and all(type(v) is int and v > 0 for v in values), "invalid or absent latency")
    values = sorted(values)
    return {f"p{q}_ms": values[math.ceil(q / 100 * len(values)) - 1] / 1e6
            for q in (50, 95, 99, 99.9)} | {"count": len(values), "min_ms": values[0] / 1e6}


def validate_sample(row, output, cell):
    cell_name, workload, delay, rate = cell
    raw = json.loads((output / row["logs"] / "measurement.json").read_text())
    m = row["measurement"]
    all_latencies = raw["latency_ns"]
    need(row["status"] == "passed" and m["status"] == "passed" and row["server_exit_code"] == 0,
         "server/client/readiness/warm-up/shutdown failed")
    need(m["successes"] == REQUESTS and m["expected_requests"] == REQUESTS and
         m["errors"] == 0 and m["unattempted"] == 0 and not raw["errors"], "incomplete measured requests")
    need(m["connections"] == run.rated_connections(CLIENTS, REQUESTS // CLIENTS, BATCH), "connection count")
    result = {"all": tails(all_latencies)}
    if workload == "mixed":
        fast, waiting = raw["fast_latency_ns"], raw["wait_latency_ns"]
        need(len(fast) == len(waiting) == REQUESTS // 2, "wrong mixed class populations")
        need(sorted(fast + waiting) == sorted(all_latencies), "mixed classes do not partition the raw samples")
        result["fast"], result["waiting"] = tails(fast), tails(waiting)
        if delay:
            # Protocol latency starts at the due time, before any connection work.
            # A missing artificial delay cannot pass the intended delayed cell.
            need(result["waiting"]["min_ms"] >= delay - 1, "delayed response returned too early")
    else:
        need("fast_latency_ns" not in raw and "wait_latency_ns" not in raw, "unexpected mixed controls")
        result["fast"] = result["all"]
    load = m["load"]
    need(load["offered_rps"] == rate, "offered rate mismatch")
    need(type(raw["elapsed_ns"]) is int and raw["elapsed_ns"] > 0, "invalid elapsed time")
    observed_rps = REQUESTS * 1e9 / raw["elapsed_ns"]
    need(math.isclose(m["requests_per_second"], observed_rps, rel_tol=1e-12), "achieved rate mismatch")
    cpu = m["server_cpu_window"]
    rss = row["server_peak_rss_bytes"]
    need(type(cpu["delta_ticks"]) is int and cpu["delta_ticks"] > 0 and
         type(cpu["ticks_per_second"]) is int and cpu["ticks_per_second"] > 0, "missing process CPU counters")
    need(rss["status"] == "measured" and type(rss["value"]) is int and rss["value"] > 0,
         "missing process RSS high-water mark")
    metrics = {
        "rps": observed_rps,
        "server_cpu_us_per_request": cpu["delta_ticks"] / cpu["ticks_per_second"] * 1e6 / REQUESTS,
        "peak_rss_mib": rss["value"] / (1 << 20),
        "client_cpu_us_per_request": raw["cpu_ns"] / 1e3 / REQUESTS,
    }
    for kind, stat in result.items():
        for q in (50, 95, 99, 99.9):
            metrics[f"{kind}_p{q}_ms"] = stat[f"p{q}_ms"]
    need(all(math.isfinite(v) and v > 0 for v in metrics.values()), "invalid metrics")
    return {"classes": result, "metrics": metrics,
            "eligible_for_latency_comparison": load["rate_met"] and not load["client_limits"],
            "rate_met": load["rate_met"], "client_limits": load["client_limits"]}


def interval(values):
    need(len(values) == REPETITIONS and all(math.isfinite(v) for v in values), "incomplete paired repetitions")
    avg = statistics.mean(values)
    radius = T95_DF7 * statistics.stdev(values) / math.sqrt(len(values))
    return {"n": len(values), "percent": 100 * math.expm1(avg),
            "low": 100 * math.expm1(avg - radius), "high": 100 * math.expm1(avg + radius)}


def plan_blocks():
    """Predeclared phase, repetition, rotating cell order and balanced arm order."""
    for phase, cells in PHASES:
        for rep in range(1, REPETITIONS + 1):
            order = tuple(ARMS[i] for i in SQUARE[(rep - 1) % len(SQUARE)])
            rotation = (rep - 1) % len(cells)
            yield phase, rep, cells[rotation:] + cells[:rotation], order


def analyze(samples):
    comparisons = {}
    for cell, workload, delay, rate in CELLS:
        rows = [r for r in samples if r["cell"] == cell]
        by_key = {(r["row"]["repetition"], r["row"]["framework"]): r for r in rows}
        expected = {(r, arm) for r in range(1, REPETITIONS + 1) for arm in ARMS}
        if (len(rows) != len(expected) or set(by_key) != expected
                or any("validated" not in r or r.get("phase") != CELL_PHASE[cell] for r in rows)):
            comparisons[cell] = {"status": "incomplete-or-wire-error", "samples": len(rows)}
            continue
        compatible = all(r["validated"]["eligible_for_latency_comparison"] for r in rows)
        absolute = {arm: {k: statistics.median(
            r["validated"]["metrics"][k] for r in rows if r["row"]["framework"] == arm)
            for k in rows[0]["validated"]["metrics"]} for arm in ARMS}
        result = {"status": "measured-review-required" if compatible else "generator-limited-or-rate-missed",
                  "samples": len(rows), "absolute_arm_medians": absolute, "intervals": {}}
        # Only complete, rate-met, unflagged cells earn paired intervals.
        if compatible:
            for k in absolute[ARMS[0]]:
                contrast = {"head_base": [], "base_copies": [], "head_copies": []}
                for repetition in range(1, REPETITIONS + 1):
                    a, b, c, d = (math.log(by_key[repetition, arm]["validated"]["metrics"][k]) for arm in ARMS)
                    contrast["head_base"].append((b + d - a - c) / 2)
                    contrast["base_copies"].append(c - a)
                    contrast["head_copies"].append(d - b)
                result["intervals"][k] = {name: interval(v) for name, v in contrast.items()}
        comparisons[cell] = result
    return comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cpus = sorted(os.sched_getaffinity(0))
    need(len(cpus) == 4, "research design requires exactly four visible logical CPUs")
    placement = {"server": cpus[:2], "client": cpus[2:]}
    env = dict(os.environ, GOMAXPROCS="2")
    bin_dir = args.bin_dir.resolve()
    originals = {"base": bin_dir / "base", "head": bin_dir / "head", "client": bin_dir / "client"}
    records = {arm: json.loads((output / f"{arm}-native.json").read_text()) for arm in ("base", "head")}
    for arm, revision in (("base", BASE), ("head", HEAD)):
        record = records[arm]
        need(record["revision"] == revision and record["native_sha256"] == digest(originals[arm])
             and record["no_fallback"] is True and record["byte_equal"] is True and
             record["declared_axiom_ledger"] is False and record["fixture_root_to_verdict_bound"] is True,
             "native receipt or fixture proof binding mismatch")
    meta = run.metadata(cpus, originals, output)
    meta["go_max_procs"] = len(placement["client"])
    meta["binaries"] = run.binary_identity(originals)
    meta["research_commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    meta["revisions"] = {"base": BASE, "head": HEAD}
    need(meta["run_id"] != PRIOR_RUN and meta["run_attempt"] == "1",
         "repeat research requires a fresh hosted run, not another attempt of a failed run")
    meta["prior_evidence"] = {"research_commit": PRIOR_RESEARCH, "run_id": PRIOR_RUN,
                             "artifact_id": PRIOR_ARTIFACT, "status": "incomplete-or-generator-limited"}
    meta["harness_sha256"] = {name: digest(path) for name, path in (
        ("run.py", HERE.parent / "run.py"), ("measure.py", Path(__file__).resolve()),
        ("owned_server.rt", HERE / "owned_server.rt"), ("check_native.py", HERE / "check_native.py"))}
    meta["native_receipts"] = records
    meta["cpu_placement"] = placement
    meta["coordinator"] = "base: legacy defer_after native timer; head: capped single application timer FIFO at 20ms only"
    report = {"schema": 1, "status": "incomplete", "metadata": meta,
              "design": {"cells": CELLS, "phases": PHASES, "arms": ARMS, "square": SQUARE,
                         "repetitions": REPETITIONS, "requests": REQUESTS, "clients": CLIENTS, "batch": BATCH,
                         "expected_samples": len(CELLS) * REPETITIONS * len(ARMS)},
              "samples": [], "comparisons": {}}

    def publish():
        (output / "completion-results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        lines = ["## #531 owned completion end-to-end research", "",
                 f"Base {BASE}; head {HEAD}; status: {report['status']}.",
                 "Fixed offered RPS; this is not maximum throughput or an isolated scheduler comparison.",
                 "A/A and A/B within each cell; independent review required even if all samples are valid.",
                 f"Prior run {PRIOR_RUN}, artifact {PRIOR_ARTIFACT}, retained unchanged.",
                 "Original four-cell confirmation first; predetermined 2000 RPS mixed-zero control second."]
        for cell, item in report["comparisons"].items():
            lines.append(f"- {CELL_PHASE[cell]} / {cell}: {item['status']} ({item['samples']} samples)")
        (output / "summary.md").write_text("\n".join(lines) + "\n")

    publish()
    for phase, rep, cells, order in plan_blocks():
        fresh = bin_dir / (f"copies-{rep}" if phase == "confirmation" else f"copies-targeted-low-{rep}")
        fresh.mkdir()
        binaries = {"client": originals["client"]}
        for arm in ARMS:
            binaries[arm] = fresh / arm
            origin = originals[arm.partition("-")[0]]
            shutil.copy2(origin, binaries[arm])
            need(digest(origin) == digest(binaries[arm]), "A/A binary copy changed")
        for cell in cells:
            label, workload, delay, rate = cell
            for arm in order:
                diagnostic = dict(variant=label, workers=64, deferred=True, mixed=True, wait_ms=delay,
                                  cpus=placement, requests=REQUESTS, batch=BATCH, stagger_ms=0, trace=False,
                                  extended_tail=True, rate=rate)
                started = time.monotonic()
                row = run.sample(arm, workload, CLIENTS, "keep-alive", rep, binaries, output, env, diagnostic)
                record = {"phase": phase, "cell": label, "row": row,
                          "started_seconds": started, "finished_seconds": time.monotonic()}
                try:
                    record["validated"] = validate_sample(row, output, cell)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    record["invalid_reason"] = str(error)
                report["samples"].append(record)
                publish()
                print(phase, label, rep, arm, "valid" if "validated" in record else "invalid", flush=True)
    report["comparisons"] = analyze(report["samples"])
    passed = (len(report["samples"]) == report["design"]["expected_samples"]
              and set(report["comparisons"]) == set(CELL_PHASE)
              and all(row["status"] == "measured-review-required" for row in report["comparisons"].values()))
    report["status"] = "complete-review-required" if passed else "incomplete-or-generator-limited"
    publish()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
