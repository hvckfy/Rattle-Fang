#!/usr/bin/env python3
"""Profile the existing optional HTTPS fixture, not OpenSSL internals."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import platform
import selectors
import ssl
import statistics
import subprocess
import tempfile
import time


def sibling(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("profiling fixture source unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HERE = Path(__file__).resolve().parent
ex = sibling("exercise", HERE / "exercise.py")
https = sibling("https_integration", HERE.parent.parent / "packages" / "fang-https-openssl" / "tests" / "https_integration.py")
CLIENTS = 2
CONNECTIONS_PER_CLIENT = 32
REQUESTS_PER_CONNECTION = 3
MATCHED_CONNECTIONS = CLIENTS * CONNECTIONS_PER_CLIENT
MATCHED_REQUESTS = MATCHED_CONNECTIONS * REQUESTS_PER_CONNECTION
TARGETS = (("single", https.CONNECTIONS), ("persistent", 14), ("cancel", 2), ("accept-cancel", 1))


def arguments(binary, directory, credentials, mode, count, trace_all):
    root, _, chains, keys, expired, _, invalid = credentials
    return [str(binary), str(chains[0]), str(keys[0]), str(chains[1]), str(keys[1]), str(expired),
            str(root), str(directory / "ca.key"), *map(str, invalid), mode, str(count)] + (["--trace-all"] if trace_all else [])


def p99(values):
    ordered = sorted(values)
    return ordered[(len(ordered) * 99 + 99) // 100 - 1]


def load(process, port, ca, client_cpus):
    def client():
        if set(os.sched_getaffinity(0)) != set(client_cpus):
            raise RuntimeError("TLS client affinity mismatch")
        fixture = https.Fixture(process, port, ca)
        connections, responses = [], []
        for _ in range(CONNECTIONS_PER_CLIENT):
            start = time.monotonic_ns()
            with https.open_tls(fixture) as tls, tls.makefile("rb") as reader:
                connections.append(time.monotonic_ns() - start)
                assert tls.selected_alpn_protocol() == "http/1.1"
                assert tls.version() in ("TLSv1.2", "TLSv1.3")
                for index in range(REQUESTS_PER_CONNECTION):
                    close = index + 1 == REQUESTS_PER_CONNECTION
                    start = time.monotonic_ns()
                    tls.sendall(https.CLOSE_GET if close else https.GET)
                    https.expect_response(reader, b"healthy", close=close)
                    responses.append(time.monotonic_ns() - start)
                assert reader.read(1) == b"", "expected clean TLS EOF"
        assert fixture.count == CONNECTIONS_PER_CLIENT
        return connections, responses
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        results = [future.result() for future in [pool.submit(client) for _ in range(CLIENTS)]]
    elapsed = time.monotonic() - start
    connections = [x for c, _ in results for x in c]
    responses = [x for _, r in results for x in r]
    assert len(connections) == MATCHED_CONNECTIONS and len(responses) == MATCHED_REQUESTS
    return {"connections": len(connections), "completed_responses": len(responses),
            "elapsed_seconds": elapsed, "responses_per_second_including_connections": len(responses) / elapsed,
            "connection_setup_p99_ns": p99(connections), "response_p99_ns": p99(responses)}


def cleanup(process, port, ca):
    # Both fixture workers retain their ordinary accept permits until a
    # verified out-of-window control request sets the existing stop flag.
    fixture = https.Fixture(process, port, ca)
    with https.open_tls(fixture) as tls, tls.makefile("rb") as reader:
        tls.sendall(b"POST /stop HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n")
        https.expect_response(reader, b"stopping", close=True)
        assert reader.read(1) == b""
    assert fixture.count == 1
    return {"connections": 1, "responses": 1, "scope": "verified stop control, excluded from matched metric interval"}


def outcomes(stdout):
    names = {"served": "served", "handshake rejected": "rejected", "exchange failed": "exchange_failed",
             "cancelled": "cancelled", "accept cancelled": "cancelled"}
    counts = dict.fromkeys(names.values(), 0)
    for line in stdout.splitlines():
        if line.strip() in names:
            counts[names[line.strip()]] += 1
    return counts


def validate(trace, stages, observed, expected_connections, target_mode=None):
    if trace is None or set(stages) != set(ex.CORE_NAMES):
        raise RuntimeError("missing TLS core profile")
    meta = trace["metadata"]
    assert meta["recorded"] and not meta["counter_overflow"] and not meta["generation_exhausted"], meta
    for stage in stages.values():
        assert stage["selected"] == (stage["calls"] + 15) // 16, stage
        assert stage["measured"] + stage["missing_clock"] == stage["selected"], stage
    count = lambda name: stages[name]["calls"]
    assert count("tls_connection") == expected_connections, stages
    assert count("tls_handshake_call") == count("tls_handshake_ok") + count("tls_handshake_error"), stages
    assert count("tls_shutdown_call") == count("tls_shutdown_ok") + count("tls_shutdown_error"), stages
    assert count("tls_socket_drop") == count("tls_close_ffi") <= count("tls_session_create"), stages
    assert count("tls_permit_hold") == count("tls_accept_wait") <= count("tls_reserve"), stages
    for name in observed:
        assert count("tls_outcome_" + name) == observed[name], (name, observed, stages)
    if target_mode is None:
        assert count("tls_handshake_ok") == expected_connections and not count("tls_handshake_error"), stages
        assert count("tls_exchange") == MATCHED_REQUESTS + 1, stages
        assert count("tls_socket_drop") == expected_connections, stages
        assert observed["served"] == MATCHED_CONNECTIONS and observed["cancelled"] >= 1, observed
    elif target_mode == "accept-cancel":
        assert expected_connections == 0 and count("tls_accept_wait") == 1 and observed["cancelled"] == 1
    else:
        assert count("tls_handshake_call") > 0 and count("tls_exchange") > 0
        if target_mode == "single":
            assert count("tls_handshake_error") > 0 and observed["rejected"] > 0
        if target_mode == "persistent":
            assert count("tls_idle_read") > 0 and count("tls_read_error") > 0 and count("tls_read_eof") > 0
        if target_mode == "cancel":
            assert observed["cancelled"] == 2

    conn, request = {}, {}
    for event in trace["events"]:
        ident = event["correlation"]
        if ident is None:
            continue
        assert ident["slot"] == 0
        generation = ident["generation"]
        if ident.get("kind") == "tls_connection":
            assert ident["ordinal"] == 0
            conn.setdefault(generation, {}).setdefault(event["stage"], []).append(event)
        elif ident.get("kind") == "tls_request":
            assert 0 < ident["ordinal"] <= (1 if target_mode == "single" else 3)
            request.setdefault((generation, ident["ordinal"]), {}).setdefault(event["stage"], []).append(event)
        else:
            raise RuntimeError("TLS-only fixture mislabeled a correlated identity")

    lifetimes = handshake_lifetime = handshake_exchange = exchange_lifetime = handlers = rejected = 0
    for generation, group in conn.items():
        life = group.get("tls_connection", [])
        assert len(life) <= 1, group
        lifetimes += len(life)
        if life:
            for stage in ("tls_handshake_call", "tls_session_create", "tls_shutdown_call",
                          "tls_socket_drop", "tls_close_ffi", "tls_outcome_served",
                          "tls_outcome_rejected", "tls_outcome_exchange_failed", "tls_outcome_cancelled"):
                for action in group.get(stage, []):
                    assert life[0]["start_ns"] <= action["start_ns"] and ex.span_end(action) <= ex.span_end(life[0]), (generation, stage)
                    handshake_lifetime += stage == "tls_handshake_call"
        if group.get("tls_handshake_error") or group.get("tls_outcome_rejected"):
            assert not any(key[0] == generation for key in request), (generation, group)
            rejected += 1
    for (generation, ordinal), group in request.items():
        exchange = group.get("tls_exchange", [])
        assert len(exchange) <= 1, group
        if not exchange:
            continue
        parent = conn.get(generation, {})
        for life in parent.get("tls_connection", []):
            assert life["start_ns"] <= exchange[0]["start_ns"] and ex.span_end(exchange[0]) <= ex.span_end(life), (generation, ordinal)
            exchange_lifetime += 1
        for handshake in parent.get("tls_handshake_call", []):
            assert ex.span_end(handshake) <= exchange[0]["start_ns"], (generation, ordinal)
            handshake_exchange += 1
        for handler in group.get("handler", []):
            assert exchange[0]["start_ns"] <= handler["start_ns"] and ex.span_end(handler) <= ex.span_end(exchange[0]), (generation, ordinal)
            handlers += 1
        for stage in ("tls_read_call", "tls_write_call", "tls_body_copy"):
            for action in group.get(stage, []):
                assert exchange[0]["start_ns"] <= action["start_ns"] and ex.span_end(action) <= ex.span_end(exchange[0]), (generation, stage)

    if target_mode is not None:
        assert meta["sample_rate"] == 1 and not meta["capacity_dropped"] and not meta["missing_clock"], meta
        if target_mode == "accept-cancel":
            assert not conn and not request
        else:
            assert lifetimes and handshake_lifetime and handshake_exchange and exchange_lifetime and handlers
        if target_mode == "single":
            assert rejected, "no retained rejected TLS connection"
    return {"retained_pair_status": "observed" if handlers else "no_retained_pair",
            "retained_connection_identities": len(conn), "retained_connection_lifetimes": lifetimes,
            "retained_request_attempt_identities": len(request), "handshake_inside_connection_lifetime_pairs": handshake_lifetime,
            "handshake_before_exchange_pairs": handshake_exchange, "exchange_inside_connection_lifetime_pairs": exchange_lifetime,
            "handler_inside_exchange_pairs": handlers, "retained_rejected_connections_without_request_attempt": rejected}


def run(binary, core, target_mode, target_count, directory, placement_name, placement, credential_dir, credentials):
    directory.mkdir()
    process = None
    target = target_mode is not None
    mode = target_mode if target else "persistent"
    count = target_count if target else MATCHED_CONNECTIONS + CLIENTS
    with ex.affinity(placement["client"]):
        try:
            with ex.affinity(placement["server"]):
                process = subprocess.Popen(arguments(binary, credential_dir, credentials, mode, count, target),
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=15):
                    raise RuntimeError("HTTPS fixture failed to announce readiness")
                ready = process.stdout.readline().strip().split()
            if len(ready) != 2 or ready[0] != "READY":
                raise RuntimeError("invalid HTTPS fixture readiness")
            port = int(ready[1])
            root, wrong, _, _, _, fingerprints, _ = credentials
            initial_affinity = ex.verify_server_affinity(process.pid, placement["server"])
            if target:
                fixture = https.Fixture(process, port, root)
                if mode == "single":
                    https.exercise(fixture, *fingerprints, wrong)
                elif mode == "persistent":
                    https.exercise_persistent(fixture, *fingerprints)
                elif mode == "cancel":
                    https.exercise_cancel(fixture)
                expected = 0 if mode == "accept-cancel" else count
                assert fixture.count == expected, (fixture.count, expected)
                result = {"scope": "canonical raw TLS fixture; not a matched performance sample",
                          "mode": mode, "validated_connections": fixture.count,
                          "server_affinity_observed": {"first": initial_affinity}}
                expected_connections = expected
            else:
                # The existing fixture announces READY before creating its
                # two workers. Observe both before the CPU endpoints.
                deadline = time.monotonic() + 2
                while initial_affinity["observed_threads"] < CLIENTS + 1:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("TLS workers not observed")
                    time.sleep(0.01)
                    initial_affinity = ex.verify_server_affinity(process.pid, placement["server"])
                start_ticks = ex.prof.stat_fields(ex.prof.bounded_text(Path("/proc") / str(process.pid) / "stat", 65536))["start_ticks"]
                sched = ex.prof.schedstats_state(Path("/proc"))
                first = ex.process_endpoint(process.pid, start_ticks, sched["value"] is True)
                client_first = ex.client_usage()
                result = load(process, port, root, placement["client"])
                client_last = ex.client_usage()
                last = ex.process_endpoint(process.pid, start_ticks, sched["value"] is True)
                sched_last = ex.prof.schedstats_state(Path("/proc"))
                metrics = ex.process_metrics(first, last, sched["value"] is True and sched_last["value"] is True, result["completed_responses"])
                if metrics.get("cpu", {}).get("value") is not None:
                    metrics["cpu"]["value"]["cpu_ns_per_completed_response"] = metrics["cpu"]["value"].pop("cpu_ns_per_request")
                result["server_metrics"] = metrics
                user, system = (b - a for a, b in zip(client_first, client_last, strict=True))
                assert user >= 0 and system >= 0
                result["client_cpu"] = {"user_seconds": user, "system_seconds": system,
                                        "cpu_ns_per_completed_response": (user + system) * 1e9 / result["completed_responses"]}
                result["scheduler_control"] = {"first": sched, "last": sched_last}
                result["server_affinity_observed"] = {"first": initial_affinity, "last": ex.verify_server_affinity(process.pid, placement["server"])}
                result["stop_control"] = cleanup(process, port, root)
                expected_connections = MATCHED_CONNECTIONS + 1
            stdout, _ = process.communicate(timeout=10)
            if process.returncode:
                raise RuntimeError("HTTPS fixture failed")
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
    observed = outcomes(stdout)
    timeline = ex.parse_timeline(stdout)
    stages = ex.parse_stages(stdout, "CORE_STAGE", ex.CORE_NAMES)
    if core:
        result["correlation_checks"] = validate(timeline, stages, observed, expected_connections, target_mode)
    else:
        assert not stages and timeline is None
        assert observed["served"] == MATCHED_CONNECTIONS and observed["cancelled"] >= 1, observed
    # Do not export the fixture's credentials, raw output or any request data.
    return dict(result, timeline=timeline, core_stages=stages, observed_outcomes=observed,
                placement=placement_name, cpu_sets=placement, arm="core_instrumented" if core else "baseline")


def metric(row, field):
    if field in row:
        return row[field]
    if field == "server_cpu_ns_per_completed_response":
        value = row["server_metrics"].get("cpu", {}).get("value")
        return value and value["cpu_ns_per_completed_response"]
    if field == "client_cpu_ns_per_completed_response":
        return row["client_cpu"]["cpu_ns_per_completed_response"]
    if "last_memory" not in row["server_metrics"]:
        return None
    return ex.memory_value(row, "status", "VmRSS") if field == "rss_bytes" else ex.memory_value(row, "rollup", "Pss")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--core-binary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir()
    masks = ex.placements(sorted(os.sched_getaffinity(0)), "both")
    rows = []
    targets = []
    # Existing fixture generates throwaway credentials outside the artifact.
    with tempfile.TemporaryDirectory(prefix="fang-tls-prof-") as directory:
        credential_dir = Path(directory)
        credentials = https.credentials(credential_dir)
        for rep in range(ex.REPS):
            for name, mask in masks.items():
                for core in ([False, True] if rep % 2 == 0 else [True, False]):
                    row = run((args.core_binary if core else args.binary).resolve(), core, None, None,
                              args.output / f"{name}-{rep}-{int(core)}", name, mask, credential_dir, credentials)
                    rows.append(dict(row, repetition=rep))
        for mode, count in TARGETS:
            targets.append(run(args.core_binary.resolve(), True, mode, count, args.output / mode, "shared",
                               masks["shared"], credential_dir, credentials))
    comparisons = {}
    fields = ("responses_per_second_including_connections", "connection_setup_p99_ns", "response_p99_ns",
              "server_cpu_ns_per_completed_response", "client_cpu_ns_per_completed_response", "rss_bytes", "pss_bytes")
    for name in masks:
        comparisons[name] = {}
        for field in fields:
            changes = []
            for rep in range(ex.REPS):
                baseline, = [r for r in rows if r["placement"] == name and r["repetition"] == rep and r["arm"] == "baseline"]
                core, = [r for r in rows if r["placement"] == name and r["repetition"] == rep and r["arm"] == "core_instrumented"]
                a, b = metric(baseline, field), metric(core, field)
                if a is not None and a > 0 and b is not None:
                    changes.append((b - a) * 100 / a)
            comparisons[name][field] = {"pairs": len(changes),
                "median_percent": statistics.median(changes) if changes else None,
                "min_percent": min(changes) if changes else None, "max_percent": max(changes) if changes else None}
    report = {"schema_version": 1, "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "toolchain": os.environ.get("RATTLE_COMMIT"), "cpu_model": ex.cpu_model(), "kernel": platform.release(),
              "client_openssl": ssl.OPENSSL_VERSION, "placements": masks, "samples": rows, "targets": targets,
              "paired_by_placement": comparisons}
    (args.output / "tls-comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"paired": comparisons, "targets": [{"mode": t["mode"], "checks": t["correlation_checks"]}
                     for t in targets]}, indent=2))


if __name__ == "__main__":
    main()
