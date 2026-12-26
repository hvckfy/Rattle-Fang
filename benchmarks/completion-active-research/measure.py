#!/usr/bin/env python3
"""CI-only #553 active-notified same-owned completion research."""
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
import native_mutants
import precision_client

BASE = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE_TREE = "f816f5654525a1aa260813c51e697e481501ec19"
CANDIDATE_TREE = "beb8e6c689dc6b6952364c984cabf88bfd717794"
CANDIDATE = "d5c1ddb13abfe82544e6cc8a8f81ae0ee14e57c3"
V1 = "c51722d36006c93bfb21f270c22fe8612fdcbdb8"
V1_TREE = "a491f0ec87729f261146cc47556de03267171556"
V2 = "d2dd4c8443c7eadf559f0ba333c0347fb4b35db6"
V2_TREE = "3a6107035049034068b38307a2596a26b7ce15a0"
NATIVE_INVENTORY = "b4368ea8d91a1e7372d1e4f3eaf97808ac9f1b02e1548814e3090031c4d202ec"
NEW_FAULTS = (
    "fang::pool::completion::tests::actual_active_completion_cancelled_before_read_parks_and_keeps_real_notification",
    "fang::pool::completion::tests::actual_active_completion_declines_old_peer_reports_nonce_and_terminal_turn",
    "fang::pool::completion::tests::actual_active_completion_failure_retires_before_last_charge_disposal",
    "fang::pool::completion::tests::actual_active_completion_peer_report_stop_cancel_deadline_and_half_close",
    "fang::pool::completion::tests::actual_active_completion_postdrain_old_data_is_stale_and_producer_retains_charge",
    "fang::pool::completion::tests::actual_active_completion_postdrain_prearm_refusals_retire_and_keep_last_charge",
    "fang::pool::completion::tests::actual_active_completion_reuses_turns_without_source_ops_and_rearms_peer",
    "fang::pool::completion::tests::actual_active_completion_transfers_exact_nonce_and_retains_cancelled_owner",
    "fang::pool::completion::tests::actual_active_completion_uncertain_read_and_peer_mod_failure_are_terminal",
    "fang::pool::completion::tests::actual_active_completion_untouched_ready_busy_empty_and_full_wakes_park",
    "fang::pool::completion::tests::actual_completion_ring_error_never_acknowledges_publication",
    "fang::readiness::completion_wake_requires_real_ack_and_single_counter",
)
PRIOR_FOCUSED_RESEARCH = "cc40a090686bf7044ffb5e77def4b9118c72c7c7"
PRIOR_FOCUSED_RUN = "51913047345"
PRIOR_FOCUSED_ARTIFACT = "17900863509"
PRIOR_PREBOXED_RUN = "51923252068"
PRIOR_PREBOXED_ARTIFACT = "17904185752"
OWNED_FIXTURE_SHA = "330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568"
ARMS = ("base-1", "head-1", "base-2", "head-2")
SQUARE = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
# Same actual owned API in both revisions; no direct/bypass, ordinary
# listener or saturation comparison in this focused research.
OWNED_ZERO = (("owned-zero", "owned", "mixed", 0, 2000, 128, 16384),)
OWNED_DELAYED = (
    ("owned-20-low", "owned", "mixed", 20, 1000, 128, 16384),
    ("owned-20-high", "owned", "mixed", 20, 4000, 128, 16384),
)
PHASES = (("owned-immediate", OWNED_ZERO), ("owned-delayed", OWNED_DELAYED))
CELLS = OWNED_ZERO + OWNED_DELAYED
QUAL_REPETITIONS = 2
QUAL_ARMS = ("base-1", "base-2")
CELL_PHASE = {cell[0]: phase for phase, cells in PHASES for cell in cells}
PRIOR_RESEARCH = "3b9afca9d86b14ebe96f9b01e00bcd925483bac3"
PRIOR_RUN = "51890347677"
PRIOR_ARTIFACT = "17893715553"
REPETITIONS = 8
BATCH = 16
T95_DF7 = 2.365
# No adaptive offered rate or retry. A separate complete default HTTP/1
# gate and remaining official #531 acceptance are still required.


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


def diagnostic_for(cell, placement):
    label, family, workload, delay, rate, clients, requests = cell
    need(cell in CELLS and type(rate) is int and rate > 0, "wrong or unpaced exact cell")
    return dict(variant=label, workers=64, deferred=family == "owned", mixed=family == "owned",
                wait_ms=delay, cpus=placement, requests=requests, batch=BATCH, stagger_ms=0,
                trace=False, extended_tail=True, rate=rate)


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


