#!/usr/bin/env python3
"""Opt-in controlled new-TCP comparison; the keep-alive driver stays unchanged."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time

# The hosted interpreter uses -I. Import only adjacent harness modules.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import controlled
import run


MATRIX = "controlled-new-tcp"
SCHEMA = 1
BACKLOG = 4096
HARNESS = ("controlled_tcp.py", *controlled.HARNESS)
# The branch-only research marker may select this reviewed historical #486 pair, and no other pair.
RESEARCH_PAIR = {"base": "e0b6516add9370b86b97f6d9119b1e9b65da0b25",
                 "head": "7228cd9663c45c91b331385d0a020e9fa07fdcc2"}
RESEARCH_ARTIFACT = "research-pair.json"
METRICS = dict(controlled.METRICS, **{"p99.9_ms": "P99.9"})
TCP_COUNTERS = ("ListenOverflows", "ListenDrops", "TCPSynRetrans", "RetransSegs")


def settings():
    return dict(controlled.settings(), mode="new-tcp", requests_per_connection=1,
                requested_backlog=BACKLOG, extended_tail=True)


def options_of(lead_in):
    return dict(variant="new-tcp-lead-in" if lead_in else MATRIX, requests=controlled.REQUESTS,
                stagger_ms=0, trace=False, requested_backlog=BACKLOG, sampling=False, extended_tail=True)


def phases(clients):
    return {name: (count, requests, 1)
            for name, (count, requests, _) in controlled.phases(clients).items()}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def row_key(row):
    return tuple(row[name] for name in ("framework", "workload", "clients", "repetition", "lead_in"))


def read_research_pair(path):
    """Read an optional, maintainer-reviewed fixed pair on an explicitly labeled research branch."""
    require(not path.is_symlink() and path.is_file(), "research pair must be an ordinary file")
    with path.open("rb") as stream:
        raw = stream.read(4097)
    require(len(raw) <= 4096, "research pair file exceeds 4096 bytes")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate research pair field")
            result[key] = value
        return result

    pair = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(pair, dict) and set(pair) == {"base", "head"}, "research pair requires exactly base and head")
    require(all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) for value in pair.values()),
            "research pair requires full lowercase commit hashes")
    require(pair["base"] != pair["head"], "research pair commits must differ")
    require(pair == RESEARCH_PAIR, "research pair must match the reviewed historical #486 revisions")
    return pair, hashlib.sha256(raw).hexdigest()


def check_calibration(calibration):
    require(calibration["status"] == "passed" and bool(calibration["netns"]), "Send-Q calibration failed")
    limit = calibration["somaxconn"]
    require(type(limit) is int and limit >= BACKLOG, "the host cannot provide Send-Q 4096")
    probes = calibration["probes"]
    require(len(probes) == 2, "wrong Send-Q probe count")
    for probe, size in zip(probes, (64, 256)):
        require(probe["requested"] == probe["expected"] == probe["send_q"] == size
                and type(probe["inode"]) is int and probe["inode"] > 0
                and bool(re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]*", probe["endpoint"])),
                "invalid Send-Q calibration probe")


def check_listener(row, calibration):
    """The real socket was identified before measuring; no queue poll ran inside the phase."""
    listener = row["listener"]
    run.verify_backlog(listener, BACKLOG)
    identity = listener["identity"]["value"]
    require(type(identity["inode"]) is int and identity["inode"] > 0
            and type(identity["recv_q"]) is int and identity["recv_q"] >= 0
            and isinstance(identity["fd"], str) and identity["fd"].isdigit(),
            "listener socket is not associated with a process descriptor")
    require(type(listener["pid"]) is int and listener["pid"] > 0
            and bool(re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]*", listener["endpoint"])),
            "invalid listener process or endpoint")
    require(listener["observer_netns"] == listener["server_netns"] == run.observed(calibration["netns"])
            and listener["sysctls"]["net/core/somaxconn"] == run.observed(calibration["somaxconn"]),
            "listener is outside the calibrated network namespace")
    require(identity["send_q"] == BACKLOG, "observed Send-Q differs from 4096")
    sampling = listener["sampling"]
    require(sampling["samples"] == [] and sampling["truncated"] is False
            and sampling["stop_reason"] == "sampling disabled by condition",
            "listener queue polling contaminated the measurement")
    for name in ("net/ipv4/tcp_max_syn_backlog", "net/ipv4/tcp_syncookies", "net/ipv4/tcp_abort_on_overflow"):
        value = listener["sysctls"][name]
        require(value["status"] == "measured" and type(value["value"]) is int and value["value"] >= 0,
                f"listener policy was not measured: {name}")
    measurement_tcp = row["measurement"]["tcp"]
    require(listener["tcp_before"] == measurement_tcp["before"]
            and listener["tcp_after"] == measurement_tcp["after"],
            "listener TCP observations differ from measurement")
    # These are namespace counters, not per-listener attribution. Drops and retransmissions are evidence, not
    # a reason to discard a successful sample. Require readable monotonic counters rather than treating missing as zero.
    deltas = {}
    for name in TCP_COUNTERS:
        before, after = (measurement_tcp[side][name] for side in ("before", "after"))
        require(before["status"] == after["status"] == "measured"
                and type(before["value"]) is type(after["value"]) is int
                and 0 <= before["value"] <= after["value"], f"invalid TCP counter: {name}")
        deltas[name] = after["value"] - before["value"]
    return deltas


def raw_phase(path, phase, recorded, requests):
    """Derive counts and latency from the unmodified Go client output, not the saved result."""
    data = path.read_bytes()
    raw = json.loads(data)
    elapsed, times = raw["elapsed_ns"], raw["latency_ns"]
    require(type(elapsed) is int and elapsed > 0
            and isinstance(times, list) and len(times) == requests
            and all(type(value) is int and value > 0 for value in times)
            and raw["errors"] == [] and type(raw["connections"]) is int and raw["connections"] == requests,
            f"{phase} raw request counts or latency are invalid")
    times = sorted(times)
    counts = dict(status="passed", client_exit_code=0, expected_requests=requests, successes=requests,
                  errors=0, unattempted=0, connections=requests, expected_connections=requests,
                  elapsed_seconds=elapsed / 1e9, requests_per_second=requests * 1e9 / elapsed)
    require(controlled.agrees({name: recorded[name] for name in counts}, counts),
            f"{phase} accounting is not the raw output")
    latency = dict(average=statistics.mean(times) / 1e6,
                   **{f"p{p}": times[math.ceil(requests * p / 100) - 1] / 1e6 for p in (50, 95, 99)})
    if phase == "measurement":
        latency["p99.9"] = times[math.ceil(requests * 0.999) - 1] / 1e6
        tails = dict(max_latency_ms=times[-1] / 1e6,
                     requests_ge_100ms=sum(value >= 100_000_000 for value in times),
                     requests_ge_1s=sum(value >= 1_000_000_000 for value in times))
        require(controlled.agrees({name: recorded[name] for name in tails}, tails), "raw tail counts differ")
    require(controlled.agrees(recorded["latency_ms"], latency), f"{phase} percentiles are not the raw output")
    evidence = dict(sha256=hashlib.sha256(data).hexdigest())
    if phase == "measurement":
        # Detect a copied measurement even when its latency order or elapsed time was edited.
        evidence["latency_sha256"] = hashlib.sha256(json.dumps(times, separators=(",", ":")).encode()).hexdigest()
    return evidence


def finite_number(value):
    return type(value) in (int, float) and -math.inf < value < math.inf


def validate_resources(row, cpu_count):
    """Validate recorded procfs/rusage observations; these are not in the Go raw latency arrays."""
    measurement = row["measurement"]
    window = measurement["server_cpu_window"]
    start, finish, elapsed = row["started_seconds"], row["finished_seconds"], measurement["elapsed_seconds"]
    duration, ticks, frequency = window["seconds"], window["delta_ticks"], window["ticks_per_second"]
    client_seconds = measurement["client_cpu"]["seconds"]
    rss = row["server_peak_rss_bytes"]

    require(all(finite_number(value) for value in (start, finish, elapsed, duration))
            and 0 <= start < finish and 0 < elapsed <= duration + 1e-9
            and 0 < duration <= finish - start + 1e-9, "impossible sample or CPU window times")
    # The long measured phase must produce a positive process CPU delta. cpu_percent marks a zero delta
    # unavailable, and the controlled comparison cannot take logarithms of zero CPU cost.
    require(type(ticks) is int and ticks > 0 and type(frequency) is int and frequency > 0,
            "invalid server CPU ticks or frequency")
    require(type(cpu_count) is int and cpu_count > 0 and finite_number(client_seconds) and client_seconds > 0,
            "invalid CPU count or client CPU seconds")
    server_seconds = ticks / frequency
    available = duration * cpu_count
    # Procfs user/system counters each have clock-tick granularity. Allow two ticks of rounding, plus
    # one millisecond for timestamp/usage observation overhead; reject workloads that exceed the host capacity.
    rounding = 2 / frequency + 0.001
    require(finite_number(server_seconds) and finite_number(available)
            and server_seconds <= available + rounding
            and client_seconds <= available + rounding
            and server_seconds + client_seconds <= available + rounding,
            "recorded CPU usage exceeds the observed host window")
    require(rss["status"] == "measured" and type(rss["value"]) is int and 0 < rss["value"] < 2**64
            and rss["value"] % 1024 == 0, "invalid measured peak RSS")
    cpu = run.observed(100 * server_seconds / duration)
    require(controlled.agrees(row["server_cpu_percent"], cpu), "saved server CPU percentage differs from its ticks")


def validate_sample(row, output, calibration, cpu_count, images):
    """Reconstruct evidence from raw phase files in the exact scheduled directory."""
    arm, workload, clients, repetition, lead_in = row_key(row)
    require(arm in controlled.ARMS and (workload, clients) in controlled.CELLS
            and type(repetition) is int and 1 <= repetition <= controlled.REPETITIONS
            and type(lead_in) is bool, "sample is outside this profile")
    diagnostic = options_of(lead_in)
    expected_log = f"{diagnostic['variant']}-{workload}-new-tcp-{clients}-{repetition}-{arm}"
    design = dict(status="passed", reason=None, server_exit_code=0, shutdown="clean", mode="new-tcp",
                  max_requests_per_connection=1, diagnostic=diagnostic, logs=expected_log)
    require(controlled.agrees({name: row[name] for name in design}, design), "not a passed new-TCP sample")
    require(row["executable_bytes"] == images[arm]["bytes"], "wrong executable size for this arm")
    tcp = check_listener(row, calibration)
    evidence = {}
    for phase, (count, requests, batch) in phases(clients).items():
        require(batch == 1, "new-TCP cannot reuse sockets")
        evidence[phase] = raw_phase(output / expected_log / f"{phase}.json", phase, row[phase], count * requests)
    validate_resources(row, cpu_count)
    controlled.analyze(row, cpu_count)
    row["metrics"]["p99.9_ms"] = row["measurement"]["latency_ms"]["p99.9"]
    row["raw_evidence"] = evidence
    row["tcp_delta"] = tcp


def compare(rows):
    """Extend the existing A/B and twin contrasts to P99.9 and absolute tail/counter counts."""
    result = controlled.compare(rows)
    blocks = {}
    for row in rows:
        if not row["lead_in"]:
            blocks.setdefault((row["workload"], row["clients"], row["repetition"]), {})[row["framework"]] = row
    reps = range(1, controlled.REPETITIONS + 1)
    metric = "p99.9_ms"
    ratios = {key: controlled.contrast(block, metric) for key, block in blocks.items()}
    result["overall"][metric] = {
        name: controlled.estimate([statistics.mean(ratios[(*cell, rep)][name] for cell in controlled.CELLS)
                                   for rep in reps]) for name in controlled.CONTRASTS}
    for cell in result["cells"]:
        key = (cell["workload"], cell["clients"])
        cell["changes"][metric] = {
            name: controlled.estimate([ratios[(*key, rep)][name] for rep in reps]) for name in controlled.CONTRASTS}
        for build in ("base", "head"):
            samples = [row for rep in reps for arm, row in blocks[(*key, rep)].items() if controlled.build_of(arm) == build]
            cell["values"][build][metric] = run.spread([row["metrics"][metric] for row in samples])
            cell.setdefault("requests_ge_100ms", {})[build] = sum(row["measurement"]["requests_ge_100ms"] for row in samples)
            cell.setdefault("tcp_delta", {})[build] = {
                name: sum(row["tcp_delta"][name] for row in samples) for name in TCP_COUNTERS}
    for entry in result["repetitions"]:
        key = (entry["workload"], entry["clients"], entry["repetition"])
        entry["change_percent"][metric] = {name: controlled.percent(value) for name, value in ratios[key].items()}
    return result


def complete(rows):
    ordered = controlled.record_order(rows)
    require([row_key(row) for row in ordered] == list(controlled.schedule()), "not the complete canonical new-TCP schedule")
    require(ordered == rows, "sample list is not in chronological order")
    require(all(row["listener"]["sysctls"] == ordered[0]["listener"]["sysctls"] for row in ordered),
            "listener policy changed during the run")
    fingerprints = [row["raw_evidence"]["measurement"]["latency_sha256"] for row in ordered]
    require(len(fingerprints) == len(set(fingerprints)), "copied measurement latency distribution")
    return controlled.check_order(ordered), compare(ordered)


def summary(report):
    result, metadata = report["comparison"], report["metadata"]
    lines = [f"## Controlled new-TCP comparison: {report['status']}", "",
             f"Base `{metadata['revisions']['base']}` · head `{metadata['revisions']['head']}` · {metadata['cpu_model']}",
             f"Pair source: {metadata['pair_source']}" + (f" · manifest `{metadata['pair_manifest_sha256']}`"
                                                         if metadata["pair_manifest_sha256"] else ""), ""]
    if result is None:
        return "\n".join([*lines, f"**No comparison.** {report['reason'] or 'The run did not complete.'}", "",
                          "See progress.jsonl and the raw phase logs.", ""])
    if metadata["identical_builds"]:
        lines += [controlled.IDENTICAL, ""]
    lines += ["384 measured samples and 16 excluded lead-ins; one request per TCP connection. "
              "Both builds observed Send-Q 4096. Queue sampling was disabled during measurement.", "",
              "Geometric changes and within-run 95% t intervals, one observation per repetition (16):", "",
              "| Metric | " + " | ".join(controlled.CONTRASTS.values()) + " |",
              "| --- |" + " ---: |" * len(controlled.CONTRASTS)]
    for metric, title in METRICS.items():
        lines.append(f"| {title} | " + " | ".join(controlled.show(result["overall"][metric][name])
                                                  for name in controlled.CONTRASTS) + " |")
    if not metadata["identical_builds"]:
        lines += ["", *controlled.readings(result["overall"])]
    lines += ["", "### Each cell", "",
              "| Payload | Clients | Comparison | " + " | ".join(METRICS.values()) + " |",
              "| --- | ---: | --- |" + " ---: |" * len(METRICS)]
    for cell in result["cells"]:
        for name, title in controlled.CONTRASTS.items():
            lines.append(f"| {cell['workload']} | {cell['clients']} | {title} | " +
                         " | ".join(controlled.show(cell["changes"][metric][name]) for metric in METRICS) + " |")
    lines += ["", "### Absolute medians and tail counts", "",
              "| Payload | Clients | Build | Req/s | P95 ms | P99 ms | P99.9 ms | Server CPU µs/req | Peak RSS MiB | ≥100 ms | ≥1 s |",
              "| --- | ---: | --- |" + " ---: |" * 8]
    for cell in result["cells"]:
        for build, values in cell["values"].items():
            mid = {name: value["median"] for name, value in values.items()}
            lines.append(f"| {cell['workload']} | {cell['clients']} | {build} | {mid['requests_per_second']:,.0f} | "
                         f"{mid['p95_ms']:.3f} | {mid['p99_ms']:.3f} | {mid['p99.9_ms']:.3f} | "
                         f"{mid['server_cpu_us_per_request']:.2f} | {mid['server_peak_rss_mib']:.2f} | "
                         f"{cell['requests_ge_100ms'][build]} | {cell['requests_ge_1s'][build]} |")
    lines += ["", "Tail counts are totals across 32 measured samples per build/cell, not medians. Namespace TCP counter deltas, "
              "both CPU shares and client CPU are in controlled-results.json. None attributes delay to a particular server stage.",
              "", "Each arm occupies each position and follows each other arm equally within a cell; between cells the order is "
              "not balanced. Lead-ins are excluded. The intervals cover only the variability of sixteen repetitions on this host. "
              "The client shares the CPUs with the server; a busy generator can obscure server cost.",
              "", "This is static plaintext/default JsonText HTTP/1 new-TCP round-trip latency, including connection startup, "
              "not the keep-alive profile, 8 KiB JSON codec exercise, or #478 initial/reconnect phase experiment. Repeat on a "
              "matched host and inspect A/A controls before attributing a difference.", ""]
    return "\n".join(lines)


def check_metadata(metadata):
    check_calibration(metadata["send_q_calibration"])
    cpus = metadata["cpu_affinity"]
    require(isinstance(cpus, list) and cpus and all(type(cpu) is int and cpu >= 0 for cpu in cpus)
            and cpus == sorted(set(cpus)), "invalid CPU affinity")
    require(metadata["fang_optimization"] == "rattle_binary o3 = True"
            and metadata["fang_workers"] == 64 and metadata["fang_queue_capacity"] == 1024
            and metadata["fang_server_connection_request_cap"] == 100
            and metadata["go_max_procs"] == len(cpus), "wrong build or generator settings")
    require(re.fullmatch(r"[0-9a-f]{40}", metadata["harness_commit"])
            and re.fullmatch(r"[0-9a-f]{40}", metadata["rattle_commit"]), "invalid source identity")
    for key in ("run_id", "run_attempt"):
        require(metadata[key] is None or re.fullmatch(r"[1-9][0-9]*", metadata[key]), "invalid hosted run identity")
    require((metadata["run_id"] is None) == (metadata["run_attempt"] is None), "partial hosted run identity")
    topo = metadata["topology"]
    require(set(map(str, topo)) == set(map(str, cpus)), "CPU topology does not cover affinity")
    for value in topo.values():
        require(set(value) == {"physical_package_id", "core_id", "thread_siblings_list"}
                and all(isinstance(item, str) and item for item in value.values()), "invalid CPU topology")
    revisions = metadata["revisions"]
    require(set(revisions) == {"base", "head"} and revisions["base"] != revisions["head"]
            and all(re.fullmatch(r"[0-9a-f]{40}", value) for value in revisions.values()), "invalid revision pair")
    source, manifest = metadata["pair_source"], metadata["pair_manifest_sha256"]
    require(source in ("direct", "manual-dispatch", "pull-request", "fixed-research"), "invalid pair source")
    require((source == "fixed-research" and isinstance(manifest, str) and re.fullmatch(r"[0-9a-f]{64}", manifest))
            or (source != "fixed-research" and manifest is None), "invalid research pair manifest identity")
    require(source != "fixed-research" or revisions == RESEARCH_PAIR, "wrong historical research pair")
    images = metadata["binaries"]
    require(set(images) == {*controlled.ARMS, "client"}
            and all(type(image["bytes"]) is int and image["bytes"] > 0
                    and re.fullmatch(r"[0-9a-f]{64}", image["sha256"]) for image in images.values()),
            "invalid binary identities")
    require(all(images[arm] == images[f"{controlled.build_of(arm)}-1"] for arm in controlled.ARMS),
            "the copies of a build differ")
    require(metadata["identical_builds"] is (images["base-1"]["sha256"] == images["head-1"]["sha256"]),
            "invalid identical-build declaration")
    require(set(metadata["harness"]) == set(HARNESS)
            and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in metadata["harness"].values()), "invalid harness identity")


def check_pair_evidence(metadata, output):
    path = output / RESEARCH_ARTIFACT
    if metadata["pair_source"] == "fixed-research":
        pair, digest = read_research_pair(path)
        require(pair == metadata["revisions"] and digest == metadata["pair_manifest_sha256"],
                "fixed research pair differs from the retained manifest")
    else:
        require(not path.exists() and not path.is_symlink(), "unexpected retained research manifest")


def recompute(report, output):
    """New-TCP replay requires the adjacent raw phase files, unlike summary-only legacy artifacts."""
    require((report["matrix"], report["schema_version"], report["settings"]) == (MATRIX, SCHEMA, settings()),
            "not a controlled new-TCP report of this design")
    require((report["status"], report["reason"]) == ("passed", None), "only complete runs can be combined")
    metadata = report["metadata"]
    check_metadata(metadata)
    check_pair_evidence(metadata, output)
    rows = []
    derived = {"metrics", "order", "raw_evidence", "tcp_delta"}
    for saved in report["samples"]:
        row = {name: value for name, value in saved.items() if name not in derived}
        validate_sample(row, output, metadata["send_q_calibration"], len(metadata["cpu_affinity"]), metadata["binaries"])
        rows.append(row)
    coverage, comparison = complete(rows)
    for saved, row in zip(report["samples"], rows):
        require(controlled.agrees({name: saved[name] for name in derived}, {name: row[name] for name in derived}),
                f"{row['logs']}: saved raw evidence, metrics or order differs")
    require(controlled.agrees(report["coverage"], coverage), "saved coverage differs from recorded order")
    require(controlled.agrees(report["comparison"], comparison), "saved comparison differs from recomputation")
    return comparison


def host_key(metadata, identity, listener_policy):
    # Group only equal named hosted configurations, including exact topology, kernel, image and backlog cap.
    # No merging local/unknown hosts on a generic name. Harness changes also stay separate.
    if (not metadata["cpu_model"] or not metadata["runner_image"] or not metadata["run_id"]
            or not metadata["root_cgroup_cpu_max"] or not metadata["uname"]["release"]):
        return ("unpooled", identity)
    return (metadata["cpu_model"], metadata["runner_image"], metadata["uname"]["release"],
            tuple(metadata["cpu_affinity"]), json.dumps(metadata["topology"], sort_keys=True),
            metadata["root_cgroup_cpu_max"], metadata["send_q_calibration"]["somaxconn"],
            metadata["open_file_limit"], metadata["rattle_commit"], metadata["go_version"],
            metadata["bazel_version"], metadata["python_version"], json.dumps(listener_policy, sort_keys=True),
            json.dumps(metadata["harness"], sort_keys=True))


def combine(paths):
    require(0 < len(paths) <= controlled.RUN_LIMIT, f"combine 1 to {controlled.RUN_LIMIT} runs")
    groups, runs, fingerprints = {}, set(), set()
    binaries = None
    for path in paths:
        try:
            report = controlled.load(path)
            comparison = recompute(report, path.parent)
            metadata = report["metadata"]
            identity = (metadata["run_id"], metadata["run_attempt"])
            name = f"{identity[0]} attempt {identity[1]}" if identity[0] else str(path)
            require(name not in runs, "duplicate run and attempt")
            runs.add(name)
            current = {arm: metadata["binaries"][arm] for arm in ("base-1", "head-1", "client")}
            require(binaries is None or binaries == current, "different binaries or client")
            binaries = current
            for sample in report["samples"]:
                digest = sample["raw_evidence"]["measurement"]["latency_sha256"]
                require(digest not in fingerprints, "copied measurement latency distribution")
                fingerprints.add(digest)
            groups.setdefault(host_key(metadata, name, report["samples"][0]["listener"]["sysctls"]), []).append((name, metadata, comparison))
        except (KeyError, TypeError, ArithmeticError, OSError, ValueError) as error:
            raise ValueError(f"{path}: {error}") from None
    lines = ["## Controlled new-TCP runs", ""]
    if binaries["base-1"] == binaries["head-1"]:
        lines += [controlled.IDENTICAL, ""]
    for group in groups.values():
        lines += [f"### {group[0][1]['cpu_model']} · {group[0][1]['runner_image']} · {group[0][1]['uname']['release']}", "",
                  "| Run | Base | Head |", "| --- | --- | --- |"]
        for name, metadata, _ in group:
            lines.append(f"| {name} | `{metadata['revisions']['base']}` | `{metadata['revisions']['head']}` |")
        lines += ["", "| Run | Metric | " + " | ".join(controlled.CONTRASTS.values()) + " |",
                  "| --- | --- |" + " ---: |" * len(controlled.CONTRASTS)]
        for metric, title in METRICS.items():
            for name, _, comparison in group:
                lines.append(f"| {name} | {title} | " + " | ".join(
                    controlled.show(comparison["overall"][metric][key]) for key in controlled.CONTRASTS) + " |")
            if len(group) > 1:
                between = {key: controlled.estimate([comparison["overall"][metric][key]["mean_log_ratio"]
                                                     for _, _, comparison in group]) for key in controlled.CONTRASTS}
                lines.append(f"| **Between {len(group)} runs** | {title} | " + " | ".join(
                    controlled.show(between[key]) for key in controlled.CONTRASTS) + " |")
        lines += ["", "Within-run intervals use repetitions. Between-run intervals treat whole runs as observations.", ""]
    lines += ["Different host configurations or harnesses are not pooled; local/unknown hosts remain separate. "
              "Only the new-TCP profile is accepted. Raw Go replay detects inconsistencies and copies. CPU/RSS are recorded observations, not reconstructed raw client data or authenticated provenance.", ""]
    return "\n".join(lines)


def measure(report, binaries, output, sample=run.sample, clock=time.monotonic, renew=None):
    require(renew is not None, "measure requires an executable copy verifier")
    cpus = report["metadata"]["cpu_affinity"]
    calibration = report["metadata"]["send_q_calibration"]
    env = dict(os.environ, GOMAXPROCS=str(len(cpus)))

    def publish():
        (output / "controlled-results.json").write_text(json.dumps(report, indent=2) + "\n")
        (output / "summary.md").write_text(summary(report))

    def fail(reason):
        report.update(status="failed", reason=str(reason), comparison=None)
        publish()
        print(reason, file=sys.stderr)
        return 1

    publish()
    try:
        check_metadata(report["metadata"])
        check_pair_evidence(report["metadata"], output)
        begin = clock()
        for arm, workload, clients, repetition, lead_in in controlled.schedule():
            if lead_in:
                require(renew() == report["metadata"]["binaries"], f"copy identities differ in repetition {repetition}")
            started = clock() - begin
            row = sample(arm, workload, clients, "new-tcp", repetition, binaries, output, env,
                         options_of(lead_in), calibration)
            row.update(lead_in=lead_in, started_seconds=started, finished_seconds=clock() - begin)
            report["samples"].append(row)
            if row["status"] == "passed":
                try:
                    validate_sample(row, output, calibration, len(cpus), report["metadata"]["binaries"])
                except (KeyError, TypeError, ArithmeticError, OSError, ValueError) as error:
                    row.update(status="failed", reason=f"invalid raw sample: {error}")
            with (output / "progress.jsonl").open("a") as stream:
                print(json.dumps(row), file=stream)
            if row["status"] != "passed":
                return fail(f"{row['logs']}: {row['reason']}")
        report["coverage"], report["comparison"] = complete(report["samples"])
    except (KeyError, TypeError, ArithmeticError, OSError, ValueError) as error:
        return fail(error)
    report["status"] = "passed"
    publish()
    return 0


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measured = commands.add_parser("measure", help="run the opt-in balanced new-TCP samples")
    measured.add_argument("--base", type=controlled.revision, required=True)
    measured.add_argument("--head", type=controlled.revision, required=True)
    measured.add_argument("--bin-dir", type=Path, required=True)
    measured.add_argument("--output", type=Path, required=True)
    fixed = commands.add_parser("fixed-pair", help="validate an explicitly selected research pair for hosted CI")
    fixed.add_argument("--manifest", type=Path, required=True)
    combined = commands.add_parser("combine", help="recompute run comparisons with their adjacent raw phase logs")
    combined.add_argument("reports", nargs="+", type=Path, metavar="controlled-results.json")
    args = parser.parse_args(arguments)
    if args.command == "fixed-pair":
        try:
            pair, digest = read_research_pair(args.manifest)
        except (OSError, ValueError, TypeError) as error:
            parser.error(str(error))
        # Values have been constrained to exact lowercase hashes; do not emit any arbitrary manifest text.
        print(f"BASE={pair['base']}")
        print(f"CANDIDATE={pair['head']}")
        print("CONTROLLED_PAIR_SOURCE=fixed-research")
        print(f"CONTROLLED_PAIR_MANIFEST_SHA256={digest}")
        return 0
    if args.command == "combine":
        try:
            print(combine(args.reports), end="")
        except (OSError, ValueError) as error:
            parser.error(str(error))
        return 0
    if args.base == args.head:
        parser.error("base and head must differ")
    args.output.mkdir(parents=True, exist_ok=True)
    if (args.output / "controlled-results.json").exists():
        parser.error(f"{args.output} already holds a run")
    revisions = dict(base=args.base, head=args.head)
    binaries, images, renew = controlled.copy_builds(args.bin_dir.resolve(), revisions)
    cpus = sorted(os.sched_getaffinity(0))
    metadata = run.metadata(cpus, binaries, args.output)
    metadata["harness_commit"] = metadata.pop("fang_commit")
    metadata["harness"] = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in HARNESS}
    tracking = {"before": run.connection_tracking()}
    metadata.update(revisions=revisions, binaries=images, connection_tracking=tracking, topology=controlled.topology(cpus),
                    pair_source=os.environ.get("CONTROLLED_PAIR_SOURCE", "direct"),
                    pair_manifest_sha256=os.environ.get("CONTROLLED_PAIR_MANIFEST_SHA256") or None,
                    identical_builds=images["base-1"]["sha256"] == images["head-1"]["sha256"],
                    send_q_calibration=run.calibrate_send_q())
    report = dict(schema_version=SCHEMA, matrix=MATRIX, settings=settings(), status="incomplete", reason=None,
                  metadata=metadata, samples=[], coverage=None, comparison=None)

    def sample(*case):
        row = run.sample(*case)
        tracking["after"] = run.connection_tracking()
        return row

    return measure(report, binaries, args.output, sample=sample, renew=renew)


if __name__ == "__main__":
    sys.exit(main())
