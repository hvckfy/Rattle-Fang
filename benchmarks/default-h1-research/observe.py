#!/usr/bin/env python3
"""Read-only hosted observations and exact raw replay of the unchanged #562 driver."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research as identity
from strict_build_inputs import canonical_json, digest, exact_json, require, write_new

# Controlled output contains real finite floats. Reject duplicate keys,
# nonfinite constants/overflow, but preserve ordinary numeric values.
def report_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate measured JSON member")
            result[key] = value
        return result

    def finite(value):
        number = float(value)
        require(math.isfinite(number), "nonfinite measured number")
        return number

    def forbidden(_):
        raise ValueError("nonfinite measured constant")

    return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=pairs,
                      parse_float=finite, parse_constant=forbidden)


def effective_quota(root, group, logical_cpus):
    require(type(logical_cpus) is int and logical_cpus > 0
            and type(group) is str and group.startswith("/")
            and (group == "/" or all(p not in ("", ".", "..") for p in group.split("/")[1:]))
            and root.is_dir() and not root.is_symlink(),
            "invalid unified CPU quota root, group or affinity")
    # Linux cgroup v2 defines cpu.max only for non-root cgroups. The
    # caller has checked that this is the actual unified mount root, in
    # the host init cgroup namespace, not a subtree projected as "/".
    root_limit = root / "cpu.max"
    try:
        root_limit.lstat()
    except FileNotFoundError:
        pass
    else:
        raise ValueError("unexpected cpu.max at actual cgroup v2 root")
    chain = [{"path": "/", "cpu_max": None, "scope": "v2-root-unlimited"}]
    capacity = float(logical_cpus)
    path = Path(group)
    ancestors = [*reversed(path.parents[:-1]), path] if path != Path("/") else []
    for ancestor in ancestors:
        location = root / str(ancestor).lstrip("/")
        limit_path = location / "cpu.max"
        require(location.is_dir() and not location.is_symlink()
                and limit_path.is_file() and not limit_path.is_symlink(),
                "missing actual non-root cgroup CPU quota metadata")
        limit = limit_path.read_text(encoding="ascii").strip()
        match = re.fullmatch(r"(max|[1-9][0-9]*) ([1-9][0-9]*)", limit)
        require(match is not None, "malformed actual non-root cgroup CPU quota")
        if match[1] != "max":
            capacity = min(capacity, int(match[1]) / int(match[2]))
        chain.append({"path": str(ancestor), "cpu_max": limit, "scope": "v2-non-root"})
    require(math.isfinite(capacity) and capacity > 0, "invalid effective CPU quota")
    return capacity, chain


def host(output):
    cpus = sorted(os.sched_getaffinity(0))
    require(cpus and len(cpus) <= 64, "invalid actual shared affinity")
    sysroot = Path("/sys/devices/system/cpu")
    topology = {str(cpu): {name: (sysroot / f"cpu{cpu}/topology" / name).read_text().strip()
                           for name in ("physical_package_id", "core_id", "thread_siblings_list")}
                for cpu in cpus}
    group = Path("/proc/self/cgroup").read_text()
    groups = [line[3:] for line in group.splitlines() if line.startswith("0::")]
    require(len(groups) == 1 and groups[0].startswith("/") and
            all(p not in ("", ".", "..") for p in groups[0].split("/")[1:] if groups[0] != "/"),
            "missing actual canonical unified control group")
    mount = [line for line in Path("/proc/self/mountinfo").read_text().splitlines()
             if " - cgroup2 " in line and line.split()[4] == "/sys/fs/cgroup"]
    require(len(mount) == 1 and mount[0].split()[3] == "/", "unknown cgroup2 mount root")
    init = os.environ["FANG_RESEARCH_INIT_CGROUP_NS"]
    current = os.readlink("/proc/self/ns/cgroup")
    require(re.fullmatch(r"cgroup:\[[1-9][0-9]*\]", init) is not None
            and init == current, "cannot observe ancestor capacity outside host cgroup namespace")
    capacity, quota = effective_quota(Path("/sys/fs/cgroup"), groups[0], len(cpus))
    models = [line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
              if line.startswith("model name")]
    require(models and len(set(models)) == 1 and capacity > 0, "missing homogeneous processor/capacity identity")
    write_new(output, canonical_json({
        "schema": "fang-562-host-v1", "cpu_model": models[0], "cpu_affinity": cpus,
        "topology": topology, "effective_cpu_capacity": capacity, "cgroup": group,
        "cgroup_mount": mount[0], "quota_chain": quota, "cgroup_ns": current, "init_cgroup_ns": init,
        "runner_image": os.environ.get("ImageVersion"), "uname": platform.uname()._asdict(),
        "open_file_limit": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
        "shared_unpaced": True, "fixed_rate_flags_applicable": False}))


def phase(raw, row, phase_name, expected_count, expected_connections):
    require(set(raw) == {"elapsed_ns", "connections", "latency_ns", "errors"}
            and type(raw["elapsed_ns"]) is int and raw["elapsed_ns"] > 0
            and type(raw["connections"]) is int and raw["connections"] == expected_connections
            and raw["errors"] in (None, [])
            and type(raw["latency_ns"]) is list and len(raw["latency_ns"]) == expected_count
            and all(type(t) is int and t > 0 for t in raw["latency_ns"]),
            "invalid exact unpaced client output, error, count or schedule field")
    ordered = sorted(raw["latency_ns"])
    require(row["status"] == "passed" and row["client_exit_code"] == 0
            and row["successes"] == row["expected_requests"] == expected_count
            and row["errors"] == row["unattempted"] == 0
            and row["connections"] == row["expected_connections"] == expected_connections
            and math.isclose(row["elapsed_seconds"], raw["elapsed_ns"] / 1e9, rel_tol=1e-12)
            and math.isclose(row["requests_per_second"], expected_count * 1e9 / raw["elapsed_ns"], rel_tol=1e-12),
            "saved client phase differs from exact raw data")
    for p in (50, 95, 99):
        quantile = ordered[(len(ordered) * p + 99) // 100 - 1] / 1e6
        require(math.isclose(row["latency_ms"]["p" + str(p)], quantile, rel_tol=1e-12),
                "saved measured percentile differs from exact raw data")
    if phase_name == "measurement":
        require(math.isclose(row["max_latency_ms"], ordered[-1] / 1e6, rel_tol=1e-12)
                and row["requests_ge_100ms"] == sum(t >= 100_000_000 for t in ordered)
                and row["requests_ge_1s"] == sum(t >= 1_000_000_000 for t in ordered),
                "saved measured tail/count differs from raw data")
    return ordered[(len(ordered) * 999 + 999) // 1000 - 1] / 1e6


def record_host(path):
    value = report_json(identity.bounded(path))
    require(value["schema"] == "fang-562-host-v1" and value["shared_unpaced"] is True
            and value["fixed_rate_flags_applicable"] is False, "wrong host receipt")
    return value


def replay(root, output, binary_dir, factor):
    v = identity.expected_variant(factor)
    # This is the pinned existing benchmark implementation; import only
    # after its complete file bytes were verified by the workflow.
    sys.path.insert(0, str(root / "benchmarks"))
    import controlled as c
    report_raw = identity.bounded(output / "controlled-results.json", 128 * 1024 * 1024)
    report = report_json(report_raw)
    comparison = c.recompute(report)
    native = report_json(identity.bounded(output / "focused-proof-receipt.json"))
    source = report_json(identity.bounded(output / "source-receipt.json"))
    run_id, attempt, research = (os.environ[name] for name in
                                 ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA"))
    require(native["schema"] == "fang-562-focused-native-v1"
            and native["status"] == "positive-native-exchange-not-merge"
            and native["factor"] == factor and native["head"] == v["sha"]
            and native["tree"] == v["tree"] and native["base"] == identity.BASE
            and native["native_test_count"] == v["count"] and native["native_roster_sha256"] == v["roster"]
            and native["run_id"] == run_id and native["run_attempt"] == attempt == "1"
            and native["research_commit"] == research,
            "detached exact focused candidate receipt")
    require(source["schema"] == "fang-562-source-v1" and source["factor"] == factor
            and source["head"] == v["sha"] and source["head_tree"] == v["tree"]
            and source["base"] == identity.BASE and source["base_tree"] == identity.BASE_TREE
            and source["candidate_ref"] == v["ref"] and source["native_count"] == v["count"]
            and source["native_roster_sha256"] == v["roster"]
            and source["run_id"] == run_id and source["run_attempt"] == attempt
            and source["research_commit"] == research
            and source["research_tree"] == identity.one(root, "rev-parse", "HEAD^{tree}")
            and identity.one(root, "rev-parse", "HEAD") == research,
            "detached exact run source receipt")
    meta = report["metadata"]
    harness = {"controlled.py": "af44f09ffce49a7abf891fd73f2897261f23d238c4667e18ef617135be1567bb",
               "run.py": "ab8165835d0fb6728afcf841d7543f06950cfadf6416186467cfdf8ec6ee09a9"}
    require(meta["harness"] == harness
            and all(identity.sha(identity.bounded(root / "benchmarks" / path)) == expected
                    for path, expected in harness.items()),
            "detached measured harness or physical source bytes")
    require(set(meta["binaries"]) == {"base-1", "base-2", "head-1", "head-2", "client"},
            "unexpected measured binary inventory")
    host_before, host_after = (record_host(output / (p + ".json")) for p in ("host-before", "host-after"))
    require(host_before == host_after and meta["cpu_affinity"] == host_before["cpu_affinity"]
            and meta["cpu_model"] == host_before["cpu_model"]
            and meta["topology"] == host_before["topology"]
            and meta["go_max_procs"] == len(host_before["cpu_affinity"])
            and meta["runner_image"] == host_before["runner_image"]
            and meta["harness_commit"] == os.environ["GITHUB_SHA"]
            and meta["run_id"] == os.environ["GITHUB_RUN_ID"]
            and meta["run_attempt"] == os.environ["GITHUB_RUN_ATTEMPT"] == "1"
            and meta["revisions"] == {"base": identity.BASE, "head": v["sha"]}
            and meta["rattle_commit"] == identity.PIN and meta["bazel_version"] == "bazel 9.3.1"
            and meta["go_version"].startswith("go version go1.26.12 "),
            "measurement provenance, placement, toolchain or exact pair differs")
    receipts = {}
    for arm, revision, tree in (("base", identity.BASE, identity.BASE_TREE), ("head", v["sha"], v["tree"])):
        directory = output / "strict" / arm
        receipt = exact_json(identity.bounded(directory / "arm.json"))
        layout = exact_json(identity.bounded(directory / "layout" / "receipt.json"))
        original = identity.bounded(binary_dir / revision, 128 * 1024 * 1024)
        actual = digest(original)
        require(receipt["schema"] == "fang-562-strict-arm-v1"
                and layout["schema"] == "fang-562-layout-v1"
                and receipt["revision"] == layout["revision"] == revision
                and receipt["tree"] == tree
                and receipt["binary"] == layout["binary"] == actual
                and receipt["no_fallback"] is True and receipt["declared_axiom_ledger"] is False
                and receipt["byte_equal"] is True
                and meta["binaries"][arm + "-1"] == meta["binaries"][arm + "-2"] == actual,
                "measured arm not the exact proof and layout-bound binary")
        receipts[arm] = receipt["binary"]
    require(meta["binaries"]["client"] == digest(identity.bounded(binary_dir / "client", 128*1024*1024)),
            "measured client changed")
    samples, raw_hashes, flags, p999 = report["samples"], [], [], {}
    counts = {"readiness": 0, "warmup": 0, "measurement": 0, "measured_excluding_lead_in": 0}
    require(len(samples) == 400 and sum(not row["lead_in"] for row in samples) == 384,
            "wrong exact full controlled matrix")
    paths = set()
    for row in samples:
        expected = c.phases(row["clients"])
        log = row["logs"]
        expected_log = ("lead-in" if row["lead_in"] else "controlled") + "-" + "-".join(
            str(row[key]) for key in ("workload", "mode", "clients", "repetition", "framework"))
        require(type(log) is str and log == expected_log
                and re.fullmatch(r"(?:lead-in|controlled)-(?:plaintext|json)-keep-alive-(?:16|256|1024)-[1-9][0-9]*-(?:base|head)-[12]", log)
                and log not in paths, "wrong or duplicate exact sample directory")
        paths.add(log)
        hashes = {}
        for phase_name, (clients, requests, batch) in expected.items():
            raw_path = output / log / (phase_name + ".json")
            raw = identity.bounded(raw_path, 16 * 1024 * 1024)
            count = clients * requests
            connections = clients * math.ceil(requests / batch)
            tail = phase(report_json(raw), row[phase_name], phase_name, count, connections)
            hashes[phase_name] = digest(raw)
            counts[phase_name] += count
            if phase_name == "measurement":
                if not row["lead_in"]:
                    counts["measured_excluding_lead_in"] += count
                    key = (row["workload"], row["clients"], row["repetition"])
                    arm = row["framework"]
                    require(arm not in p999.setdefault(key, {}), "duplicate raw tail arm")
                    p999[key][arm] = tail
                # Do not silently drop any sample for noise; retain the
                # complete run and explicitly refuse its clean interpretation.
                tcp = row[phase_name]["tcp"]
                for name in ("ListenOverflows", "ListenDrops", "TCPSynRetrans", "RetransSegs"):
                    first, last = tcp["before"][name]["value"], tcp["after"][name]["value"]
                    if type(first) is not int or type(last) is not int or first < 0 or last != first:
                        flags.append({"sample": log, "counter": name, "before": first, "after": last})
        raw_hashes.append({"sample": log, "files": hashes})
    require(counts["measured_excluding_lead_in"] == 25_165_824 and len(p999) == 96
            and all(set(block) == set(c.ARMS) for block in p999.values()),
            "incomplete exact raw measured matrix")
    overall = {}
    per_cell = []
    ratios = {}
    for key, block in p999.items():
        logs = {arm: math.log(block[arm]) for arm in c.ARMS}
        ratios[key] = {"head_base": (logs["head-1"] + logs["head-2"] - logs["base-1"] - logs["base-2"]) / 2,
                       "base_copies": logs["base-2"] - logs["base-1"],
                       "head_copies": logs["head-2"] - logs["head-1"]}
    import statistics
    for name in c.CONTRASTS:
        overall[name] = c.estimate([statistics.mean(ratios[(*cell, r)][name] for cell in c.CELLS)
                                   for r in range(1, c.REPETITIONS+1)])
    for cell in c.CELLS:
        per_cell.append({"workload": cell[0], "clients": cell[1],
                         "changes": {name: c.estimate([ratios[(*cell, r)][name]
                                                      for r in range(1, c.REPETITIONS+1)])
                                     for name in c.CONTRASTS},
                         "absolute_ms": {arm: [p999[(*cell, r)][arm] for r in range(1, c.REPETITIONS+1)]
                                         for arm in c.ARMS}})
    result = {"schema": "fang-562-raw-replay-v1", "factor": factor, "base": identity.BASE,
              "head": v["sha"], "research_commit": os.environ["GITHUB_SHA"],
              "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": "1",
              "report_sha256": hashlib.sha256(report_raw).hexdigest(),
              "native_test_count": v["count"], "binary_identities": receipts,
              "raw_counts": counts, "raw_sha256_by_sample": raw_hashes,
              "comparison": comparison, "p99_9": {"overall": overall, "cells": per_cell},
              "tcp_noise_or_missing": flags, "clean_tcp_scope": not flags,
              "identical_images": receipts["base"] == receipts["head"],
              "host": host_before, "no_automatic_merge_clearance": True}
    # Unlike a posthoc sample filter, retain all complete measured data.
    # A nonclean run is reported as such, never silently accepted or retried.
    write_new(output / "raw-replay.json", (json.dumps(result, indent=2, sort_keys=True,
                                                     allow_nan=False) + "\n").encode())
    require(not flags, "complete raw pair contains TCP noise or unavailable counters; not clean evidence")
    print("ALL 400 SAMPLES AND EXACT 384 MEASURED RAW ARRAYS REPLAYED; NO AUTOMATIC CLEARANCE", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("host")
    p.add_argument("--output", type=Path, required=True)
    p = sub.add_parser("replay")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--bin-dir", type=Path, required=True)
    p.add_argument("--factor", choices=tuple(identity.VARIANTS), required=True)
    args = parser.parse_args()
    if args.command == "host":
        host(args.output)
    else:
        replay(args.root, args.output, args.bin_dir, args.factor)


if __name__ == "__main__":
    main()