def validate_sample(row, output, cell, placement):
    label, family, workload, delay, rate, clients, requests = cell
    need(row["diagnostic"] == diagnostic_for(cell, placement) and row["workload"] == workload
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
        need(m["status"] == "passed" and m["successes"] == m["expected_requests"] == count == len(lat)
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
        if workload == "mixed":
            fast, waiting = raw.get("fast_latency_ns", []), raw.get("wait_latency_ns", [])
            need(len(fast) == (1 if phase == "readiness" else count // 2)
                 and len(waiting) == (0 if phase == "readiness" else count // 2)
                 and sorted(fast + waiting) == sorted(lat), "wrong mixed class populations or partition")
            classes["fast"] = tails(fast)
            if waiting:
                classes["waiting"] = tails(waiting)
                need(classes["waiting"]["min_ms"] >= delay - 1, "delayed response returned too early")
        else:
            need("fast_latency_ns" not in raw and "wait_latency_ns" not in raw, "unexpected mixed control")
            classes["fast"] = classes["all"]
    load = fixed_load(raw, m, rate, requests, len(placement["client"]))
    cpu = m["server_cpu_window"]
    rss = row["server_peak_rss_bytes"]
    switches = m["server_context_switches"]
    need(type(cpu["delta_ticks"]) is int and cpu["delta_ticks"] > 0
         and type(cpu["ticks_per_second"]) is int and cpu["ticks_per_second"] > 0,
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
    flags = list(load["client_limits"]) + (["tcp-noise"] if any(delta.values()) else [])
    rate_failed = load["rate_met"] is not True
    return {"classes": classes, "metrics": metrics, "tcp_deltas": delta,
            "requests_ge_100ms": m["requests_ge_100ms"], "requests_ge_1s": m["requests_ge_1s"],
            "eligible_for_latency_comparison": not rate_failed and not flags,
            "rate_met": load["rate_met"], "client_limits": load["client_limits"],
            "flags": flags, "client_cpu_share": load["client_cpu_share"]}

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
    need(all(r["cell"] in CELL_PHASE for r in samples), "unexpected cell")
    comparisons = {}
    for cell, family, workload, delay, rate, clients, requests in CELLS:
        rows = [r for r in samples if r["cell"] == cell]
        by_key = {(r["row"]["repetition"], r["row"]["framework"]): r for r in rows}
        expected = {(r, arm) for r in range(1, REPETITIONS + 1) for arm in ARMS}
        if (len(rows) != len(expected) or set(by_key) != expected
                or any("validated" not in r or r.get("phase") != CELL_PHASE[cell] for r in rows)):
            comparisons[cell] = {"status": "incomplete-or-wire-error", "samples": len(rows)}
            continue
        compatible = all(r["validated"].get("eligible_for_latency_comparison") is True
                         and r["validated"].get("rate_met") is True
                         and r["validated"].get("flags") == [] for r in rows)
        absolute = {arm: {k: statistics.median(
            r["validated"]["metrics"][k] for r in rows if r["row"]["framework"] == arm)
            for k in rows[0]["validated"]["metrics"]} for arm in ARMS}
        result = {"status": "measured-review-required" if compatible else "generator-limited-rate-missed-or-tcp-noise",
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


def qualification_plan():
    for rep in range(1, QUAL_REPETITIONS + 1):
        rotation = (rep - 1) % len(CELLS)
        order = QUAL_ARMS if rep % 2 else tuple(reversed(QUAL_ARMS))
        yield rep, CELLS[rotation:] + CELLS[:rotation], order


def eligible(record):
    v = record.get("validated", {})
    return v.get("eligible_for_latency_comparison") is True and v.get("rate_met") is True and v.get("flags") == []


def qualification_complete(rows):
    expected = [(rep, cell[0], arm) for rep,cells,order in qualification_plan() for cell in cells for arm in order]
    actual = [(r.get("row",{}).get("repetition"),r.get("cell"),r.get("row",{}).get("framework")) for r in rows]
    return (actual == expected and len(rows) == 12 and all(r.get("phase")=="qualification" and eligible(r) for r in rows))


def collect(phase, rep, arm, cell, binaries, output, env, placement):
    label, family, workload, delay, rate, clients, requests = cell
    diagnostic = diagnostic_for(cell, placement)
    started = time.monotonic()
    row = run.sample(arm, workload, clients, "keep-alive", rep, binaries, output, env, diagnostic)
    record = {"phase":phase, "cell":label, "row":row,
              "started_seconds":started,"finished_seconds":time.monotonic()}
    try:
        need(row["executable_bytes"] == binaries[arm].stat().st_size
             and row["framework"] == arm and row["repetition"] == rep, "wrong executable size or run arm")
        record["validated"] = validate_sample(row, output, cell, placement)
    except (OSError,ValueError,KeyError,TypeError) as error:
        record["invalid_reason"] = str(error)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--proof-receipt", type=Path, required=True)
    parser.add_argument("--mutant-receipt", type=Path, required=True)
    parser.add_argument("--precision-receipt", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cpus = sorted(os.sched_getaffinity(0))
    need(len(cpus) == 4, "research design requires exactly four visible logical CPUs")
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
    need(all(physical[a] != physical[b] for a in placement["server"] for b in placement["client"]),
         "requested 2+2 split shares a physical core")
    env = dict(os.environ, GOMAXPROCS="2")
    bin_dir = args.bin_dir.resolve()
    originals = {"owned-"+arm:bin_dir/("owned-"+arm) for arm in ("base","head")}
    originals["client"] = bin_dir / "client"
    research = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    need(subprocess.check_output(["git", "rev-parse", "HEAD^"], text=True).strip() == args.head == CANDIDATE
         and subprocess.check_output(["git", "rev-parse", "HEAD^^"], text=True).strip() == V2
         and subprocess.check_output(["git", "rev-parse", "HEAD^^^"], text=True).strip() == V1
         and subprocess.check_output(["git", "rev-parse", "HEAD^^^^"], text=True).strip() == BASE
         and subprocess.check_output(["git", "rev-parse", V2 + "^{tree}"], text=True).strip() == V2_TREE
         and subprocess.check_output(["git", "rev-parse", V1 + "^{tree}"], text=True).strip() == V1_TREE
         and subprocess.check_output(["git", "rev-parse", BASE + "^{tree}"], text=True).strip() == BASE_TREE
         and subprocess.check_output(["git", "rev-parse", args.head + "^{tree}"], text=True).strip() == CANDIDATE_TREE,
         "wrong exact source ancestry or candidate tree")
    need(len(args.head) == 40 and all(c in "0123456789abcdef" for c in args.head)
         and args.head != BASE, "invalid active-notified variant identity")
    proof_dir=args.proof_receipt.resolve().parent
    phase_path = proof_dir / "focused-phase.json"
    phase_receipt = json.loads(phase_path.read_text())
    need(phase_receipt == {"schema":1,"status":"complete","phase":"proof-native-complete","exit_code":0,
                           "research_commit":research,"head":args.head,"base":BASE},
         "focused proof/native gate did not finish")
    proof = json.loads(args.proof_receipt.read_text())
    need(proof["status"] == "focused-positive-proof-native-ready-not-merge"
         and proof["head"] == args.head and proof["base"] == BASE
         and proof["tree"] == CANDIDATE_TREE and proof["native_test_count"] == 320
         and proof["required_new_faults"] == list(NEW_FAULTS)
         and proof["baseline_native"]["native_inventory_sha256"] == NATIVE_INVENTORY
         and proof["full_mutations_required_before_merge"] is True
         and proof["candidate_graph_sha256"] == digest(proof_dir / "candidate-graph.json")
         and proof["synthetic_envelope_sha256"] == digest(proof_dir / "synthetic-envelope.json")
         and proof["synthetic_rejection_controls"] == 67
         and proof["baseline_native"]["native_test_count"] == 320
         and proof["baseline_native"]["native_roster"]["test_count"] == 320
         and proof["baseline_native"]["native_roster"]["inventory_sha256"] == NATIVE_INVENTORY
         and proof["exchange"]["test_exit"] == proof["exchange"]["native_exit"] == 0,
         "missing focused strict candidate proof/native receipt")
    mutation = native_mutants.decode(args.mutant_receipt.read_bytes())
    context = native_mutants.context()
    variants = native_mutants.manifest(native_mutants.static_roster())
    need(set(mutation)=={"schema",*context,"status","native_roster_sha256","mutant_count","shard_sizes","rows","positive_receipt_sha256"}
         and mutation["schema"]==1 and all(mutation[k]==v for k,v in context.items())
         and mutation["status"]=="all-22-actual-native-mutants-refused"
         and mutation["native_roster_sha256"]==NATIVE_INVENTORY and mutation["mutant_count"]==22
         and mutation["shard_sizes"]==[6,6,5,5] and len(mutation["rows"])==22
         and mutation["positive_receipt_sha256"]==digest(args.proof_receipt),
         "missing complete actual native mutant aggregate")
    for row,item in zip(mutation["rows"],variants):
        need(row["id"]==item["id"] and row["shard"]==item["shard"] and row["mutant"]==item["commit"]
             and row["tree"]==item["tree"] and row["required_failures"]==item["required_native_failures"]
             and set(item["required_native_failures"])<=set(row["actual_failures"])
             and all(native_mutants.HEX64.fullmatch(row[k]) for k in
                     ("receipt_sha256","native_log_sha256","strict_graph_sha256","verdict_sha256")),
             "missing exact actual native mutant refusal")
    precision = native_mutants.decode(args.precision_receipt.read_bytes())
    need(precision["schema"]==1 and precision["method"]=="research-precision-200us"
         and precision["precision_window_ns"]==200000 and precision["source"]==precision_client.PINS
         and precision["binary_sha256"]==digest(originals["client"])
         and precision["binary_bytes"]==originals["client"].stat().st_size
         and precision["due_order_and_accounting_unchanged"] is True
         and precision["go_test_exit"]==0 and precision["test_log_sha256"]==digest(output/"precision-client-tests.log"),
         "wrong exact precision generator receipt")
    records = {key: json.loads((output / f"{key}-native.json").read_text())
               for key in originals if key != "client"}
    for family, expected_fixture in (("owned", OWNED_FIXTURE_SHA),):
        for arm, revision, revision_tree in (("base", BASE, BASE_TREE), ("head", args.head, CANDIDATE_TREE)):
            key = family + "-" + arm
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
                 "strict source/graph/native receipt or identical fixture proof binding mismatch")
    need(len({r["build_rule_sha256"] for r in records.values()}) == 1,
         "fixture proof build rules are not identical")
    meta = run.metadata(cpus, originals, output)
    meta["go_max_procs"] = len(placement["client"])
    meta["binaries"] = run.binary_identity(originals)
    meta["research_commit"] = research
    meta["revisions"] = {"base": BASE, "head": args.head}
    meta["candidate_tree"] = CANDIDATE_TREE
    need(meta["fang_commit"] == research and isinstance(meta["run_id"], str) and meta["run_id"].isdigit()
         and meta["run_id"] not in (PRIOR_RUN, PRIOR_FOCUSED_RUN, PRIOR_PREBOXED_RUN) and meta["run_attempt"] == "1"
         and meta["rattle_commit"] == "3237c1496bb7566637d2bacf51c67d8c984d4e56"
         and meta["bazel_version"] == "bazel 9.3.1", "requires a fresh exact hosted run")
    meta["prior_evidence"] = {"research_commit": PRIOR_RESEARCH, "run_id": PRIOR_RUN,
                             "artifact_id": PRIOR_ARTIFACT, "status": "incomplete-or-generator-limited"}
    meta["prior_focused_run"] = {"research_commit": PRIOR_FOCUSED_RESEARCH, "run_id": PRIOR_FOCUSED_RUN,
                                 "artifact_id": PRIOR_FOCUSED_ARTIFACT,
                                 "status": "incomplete-or-generator-limited-no-proven-clone-benefit"}
    meta["prior_preboxed_run"]={"run_id":PRIOR_PREBOXED_RUN,"artifact_id":PRIOR_PREBOXED_ARTIFACT,
                                "status":"generator-limited-no-proven-preboxed-benefit"}
    meta["harness_sha256"] = {name: digest(path) for name, path in (
        ("run.py", HERE.parent / "run.py"), ("measure.py", Path(__file__).resolve()),
        ("owned_server.rt", HERE / "owned_server.rt"), ("check_native.py", HERE / "check_native.py"),
        ("check_proof_receipt.py", HERE / "check_proof_receipt.py"),
        ("check_research_envelope.py", HERE / "check_research_envelope.py"),
        ("strict_graph.py", HERE / "strict_graph.py"), ("strict_build_inputs.py", HERE / "strict_build_inputs.py"),
        ("strict_logic_inventory.json", HERE / "strict_logic_inventory.json"),
        ("native_mutants.py", HERE / "native_mutants.py"), ("native-mutants.json", HERE / "native-mutants.json"),
        ("precision_client.py", HERE / "precision_client.py"))}
    meta["focused_proof_receipt_sha256"] = digest(args.proof_receipt)
    meta["focused_phase_receipt_sha256"] = digest(phase_path)
    meta["native_receipts"] = records
    meta["cpu_placement"] = placement
    meta["cpu_topology"] = physical
    meta["scope"] = "same owned API: synchronous mixed zero delay at fixed 2k; 20ms FIFO at fixed 1k/4k"
    meta["client_cpu_scopes"] = {"owned":"paced schedule raw CPU including fixed precision wait"}
    meta["actual_mutants_receipt_sha256"]=digest(args.mutant_receipt)
    meta["precision_receipt_sha256"]=digest(args.precision_receipt)
    meta["precision_method"]=precision
    meta["default_h1_gate"]="separate-not-measured-here"
    report = {"schema": 1, "status": "incomplete", "metadata": meta,
              "design": {"cells": CELLS, "phases": PHASES, "arms": ARMS, "square": SQUARE,
                         "repetitions": REPETITIONS, "batch": BATCH,
                         "expected_samples": len(CELLS) * REPETITIONS * len(ARMS)},
              "samples": [], "comparisons": {}}

    def publish():
        (output / "active-notified-results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        lines = ["## #553 active-notified completion focused research", "",
                 f"Base {BASE}; head {args.head}; status: {report['status']}.",
                 "Same owned API and identical fixture: synchronous zero at 2000 RPS, 20ms FIFO at 1000/4000 RPS.",
                 "Fixed precision research client: original due/raw accounting and eligibility thresholds; compare only within this method.",
                 "Independent same-host old A/A eligibility qualification precedes every candidate sample; no retry or adapted rate.",
                 "A/A and A/B within each cell. No direct/bypass, saturation, ordinary default H1 or universal claim.",
                 "Strict native320, fresh exchange, all 22 actual compiled native mutants and both full source/graph-bound O3 binaries precede sampling.",
                 "Exact graph corrupt controls for each arm: 68. Remaining official #531 gates and separate default H1 comparison still required."]
        for cell, item in report["comparisons"].items():
            lines.append(f"- {CELL_PHASE[cell]} / {cell}: {item['status']} ({item['samples']} samples)")
        (output / "summary.md").write_text("\n".join(lines) + "\n")

    publish()
    qual_dir=output/"qualification"
    qual_dir.mkdir()
    qualification={"schema":1,"status":"incomplete","research_commit":research,"head":args.head,
                   "base":BASE,"precision_receipt_sha256":meta["precision_receipt_sha256"],
                   "cpu_placement":placement,"expected_samples":12,"rows":[]}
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
            shutil.copy2(originals["owned-base"],binaries[arm])
            need(digest(binaries[arm])==digest(originals["owned-base"]),"qualification A/A copy differs")
        for cell in cells:
            for arm in order:
                row=collect("qualification",rep,arm,cell,binaries,qual_dir,env,placement)
                qualification["rows"].append(row)
                publish_qualification()
                print("qualification",cell[0],rep,arm,"eligible" if eligible(row) else "refused",flush=True)
        for arm in QUAL_ARMS:
            need(digest(binaries[arm])==digest(originals["owned-base"]),"qualification executable changed")
    qualified=qualification_complete(qualification["rows"])
    qualification["status"]="all-12-eligible" if qualified else "refused-no-candidate-samples"
    publish_qualification()
    meta["qualification_sha256"]=digest(qual_dir/"qualification.json")
    meta["qualification_status"]=qualification["status"]
    if not qualified:
        report["status"]="prequalification-refused"
        publish()
        return 1

    for phase, rep, cells, order in plan_blocks():
        fresh=bin_dir/f"copies-{phase}-{rep}"
        fresh.mkdir()
        binaries={"client":originals["client"]}
        for arm in ARMS:
            binaries[arm]=fresh/arm
            origin=originals["owned-"+arm.partition("-")[0]]
            shutil.copy2(origin,binaries[arm])
            need(digest(origin)==digest(binaries[arm]),"A/A binary copy changed")
        for cell in cells:
            for arm in order:
                record=collect(phase,rep,arm,cell,binaries,output,env,placement)
                report["samples"].append(record)
                publish()
                print(phase,cell[0],rep,arm,"valid" if "validated" in record else "invalid",flush=True)
        for arm in ARMS:
            need(digest(binaries[arm])==digest(originals["owned-"+arm.partition("-")[0]]),
                 "sample executable changed during repetition")
    expected_order = [(phase, rep, cell[0], arm) for phase, rep, cells, order in plan_blocks()
                      for cell in cells for arm in order]
    actual_order = [(r["phase"], r["row"]["repetition"], r["cell"], r["row"]["framework"])
                    for r in report["samples"]]
    need(actual_order == expected_order, "unexpected run order or roster")
    report["comparisons"] = analyze(report["samples"])
    passed = (len(report["samples"]) == report["design"]["expected_samples"]
              and set(report["comparisons"]) == set(CELL_PHASE)
              and all(row["status"] == "measured-review-required" for row in report["comparisons"].values()))
    report["status"] = "complete-review-required" if passed else "incomplete-or-generator-limited"
    publish()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
