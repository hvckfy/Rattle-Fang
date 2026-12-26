#!/usr/bin/env python3
"""CI-only exact #531 matched 512-client fixed-rate RSS ladder; research only."""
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
sys.path.insert(0, str(HERE))
import run
import strict_graph
from strict_build_inputs import RATTLE_COMPILER_SHA256
import axum_receipt
import precision_client
import rss_observe

BASE = "fc496a7f169ca639ddc6504baed5336853015b64"
BASE_TREE = "8d8cdfe761bae0f9c159d08914b3f3b0d824e72c"
CANDIDATE = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
CANDIDATE_TREE = "f816f5654525a1aa260813c51e697e481501ec19"
FANG_ROW_PINS = {
    "base": ("ordinary", BASE, BASE_TREE, "b3a96773dd0af065751a2273eab461f79e4142a00e54fef1b13c2da11fc12d57"),
    "owned": ("owned", CANDIDATE, CANDIDATE_TREE, "330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568"),
}
# Two independent byte-identical physical copies per system. Six balanced
# Williams orders: every arm occupies each position exactly once per cell
# and every ordered pair is adjacent exactly once.
ARMS = ("base-1", "owned-1", "axum-1", "base-2", "owned-2", "axum-2")
SQUARE = tuple(tuple((i + r) % 6 for i in (0, 1, 5, 2, 4, 3)) for r in range(6))
# One equal client cohort for every preregistered offered rate. At
# 20k RPS a 50% 20ms wait already needs 200 simultaneous waits even
# before overhead. 128 clients could not furnish that schedule.
CLIENTS = 512
RATES = (1000, 4000, 8000, 12000, 16000, 20000)
MIN_REQUESTS = 16384
MIN_SECONDS = 6
def request_count(rate):
    # Multiples of 2*clients guarantee exact per-worker alternating 50:50.
    quantum = 2 * CLIENTS
    return ((max(MIN_REQUESTS, MIN_SECONDS * rate) + quantum - 1) // quantum) * quantum
CELLS = tuple((f"mixed-20-{rate}", "mixed", 20, rate, CLIENTS, request_count(rate)) for rate in RATES)
CELL_NAMES = {cell[0] for cell in CELLS}
QUAL_REPETITIONS = 2
QUAL_ARMS = ARMS
PRIOR_RESEARCH = "83b280238c14337cd93eb4be74496e44f9e00865"
PRIOR_RESEARCH_TREE = "05394a16ed575c312c56698cdbafb54121a4579d"
PRIOR_RUN = "51953036072"
PRIOR_ARTIFACT = "17915112704"
PRIOR_ARTIFACT_SHA256 = "0f1c9198a55d5a671bbd2d06b90e458b25fc8e4b0d959f7be5295980a106b97f"
# Exact original hosted images, independently materialized and recorded.
# Any byte drift is a refused new study, not silently another experiment.
PRIOR_BINARIES = {
    "base":{"bytes":600704,"sha256":"ee6b90beebc85e2eca2e8422c38cebcdcea9a436317291e3e56eaceeb659dff5"},
    "owned":{"bytes":610608,"sha256":"3c5214738bd7a2ecbffde71742a924a47e8c60ca7e7a675b8e104a97af21feb8"},
    "axum":{"bytes":1887648,"sha256":"c79653931584a3020bbdb174e6554d12d2b0c8deb97a4da2b16a211162818ca6"},
    "client":{"bytes":5964635,"sha256":"4c9f6e610153aca0b9a7fb866ed712f2285176ace3eb387c911fdbbb7bb8aa93"},
}
# Only the outer harness supervisor timeout is shorter and applies to
# every system; exact stock binaries and successful timed path unchanged.
CLIENT_TIMEOUT = 45
REPETITIONS = 6
BATCH = 16
T95_DF5 = 2.571
SYSTEMS = ("base", "owned", "axum")
COMPARISONS = (("owned", "base"), ("owned", "axum"), ("base", "axum"))
EXPECTED_SAMPLES = len(CELLS) * REPETITIONS * len(ARMS)
QUAL_SAMPLES = len(CELLS) * QUAL_REPETITIONS * len(QUAL_ARMS)
DIAG_SAMPLES = len(CELLS) * len(ARMS)
SERVER_CPU_LIMIT = 0.90
BLOCKED_TAIL_LIMIT = 0.50
# No adaptive offered rate, selective retry, saturation/default H1 claim
# or automatic merge clearance. No historical cross-run ranking.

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


def system(arm):
    need(arm in ARMS, "wrong named arm")
    return arm.rsplit("-", 1)[0]


def diagnostic_for(cell, placement, arm):
    label, workload, delay, rate, clients, requests = cell
    need(cell in CELLS and type(rate) is int and rate > 0, "wrong or unpaced exact cell")
    options = dict(variant=label, mixed=True, wait_ms=delay, cpus=placement,
                   requests=requests, batch=BATCH, stagger_ms=0, trace=False,
                   extended_tail=True, rate=rate)
    if system(arm) != "axum":
        options.update(workers=64, deferred=True)
    return options


def raw_class_indices(clients, per_client):
    # Stock Go client merges per-worker arrays in worker ordinal order.
    # Within each worker one request at a time; (worker+request)%2==0 fast.
    need(type(clients) is int and clients > 0 and type(per_client) is int and per_client > 0,
         "invalid mixed roster")
    return {name: [worker * per_client + request for worker in range(clients)
                   for request in range(per_client) if (worker + request) % 2 == parity]
            for name, parity in (("fast", 0), ("waiting", 1))}


def class_partition(raw, clients, per_client):
    lat = raw["latency_ns"]
    indices = raw_class_indices(clients, per_client)
    need(len(lat) == clients * per_client, "wrong raw mixed roster")
    for kind, field in (("fast", "fast_latency_ns"), ("waiting", "wait_latency_ns")):
        values = [lat[i] for i in indices[kind]]
        need(raw.get(field, []) == values, "wrong ordered raw mixed class partition")
    return indices


def measured_class_load(raw, indices, delay):
    lat = raw["latency_ns"]
    parts = [raw[key] for key in ("blocked_ns", "late_ns", "dial_ns")]
    need(all(type(v) is list and len(v) == len(lat)
             and all(type(x) is int and x >= 0 for x in v) for v in parts)
         and all(sum(x) < l for l, *x in zip(lat, *parts))
         and type(raw["cpu_ns"]) is int and raw["cpu_ns"] > 0,
         "malformed fixed timing components")
    exchange = [l - sum(x) for l, *x in zip(lat, *parts)]
    need(all(exchange[i] >= (delay - 1) * 1_000_000 for i in indices["waiting"]),
         "actual waiting exchange completed too early after removing generator delays")
    result = {}
    for kind, rows in indices.items():
        tail = sorted(rows, key=lambda i: lat[i])[-max(1, len(rows)//100):]
        total = sum(lat[i] for i in tail)
        fraction = {name: sum(values[i] for i in tail) / total for name, values in
                    zip(("blocked", "late", "connect", "exchange"), (*parts, exchange))}
        result[kind] = {"slowest_percent_share": fraction,
                        "exchange": tails([exchange[i] for i in rows]),
                        "requests": len(rows),
                        "through_drain_rps": len(rows) * 1e9 / raw["elapsed_ns"],
                        "late_limit": fraction["late"] >= run.LATE_TAIL_LIMIT}
    return result

def fixed_load(raw, measurement, offered, requests, client_cpus):
    # Every sample uses the same fixed offered schedule and raw
    # diagnostics; only the separately sealed final precision wait differs
    # from the pinned original client.
    need(type(offered) is int and offered > 0 and client_cpus == 2
         and requests == len(raw["latency_ns"]) and requests == measurement["successes"],
         "wrong fixed offered-rate sample identity")
    observed = run.rate_metrics(raw, offered, client_cpus)
    need(measurement["load"] == observed and observed["offered_rps"] == offered,
         "fixed offered rate or generator counters mismatch")
    return dict(observed, client_cpu_us_per_request=raw["cpu_ns"] / 1e3 / requests)


def validate_sample(row, output, cell, placement, arm):
    label, workload, delay, rate, clients, requests = cell
    need(row["diagnostic"] == diagnostic_for(cell, placement, arm) and row["workload"] == workload
         and row["mode"] == "keep-alive" and row["clients"] == clients
         and row["max_requests_per_connection"] == BATCH, "wrong sample configuration")
    need(row["status"] == "passed" and row["server_exit_code"] == 0,
         "server/client/readiness/warm-up/shutdown failed")
    need(not any((output / row["logs"] / name).read_bytes() for name in
                 ("readiness.stderr.log", "warmup.stderr.log", "measurement.stderr.log", "server.stderr.log")),
         "unexpected measured process stderr")
    for phase, count, connections in (
            ("readiness", 1, 1),
            ("warmup", clients * max(4, 1024 // clients),
             clients * math.ceil(max(4, 1024 // clients) / BATCH)),
            ("measurement", requests,
             run.rated_connections(clients, requests // clients, BATCH))):
        raw = json.loads((output / row["logs"] / (phase + ".json")).read_text())
        m = row[phase]
        lat = raw["latency_ns"]
        need(type(lat) is list and type(raw["connections"]) is int and raw["errors"] == []
             and m["status"] == "passed" and m["successes"] == m["expected_requests"] == count == len(lat)
             and m["errors"] == m["unattempted"] == m["client_exit_code"] == 0 and not raw["errors"]
             and m["connections"] == m["expected_connections"] == raw["connections"] == connections,
             "incomplete phase requests or connections")
        need(type(raw["elapsed_ns"]) is int and raw["elapsed_ns"] > 0
             and math.isclose(m["requests_per_second"], count * 1e9 / raw["elapsed_ns"], rel_tol=1e-12),
             "invalid phase elapsed or request rate")
        need(not any(k in raw for k in ("heartbeat_error", "workers")), "unexpected heartbeat error or trace")
        classes = {"all": tails(lat)}
        for q in (50, 95, 99):
            need(m["latency_ms"][f"p{q}"] == classes["all"][f"p{q}_ms"], "phase tail disagrees with raw latency")
        if phase == "measurement":
            need(m["latency_ms"]["p99.9"] == classes["all"]["p99.9_ms"]
                 and m["requests_ge_100ms"] == sum(x >= 100_000_000 for x in lat)
                 and m["requests_ge_1s"] == sum(x >= 1_000_000_000 for x in lat), "wrong extended tail counts")
        if phase != "measurement":
            need(not any(k in raw for k in ("cpu_ns", "blocked_ns", "late_ns", "dial_ns", "heartbeat_ns",
                                            "heartbeat_expirations", "heartbeat_error")),
                 "unpaced phase has offered-rate counters")
        phase_clients = 1 if phase == "readiness" else clients
        indices = class_partition(raw, phase_clients, count // phase_clients)
        classes["fast"] = tails(raw["fast_latency_ns"])
        if indices["waiting"]:
            classes["waiting"] = tails(raw["wait_latency_ns"])
            need(classes["waiting"]["min_ms"] >= delay - 1, "delayed response returned too early")
        expected_mixed = {k: {"successes":len(v), "p99_ms":classes[k]["p99_ms"] if v else None}
                          for k,v in indices.items()}
        need(m["mixed_latency"] == expected_mixed, "phase mixed tail disagrees with raw classes")
        if phase == "measurement":
            class_load = measured_class_load(raw, indices, delay)
    load = fixed_load(raw, m, rate, requests, len(placement["client"]))
    cpu = m["server_cpu_window"]
    rss = row["server_peak_rss_bytes"]
    switches = m["server_context_switches"]
    need(type(cpu["delta_ticks"]) is int and cpu["delta_ticks"] > 0
         and type(cpu["ticks_per_second"]) is int and cpu["ticks_per_second"] > 0
         and type(cpu["seconds"]) in (int,float) and math.isfinite(cpu["seconds"]) and cpu["seconds"] > 0,
         "missing process CPU counters")
    need(rss["status"] == "measured" and type(rss["value"]) is int and rss["value"] > 0,
         "missing process RSS high-water mark")
    need(all(switches[side]["status"] == "measured" and type(switches[side]["value"]) is int
             for side in ("before", "after"))
         and switches["after"]["value"] > switches["before"]["value"], "missing context-switch counters")
    tcp = m["tcp"]
    counters = ("ListenOverflows", "ListenDrops", "TCPSynRetrans", "RetransSegs")
    need(set(tcp["before"]) == set(tcp["after"]) == set(counters)
         and all(tcp[side][key]["status"] == "measured" and type(tcp[side][key]["value"]) is int
                 for side in ("before", "after") for key in counters), "missing TCP counter observations")
    delta = {key: tcp["after"][key]["value"] - tcp["before"][key]["value"] for key in counters}
    need(all(value >= 0 for value in delta.values()), "TCP counter reset")
    metrics = {
        "rps": requests * 1e9 / raw["elapsed_ns"],
        "server_cpu_us_per_request": cpu["delta_ticks"] / cpu["ticks_per_second"] * 1e6 / requests,
        "peak_rss_mib": rss["value"] / (1 << 20),
        "client_cpu_us_per_request": load["client_cpu_us_per_request"],
        "server_switches_per_request": (switches["after"]["value"] - switches["before"]["value"]) / requests,
    }
    for kind, stat in classes.items():
        for q in (50, 95, 99, 99.9):
            metrics[f"{kind}_p{q}_ms"] = stat[f"p{q}_ms"]
    need(all(math.isfinite(v) and v > 0 for v in metrics.values()), "invalid metrics")
    server_share = cpu["delta_ticks"] / cpu["ticks_per_second"] / cpu["seconds"] / len(placement["server"])
    need(math.isfinite(server_share) and server_share > 0, "missing actual server CPU share")
    blocked = [kind for kind, stat in class_load.items()
               if stat["slowest_percent_share"]["blocked"] >= BLOCKED_TAIL_LIMIT]
    flags = eligibility_flags(load, class_load, server_share, delta)
    rate_failed = load["rate_met"] is not True
    return {"classes": classes, "class_load": class_load, "load": load, "metrics": metrics, "tcp_deltas": delta,
            "requests_ge_100ms": m["requests_ge_100ms"], "requests_ge_1s": m["requests_ge_1s"],
            "eligible_for_latency_comparison": not rate_failed and not flags,
            "rate_met": load["rate_met"], "client_limits": load["client_limits"],
            "flags": flags, "client_cpu_share": load["client_cpu_share"], "server_cpu_share": server_share,
            "worker_blocked_tail_classes": blocked,
            "offered_waits_littles_law_not_observed_ownership": rate * 0.5 * delay / 1000}


def eligibility_flags(load, class_load, server_share, delta):
    flags = list(load["client_limits"]) + [kind + "-late-sends" for kind, value in class_load.items() if value["late_limit"]]
    flags += [kind + "-worker-blocked-tail" for kind, stat in class_load.items()
              if stat["slowest_percent_share"]["blocked"] >= BLOCKED_TAIL_LIMIT]
    if server_share >= SERVER_CPU_LIMIT:
        flags.append("server-no-headroom")
    if any(delta.values()):
        flags.append("tcp-noise")
    return flags


def interval(values):
    need(len(values) == REPETITIONS and all(math.isfinite(v) for v in values), "incomplete paired repetitions")
    avg = statistics.mean(values)
    radius = T95_DF5 * statistics.stdev(values) / math.sqrt(len(values))
    return {"n": len(values), "percent": 100 * math.expm1(avg),
            "low": 100 * math.expm1(avg - radius), "high": 100 * math.expm1(avg + radius)}


def plan_blocks():
    for rep in range(1, REPETITIONS + 1):
        order = tuple(ARMS[i] for i in SQUARE[rep - 1])
        rotation = (rep - 1) % len(CELLS)
        yield rep, CELLS[rotation:] + CELLS[:rotation], order


def analyze(samples, qualification):
    need(all(r["cell"] in CELL_NAMES for r in samples) and set(qualification) == CELL_NAMES, "unexpected cell or qualification roster")
    comparisons = {}
    for cell, workload, delay, rate, clients, requests in CELLS:
        rows = [r for r in samples if r["cell"] == cell]
        by_key = {(r["row"]["repetition"], r["row"]["framework"]): r for r in rows}
        expected = {(r, arm) for r in range(1, REPETITIONS + 1) for arm in ARMS}
        if qualification[cell] is not True:
            need(not rows,"timed sample taken at prequalification-refused rate")
            comparisons[cell]={"status":"prequalification-refused-no-timed-ranking","samples":0,
                                "qualification_eligible":False,"absolute_arm_medians":{},"intervals":{}}
            continue
        if (len(rows) != len(expected) or set(by_key) != expected
                or any("validated" not in r or r.get("phase") != "comparison" for r in rows)):
            comparisons[cell] = {"status": "incomplete-or-wire-error", "samples": len(rows)}
            continue
        compatible = all(eligible(r) for r in rows)
        # Whole-rate qualification is fixed BEFORE comparison. Every
        # admitted arm remains; a later refused arm suppresses all ranking.
        result = {"status": "measured-review-required" if compatible else "rate-missed-headroom-or-tcp-noise",
                  "samples": len(rows), "qualification_eligible": qualification[cell],
                  "absolute_arm_medians": {}, "intervals": {}}
        if compatible:
            metrics = set(rows[0]["validated"]["metrics"])
            need(all(set(r["validated"]["metrics"]) == metrics for r in rows), "wrong per-arm metric roster")
            absolute = {arm: {k: statistics.median(
                r["validated"]["metrics"][k] for r in rows if r["row"]["framework"] == arm)
                for k in sorted(metrics)} for arm in ARMS}
            result["absolute_arm_medians"] = absolute
            for k in sorted(metrics):
                contrast = {f"{a}_vs_{b}": [] for a,b in COMPARISONS}
                contrast.update({f"{name}_copies": [] for name in SYSTEMS})
                for repetition in range(1, REPETITIONS + 1):
                    values = {arm: math.log(by_key[repetition, arm]["validated"]["metrics"][k]) for arm in ARMS}
                    mean = {name: (values[name+"-1"] + values[name+"-2"]) / 2 for name in SYSTEMS}
                    for a,b in COMPARISONS:
                        contrast[f"{a}_vs_{b}"].append(mean[a] - mean[b])
                    for name in SYSTEMS:
                        contrast[f"{name}_copies"].append(values[name+"-2"] - values[name+"-1"])
                result["intervals"][k] = {name: interval(v) for name, v in contrast.items()}
        comparisons[cell] = result
    return comparisons


def qualification_plan():
    # Two predeclared mirrored orders; both copies of all three systems
    # at all rates. Qualification rows are not timed comparison repetitions.
    for rep in range(1, QUAL_REPETITIONS + 1):
        cells = CELLS if rep == 1 else tuple(reversed(CELLS))
        order = QUAL_ARMS if rep == 1 else tuple(reversed(QUAL_ARMS))
        yield rep, cells, order


def eligible(record):
    v = record.get("validated", {})
    return v.get("eligible_for_latency_comparison") is True and v.get("rate_met") is True and v.get("flags") == []


def qualification_results(rows):
    expected = [(rep, cell[0], arm) for rep,cells,order in qualification_plan() for cell in cells for arm in order]
    actual = [(r.get("row",{}).get("repetition"),r.get("cell"),r.get("row",{}).get("framework")) for r in rows]
    need(actual == expected and len(rows) == QUAL_SAMPLES and all(r.get("phase")=="qualification" for r in rows),
         "incomplete, duplicate or wrong qualification order")
    return {cell[0]: all(eligible(row) for row in rows if row["cell"] == cell[0]) for cell in CELLS}


def qualification_diagnostics(rows):
    # Descriptive refusal/coverage only. No rejected-rate ranking.
    out={}
    for cell in CELLS:
        entry={}
        for name in SYSTEMS:
            samples=[r for r in rows if r["cell"]==cell[0] and system(r["row"]["framework"])==name]
            valid=[r["validated"] for r in samples if "validated" in r]
            counters={}
            for value in valid:
                for flag in value["flags"]:
                    counters[flag]=counters.get(flag,0)+1
            cpu=[v["metrics"]["client_cpu_us_per_request"] for v in valid]
            ratios=[v["load"]["achieved_ratio"] for v in valid]
            entry[name]={"attempts":len(samples),"validated":len(valid),
                         "rate_missed":sum(v["rate_met"] is not True for v in valid),
                         "flags":counters,"invalid_or_wire_failure":len(samples)-len(valid),
                         "client_cpu_us_per_request_range":[min(cpu),max(cpu)] if cpu else None,
                         "achieved_ratio_range":[min(ratios),max(ratios)] if ratios else None}
        out[cell[0]]=entry
    return out


def collect(phase, rep, arm, cell, binaries, output, env, placement):
    label, workload, delay, rate, clients, requests = cell
    diagnostic = diagnostic_for(cell, placement, arm)
    image_files = {"server": binaries[arm], "client": binaries["client"]}
    identity = run.binary_identity(image_files)
    physical = {name: [path.stat().st_dev, path.stat().st_ino] for name,path in image_files.items()}
    started = time.monotonic()
    try:
        # Exact original uninstrumented timed sample. Never read procfs maps
        # or run a diagnostic observer inside this window.
        row = run.sample(arm, workload, clients, "keep-alive", rep, binaries, output, env, diagnostic)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.TimeoutExpired) as error:
        # Record the failed expected arm; its partial raw directory remains.
        row = {"framework":arm, "repetition":rep, "workload":workload, "clients":clients,
               "status":"failed", "reason":type(error).__name__}
    record = {"phase":phase, "cell":label, "row":row, "binary_identity": identity,
              "physical_files": physical, "started_seconds":started, "finished_seconds":time.monotonic()}
    try:
        need(row["executable_bytes"] == binaries[arm].stat().st_size
             and row["framework"] == arm and row["repetition"] == rep
             and run.binary_identity(image_files) == identity
             and {name: [path.stat().st_dev,path.stat().st_ino] for name,path in image_files.items()} == physical,
             "wrong executable identity or run arm")
        record["validated"] = validate_sample(row, output, cell, placement, arm)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
        record["invalid_reason"] = str(error)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--precision-receipt", type=Path, required=True)
    args = parser.parse_args()
    need(run.CLIENT_TIMEOUT == 120 and run.SERVER_TIMEOUT == 10, "unexpected prior harness timeout")
    run.CLIENT_TIMEOUT = CLIENT_TIMEOUT
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cpus = sorted(os.sched_getaffinity(0))
    need(len(cpus) == 4, "research design requires exactly four visible logical CPUs")
    host = rss_observe.host_identity()
    need(host["cpu_affinity"] == cpus and host["effective_cpu_capacity"] == 4.0,
         "requires actual full four-logical CPU capacity")
    split = run.placements(cpus)["split"]
    placement = {"server": split["server"], "client": split["client"]}
    need(len(placement["server"]) == len(placement["client"]) == 2
         and not split["core_shared_by_sides"], "requires disjoint 2+2 logical CPU placement")
    # Require the visible logical CPU halves do not separate SMT siblings.
    # Record actual topology and disallow silently sharing physical cores.
    physical = {}
    for cpu in cpus:
        topology = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        physical[cpu] = [int((topology / key).read_text()) for key in ("physical_package_id", "core_id")]
    need(all(physical[a] != physical[b] for a in placement["server"] for b in placement["client"])
         and rss_observe.complete_whole_cores(host["topology"], placement),
         "requested 2+2 split shares or divides a physical core")
    # Only stock executables with fixed loopback flags; no ambient token,
    # credentials, compiler override, proxy or custom loader environment.
    env = {"PATH": "/usr/bin:/bin", "GOMAXPROCS": "2",
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TZ": "UTC"}
    masks = {}
    for kind in ("server", "client"):
        command, child_env = run.pinned(
            ["/usr/bin/python3", "-I", "-c", "import os,json; print(json.dumps(sorted(os.sched_getaffinity(0))))"],
            env, placement[kind])
        masks[kind] = json.loads(subprocess.check_output(command, env=child_env))
        need(masks[kind] == sorted(placement[kind]), "actual taskset placement probe mismatched")
    bin_dir = args.bin_dir.resolve()
    originals = {name: bin_dir / name for name in (*SYSTEMS, "client")}
    need(all(path.is_file() and not path.is_symlink() for path in originals.values())
         and len({(p.stat().st_dev, p.stat().st_ino) for p in originals.values()}) == len(originals),
         "missing or aliased original native images")
    research = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    need(subprocess.check_output(["git", "rev-list", "--parents", "-n1", "HEAD"], text=True).split()
         == [research, PRIOR_RESEARCH]
         and subprocess.check_output(["git", "rev-list", "--parents", "-n1", PRIOR_RESEARCH], text=True).split()
         == [PRIOR_RESEARCH, CANDIDATE]
         and subprocess.check_output(["git", "rev-parse", PRIOR_RESEARCH + "^{tree}"], text=True).strip() == PRIOR_RESEARCH_TREE
         and subprocess.check_output(["git", "rev-parse", BASE + "^{tree}"], text=True).strip() == BASE_TREE
         and subprocess.check_output(["git", "rev-parse", CANDIDATE + "^{tree}"], text=True).strip() == CANDIDATE_TREE
         and os.environ["GITHUB_SHA"] == research
         and args.head == CANDIDATE, "wrong exact source ancestry or original candidate tree")
    precision = json.loads(args.precision_receipt.read_bytes())
    need(precision["schema"] == 1 and precision["method"] == "research-precision-200us"
         and precision["precision_window_ns"] == 200000 and precision["source"] == precision_client.PINS
         and precision["binary_sha256"] == digest(originals["client"])
         and precision["binary_bytes"] == originals["client"].stat().st_size
         and precision["due_order_and_accounting_unchanged"] is True
         and precision["go_version"] == "go1.26.12"
         and precision["go_test_exit"] == 0 and precision["test_log_sha256"] == digest(output/"precision-client-tests.log"),
         "wrong exact precision generator receipt")
    records = {key: json.loads((output / f"{key}-native.json").read_text()) for key in FANG_ROW_PINS}
    for key, (family, revision, revision_tree, expected_fixture) in FANG_ROW_PINS.items():
        record = records[key]
        strict = output / "strict" / key
        need(record["schema"] == "strict-preboxed-native-1" and record["revision"] == revision
             and record["tree"] == revision_tree and record["role"] == family
             and record["fixture_sha256"] == expected_fixture
             and record["native_sha256"] == record["verdict_sha256"] == digest(originals[key])
             and record["native_bytes"] == originals[key].stat().st_size
             and record["no_fallback"] is True and record["byte_equal"] is True
             and record["declared_axiom_ledger"] is False and record["fixture_root_to_verdict_bound"] is True
             and record["full_fang_source_proof_bound"] is True
             and record["full_pinned_std_logic_compiler_bound"] is True
             and record["strict_graph_controls"] == list(strict_graph.CONTROL_NAMES)
             and record["compiler_sha256"] == RATTLE_COMPILER_SHA256
             and digest(strict / "source.json") == record["manifest_sha256"]
             and digest(strict / "graph.json") == record["exact_graph_report_sha256"]
             and digest(strict / "projection.json") == record["projection_sha256"]
             and digest(strict / "image.json") == record["image_receipt_sha256"]
             and digest(strict / "verdict.elf") == digest(strict / "published.elf") == records[key]["native_sha256"],
             "strict source/graph/native receipt or proved fixture binding mismatch")
    need(len({r["build_rule_sha256"] for r in records.values()}) == 1,
         "fixture proof build rules are not identical")
    rust = axum_receipt.verify(output, originals["axum"])
    original_identity = run.binary_identity(originals)
    need(original_identity == PRIOR_BINARIES, "fresh strict/stock builds differ from exact prior binary bytes")
    # Fresh strict proof receipts plus physical prior binary identities
    # must both hold; no substitute build after a failed equality check.
    meta = run.metadata(cpus, originals, output)
    meta["go_max_procs"] = len(placement["client"])
    meta["binaries"] = run.binary_identity(originals)
    meta["research_commit"] = research
    meta["revisions"] = {"base": BASE, "owned": CANDIDATE, "axum-stock-source": CANDIDATE}
    meta["base_tree"] = BASE_TREE
    meta["candidate_tree"] = CANDIDATE_TREE
    need(meta["fang_commit"] == research and isinstance(meta["run_id"], str) and meta["run_id"].isdigit()
         and meta["run_id"] not in (PRIOR_RUN, "51879508036", "51850614908") and meta["run_attempt"] == "1"
         and meta["rattle_commit"] == "3237c1496bb7566637d2bacf51c67d8c984d4e56"
         and meta["bazel_version"] == "bazel 9.3.1", "requires a fresh exact hosted run")
    meta["prior_evidence"] = {"research_commit": PRIOR_RESEARCH, "run_id": PRIOR_RUN,
                             "artifact_id": PRIOR_ARTIFACT, "artifact_sha256": PRIOR_ARTIFACT_SHA256,
                             "scope": "separate 128-client 1k/4k cohort; not pooled with this 512-client ladder"}
    meta["harness_sha256"] = {name: digest(path) for name, path in (
        ("run.py", HERE.parent / "run.py"), ("measure.py", HERE / "measure.py"),
        ("rss_measure.py", Path(__file__).resolve()), ("rss_observe.py", HERE / "rss_observe.py"),
        ("owned_server.rt", HERE / "owned_server.rt"), ("check_native.py", HERE / "check_native.py"),
        ("strict_graph.py", HERE / "strict_graph.py"), ("strict_build_inputs.py", HERE / "strict_build_inputs.py"),
        ("strict_logic_inventory.json", HERE / "strict_logic_inventory.json"),
        ("axum_receipt.py", HERE / "axum_receipt.py"), ("precision_client.py", HERE / "precision_client.py"))}
    meta["native_receipts"] = records
    meta["axum_receipt"] = rust
    meta["axum_receipt_sha256"] = digest(output/"axum-receipt.json")
    meta["cpu_placement"] = placement
    meta["cpu_topology"] = physical
    meta["actual_taskset_probe_masks"] = masks
    meta["scope"] = "stock legacy timerfd Fang, opt-in #531 FIFO completion Fang, stock Tokio Axum; 512 equal clients, mixed 20ms, fixed 1k/4k/8k/12k/16k/20k"
    meta["host"] = host
    meta["admission_headroom"] = {"server_cpu_share_max_exclusive":SERVER_CPU_LIMIT,
                                 "client_cpu_share_max_exclusive":run.CLIENT_CPU_LIMIT,
                                 "class_late_tail_max_exclusive":run.LATE_TAIL_LIMIT,
                                 "class_blocked_tail_max_exclusive":BLOCKED_TAIL_LIMIT,
                                 "offered_rate_ratio_min":run.RATE_MET,"tcp_counter_delta_required":0,
                                 "outer_client_timeout_seconds":CLIENT_TIMEOUT}
    meta["client_cpu_scopes"] = {"all": "paced schedule raw CPU including fixed precision wait"}
    meta["precision_receipt_sha256"] = digest(args.precision_receipt)
    meta["precision_method"] = precision
    meta["default_h1_gate"]="separate-not-measured-here"
    meta["cpu_scope"] = "two logical CPUs per side without cross-side physical core sharing; actual topology retained; not four necessarily distinct physical cores"
    meta["rss_scope"] = "primary timed whole server process VmHWM after exact readiness/warmup/measurement; separate diagnostic smaps/RSS maps only; excludes client/kernel, not ownership or allocator attribution"
    report = {"schema": 2, "status": "incomplete", "metadata": meta,
              "design": {"cells": CELLS, "arms": ARMS, "square": SQUARE,
                         "repetitions": REPETITIONS, "batch": BATCH,
                         "expected_samples": EXPECTED_SAMPLES, "expected_qualification": QUAL_SAMPLES,
                         "expected_memory_diagnostics": DIAG_SAMPLES,
                         "same_clients_all_rates": CLIENTS, "minimum_scheduled_seconds": MIN_SECONDS,
                         "minimum_sample_requests": MIN_REQUESTS},
              "samples": [], "comparisons": {}, "memory_diagnostics": []}

    def publish():
        (output / "comparison-results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        lines = ["## #531 fixed-rate 512-client RSS load ladder (research only)", "",
                 f"Base {BASE}; owned {CANDIDATE}; status: {report['status']}.",
                 "Same 512 clients for ALL fixed offered 1k/4k/8k/12k/16k/20k RPS, exact alternating immediate/20ms, batch 16.",
                 "Every rate attempted in all three duplicate-arm qualifications. Only prequalified whole rates enter six complete balanced comparison blocks; all refusals retained, no adaptive rates, posthoc filtering or retries.",
                 "Prior 128-client results stay separate; no interpolation or extrapolation.",
                 "No ranking or intervals for any rate refused by qualification or any later arm.",
                 "Primary timed peak RSS, CPU and class tails use the old uninstrumented driver. Separate active-client-window smaps diagnostics are not timing evidence.",
                 "Both Fang O3 binaries have exact source/graph/native no-fallback and zero declared-axiom receipts. Axum is stock locked release, not Rattle proof.",
                 "No measured internal held/queued ownership, no universal allocation explanation, database, capacity/default H1 or merge clearance."]
        for cell, item in report["comparisons"].items():
            lines.append(f"- {cell}: {item['status']} ({item['samples']} samples)")
        lines.append(f"- Separate memory diagnostics: {len(report['memory_diagnostics'])}/{DIAG_SAMPLES} attempted.")
        (output / "summary.md").write_text("\n".join(lines) + "\n")

    publish()
    qual_dir=output/"qualification"
    qual_dir.mkdir()
    qualification={"schema":1,"status":"incomplete","research_commit":research,"head":args.head,
                   "base":BASE,"precision_receipt_sha256":meta["precision_receipt_sha256"],
                   "cpu_placement":placement,"expected_samples":QUAL_SAMPLES,"rows":[]}
    def publish_qualification():
        path=qual_dir/"qualification.json"
        path.write_text(json.dumps(qualification,indent=2,allow_nan=False)+"\n")
    publish_qualification()
    for rep,cells,order in qualification_plan():
        fresh=bin_dir/f"qualification-{rep}"
        fresh.mkdir()
        binaries={"client":originals["client"]}
        for arm in QUAL_ARMS:
            binaries[arm]=fresh/arm
            origin=originals[system(arm)]
            shutil.copy2(origin,binaries[arm])
            need(digest(binaries[arm])==original_identity[system(arm)]["sha256"]
                 and not binaries[arm].samefile(origin),"qualification copy differs or aliases")
        need(len({(binaries[a].stat().st_dev,binaries[a].stat().st_ino) for a in QUAL_ARMS}) == len(QUAL_ARMS),
             "qualification exact physical copies alias")
        for cell in cells:
            for arm in order:
                row=collect("qualification",rep,arm,cell,binaries,qual_dir,env,placement)
                need(row["binary_identity"]=={"server":original_identity[system(arm)],"client":original_identity["client"]},
                     "qualification row detached from exact originals")
                qualification["rows"].append(row)
                publish_qualification()
                print("qualification",cell[0],rep,arm,"eligible" if eligible(row) else "refused",flush=True)
        for arm in QUAL_ARMS:
            need(digest(binaries[arm])==original_identity[system(arm)]["sha256"],"qualification executable changed")
        need(run.binary_identity(originals)==original_identity and sorted(os.sched_getaffinity(0))==cpus,
             "qualification original image or supervisor CPU placement changed")
    qualified=qualification_results(qualification["rows"])
    qualification["by_cell"]=qualified
    qualification["diagnostic_refusal_counts_not_ranking"]=qualification_diagnostics(qualification["rows"])
    qualification["status"]="all-rates-eligible" if all(qualified.values()) else "one-or-more-rates-refused-raw-retained"
    publish_qualification()
    meta["qualification_sha256"]=digest(qual_dir/"qualification.json")
    meta["qualification_status"]=qualification["status"]
    meta["qualification_by_cell"]=qualified
    meta["qualification_diagnostic_refusal_counts_not_ranking"]=qualification["diagnostic_refusal_counts_not_ranking"]
    # The prospective fixed qualification gate admits or refuses each
    # whole rate. Every qualification row is retained. No later arm may
    # rescue a refused rate; admission is not a posthoc sample filter.
    admitted = {name for name,ok in qualified.items() if ok}
    report["design"]["comparison_admitted_cells"] = [c[0] for c in CELLS if c[0] in admitted]
    report["design"]["expected_admitted_samples"] = len(admitted)*REPETITIONS*len(ARMS)
    publish()

    for rep, cells, order in plan_blocks():
        fresh=bin_dir/f"copies-{rep}"
        fresh.mkdir()
        binaries={"client":originals["client"]}
        for arm in ARMS:
            binaries[arm]=fresh/arm
            origin=originals[system(arm)]
            shutil.copy2(origin,binaries[arm])
            need(digest(origin)==digest(binaries[arm])==original_identity[system(arm)]["sha256"]
                 and not binaries[arm].samefile(origin),"A/A binary copy changed or aliased")
        need(len({(binaries[a].stat().st_dev, binaries[a].stat().st_ino) for a in ARMS}) == len(ARMS),
             "physical binary copies are not distinct")
        for cell in cells:
            if cell[0] not in admitted:
                continue
            for arm in order:
                record=collect("comparison",rep,arm,cell,binaries,output,env,placement)
                need(record["binary_identity"]=={"server":original_identity[system(arm)],"client":original_identity["client"]},
                     "sample record is detached from exact originals")
                report["samples"].append(record)
                publish()
                print(cell[0],rep,arm,"eligible" if eligible(record) else "refused",flush=True)
        for arm in ARMS:
            need(digest(binaries[arm])==original_identity[system(arm)]["sha256"],
                 "sample executable changed during repetition")
        need(run.binary_identity(originals)==original_identity and sorted(os.sched_getaffinity(0))==cpus,
             "original executable or supervisor CPU placement changed")
    expected_order = [("comparison", rep, cell[0], arm) for rep,cells,order in plan_blocks()
                      for cell in cells if cell[0] in admitted for arm in order]
    actual_order = [(r["phase"],r["row"]["repetition"],r["cell"],r["row"]["framework"])
                    for r in report["samples"]]
    need(actual_order==expected_order,"unexpected run order or roster")
    report["comparisons"] = analyze(report["samples"], qualified)
    report["status"] = "timed-raw-complete-memory-diagnostics-pending"
    publish()
    # Separate diagnostic run for every predeclared cell and arm, regardless
    # of qualification. It cannot change any timed row or rescue a rate.
    diag_dir = output/"memory-diagnostics"
    diag_dir.mkdir()
    fresh = bin_dir/"memory-copies"
    fresh.mkdir()
    diag_bins = {"client": originals["client"]}
    for arm in ARMS:
        diag_bins[arm] = fresh/arm
        shutil.copy2(originals[system(arm)], diag_bins[arm])
        need(run.binary_identity({"server":diag_bins[arm]})["server"] == original_identity[system(arm)],
             "diagnostic executable differs")
    need(len({(diag_bins[a].stat().st_dev,diag_bins[a].stat().st_ino) for a in ARMS}) == len(ARMS)
         and all(not diag_bins[a].samefile(originals[system(a)]) for a in ARMS), "diagnostic physical copies alias")
    for cell_index, cell in enumerate(CELLS):
        order = tuple(ARMS[i] for i in SQUARE[cell_index])
        for arm in order:
            record = rss_observe.diagnostic(cell,arm,diag_bins,diag_dir,env,placement,
                                            diagnostic_for(cell,placement,arm), class_partition, measured_class_load)
            need(record["binary_identity"] == {"server":original_identity[system(arm)],"client":original_identity["client"]},
                 "memory diagnostic detached from original")
            report["memory_diagnostics"].append(record)
            publish()
    need(len(report["memory_diagnostics"]) == DIAG_SAMPLES
         and run.binary_identity(originals) == original_identity
         and all(run.binary_identity({"server":diag_bins[a]})["server"]==original_identity[system(a)] for a in ARMS),
         "wrong exact diagnostic roster or changed physical image")
    need(host == rss_observe.host_identity(), "actual host topology/quota changed")
    passed = (len(report["samples"]) == report["design"]["expected_admitted_samples"] == report["design"]["expected_samples"]
              and set(report["comparisons"]) == CELL_NAMES
              and all(row["status"] == "measured-review-required" for row in report["comparisons"].values())
              and all(row["status"] == "observed-not-timing" for row in report["memory_diagnostics"]))
    report["status"] = "complete-review-required" if passed else "complete-raw-with-refused-rates-or-diagnostics"
    publish()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
