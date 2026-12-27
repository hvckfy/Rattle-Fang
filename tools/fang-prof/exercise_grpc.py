#!/usr/bin/env python3
"""Profile the existing cleartext unary gRPC fixture, not a new client."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import platform
import selectors
import statistics
import subprocess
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
wire = sibling("grpc_wire", HERE.parent.parent / "packages" / "fang-grpc" / "server" / "tests" / "wire.py")
CONNECTIONS_PER_CLIENT = 16
RPCS_PER_CONNECTION = 8


def load(port, cpus):
    def client():
        if set(os.sched_getaffinity(0)) != set(cpus):
            raise RuntimeError("gRPC load client affinity mismatch")
        times = []
        for _ in range(CONNECTIONS_PER_CLIENT):
            with wire.connect(port, table_zero=True) as conn:
                # Sequential RPCs within each H2 connection; four clients
                # concurrently use distinct connections. This is not a
                # multiplex-batch latency metric.
                for sid in range(1, RPCS_PER_CONNECTION * 2, 2):
                    start = time.monotonic_ns()
                    wire.rpc_send(conn, sid)
                    wire.assert_rpc(wire.rpc_collect(conn, sid), 0, wire.framed(wire.VALUE))
                    times.append(time.monotonic_ns() - start)
        return times
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=ex.CLIENTS) as pool:
        futures = [pool.submit(client) for _ in range(ex.CLIENTS)]
        times = sorted(n for future in futures for n in future.result())
    elapsed = time.monotonic() - start
    return {"connections": ex.CLIENTS * CONNECTIONS_PER_CLIENT, "completed_rpcs": len(times),
            "elapsed_seconds": elapsed, "rpcs_per_second_including_connections": len(times) / elapsed,
            "rpc_status_roundtrip_p99_ns": times[(len(times) * 99 + 99) // 100 - 1]}


def targeted(port, process):
    cases = {}
    for case in (wire.success_and_metadata, wire.errors, wire.deadlines, wire.cancellation):
        case(port)
        cases[case.__name__] = "passed"
    cases["curl"] = wire.curl_probe(port)
    wire.drain(port, process)
    cases["drain"] = "passed"
    return {"cases": cases, "scope": "existing raw-wire/curl unary RPC scenarios; not a matched performance sample"}


def inside(outer, inner):
    return outer["start_ns"] <= inner["start_ns"] and ex.span_end(inner) <= ex.span_end(outer)


def validate(trace, stages, target, rpcs=None, connections=None):
    if trace is None or set(stages) != set(ex.CORE_NAMES):
        raise RuntimeError("missing gRPC core profile")
    ex.require_h2_completion_policy(trace)
    socket_observations = ex.h2_connection_socket_observations(trace)
    meta = trace["metadata"]
    assert meta["recorded"] and not meta["counter_overflow"] and not meta["generation_exhausted"], meta
    for stage in stages.values():
        assert stage["selected"] == (stage["calls"] + 15) // 16, stage
        assert stage["measured"] + stage["missing_clock"] == stage["selected"], stage
    count = lambda name: stages[name]["calls"]
    for name in ("grpc_dispatch", "grpc_header_check", "grpc_method_lookup", "grpc_admission", "grpc_timeout_parse",
                 "grpc_metadata", "grpc_check", "grpc_envelope_decode", "grpc_payload_borrow", "grpc_handler",
                 "grpc_envelope_encode", "grpc_envelope_copy", "grpc_draft", "grpc_draft_ok",
                 "grpc_proto_decode", "grpc_proto_encode", "h2_terminal_trailer_written"):
        assert count(name) > 0, (name, stages)
    if target:
        for name in ("grpc_method_reject", "grpc_media_reject", "grpc_header_budget_reject", "grpc_admission_error",
                     "grpc_metadata_field", "grpc_deadline_observed", "grpc_cancel_observed", "grpc_decode_error",
                     "grpc_encode_error", "grpc_draft_deadline", "grpc_draft_cancelled", "grpc_draft_error",
                     "h2_zero_allowance", "h2_stream_discard", "h2_drain"):
            assert count(name) > 0, (name, stages)
    else:
        assert count("h2_connection") == connections
        for name in ("grpc_dispatch", "grpc_admission", "grpc_envelope_decode", "grpc_payload_borrow", "grpc_handler",
                     "grpc_envelope_encode", "grpc_envelope_copy", "grpc_draft", "grpc_draft_ok",
                     "grpc_proto_decode", "grpc_proto_encode", "h2_terminal_trailer_written"):
            assert count(name) == rpcs, (name, stages)
        for name in ("grpc_decode_error", "grpc_encode_error", "grpc_admission_error", "grpc_draft_error",
                     "grpc_draft_deadline", "grpc_draft_cancelled", "grpc_method_reject", "grpc_media_reject"):
            assert count(name) == 0, (name, stages)
        for name, length in (("grpc_envelope_decode", 7), ("grpc_payload_borrow", 2),
                             ("grpc_envelope_encode", 7), ("grpc_envelope_copy", 2),
                             ("grpc_proto_decode", 2), ("grpc_proto_encode", 2)):
            assert stages[name]["observed_bytes"] == length * stages[name]["measured"], (name, stages[name])

    rpc, stream, conn = {}, {}, {}
    for event in trace["events"]:
        ident = event["correlation"]
        if ident is None:
            continue
        key = (ident["slot"], ident["generation"], ident["stream_id"])
        assert "ordinal" not in ident
        if ident.get("kind") == "grpc_call":
            assert key[2] > 0
            rpc.setdefault(key, {}).setdefault(event["stage"], []).append(event)
        elif ident.get("kind") == "http2_stream":
            stream.setdefault(key, {}).setdefault(event["stage"], []).append(event)
        elif ident.get("kind") == "http2_connection":
            conn.setdefault(key[:2], {}).setdefault(event["stage"], []).append(event)
        else:
            raise RuntimeError("gRPC fixture mislabeled a correlated identity")

    dispatch_worker = dispatch_outer_handler = handler_dispatch = draft_dispatch = marker_draft = 0
    decode_borrow = encode_copy = proto_handler = proto_copy = terminal_dispatch = terminal_completion = 0
    deadline_terminal = cancel_discard = 0
    statuses = ("grpc_draft_ok", "grpc_draft_deadline", "grpc_draft_cancelled", "grpc_draft_error")
    for key, group in rpc.items():
        h2 = stream.get(key, {})
        dispatch = group.get("grpc_dispatch", [])
        handler = group.get("grpc_handler", [])
        assert len(dispatch) <= 1 and len(handler) <= 1, (key, group)
        for action in dispatch:
            for worker in h2.get("h2_worker_run", []):
                assert inside(worker, action), (key, worker, action)
                dispatch_worker += 1
            for outer in h2.get("handler", []):
                assert inside(outer, action), (key, outer, action)
                dispatch_outer_handler += 1
            for inner in handler:
                assert inside(action, inner), (key, action, inner)
                handler_dispatch += 1
            for draft in group.get("grpc_draft", []):
                assert inside(action, draft), (key, action, draft)
                draft_dispatch += 1
            for terminal in h2.get("h2_terminal_trailer_written", []):
                assert ex.span_end(action) <= terminal["start_ns"], (key, action, terminal)
                terminal_dispatch += 1
        for terminal in h2.get("h2_terminal_trailer_written", []):
            for completion in h2.get("h2_completion", []):
                assert ex.span_end(completion) <= terminal["start_ns"], (key, completion, terminal)
                terminal_completion += 1
        for status in statuses:
            for marker in group.get(status, []):
                drafts = group.get("grpc_draft", [])
                if drafts and any(inside(draft, marker) for draft in drafts):
                    marker_draft += 1
                # A missing enclosing draft can be dropped, especially after
                # a superseded draft. Check when the enclosing pair exists.
                if dispatch:
                    assert inside(dispatch[0], marker), (key, marker)
        if group.get("grpc_draft_deadline") and h2.get("h2_terminal_trailer_written"):
            deadline_terminal += 1
        if group.get("grpc_draft_cancelled") and h2.get("h2_stream_discard") and group.get("grpc_cancel_observed"):
            cancel_discard += 1
        dec = group.get("grpc_envelope_decode", [])
        borrow = group.get("grpc_payload_borrow", [])
        enc = group.get("grpc_envelope_encode", [])
        copy = group.get("grpc_envelope_copy", [])
        assert len(dec) <= 1 and len(borrow) <= 1 and len(enc) <= 1 and len(copy) <= 1
        if dec and borrow:
            assert ex.span_end(dec[0]) <= borrow[0]["start_ns"] and dec[0]["logical_bytes"] == borrow[0]["logical_bytes"] + 5
            decode_borrow += 1
        if enc and copy:
            assert ex.span_end(enc[0]) <= copy[0]["start_ns"] and enc[0]["logical_bytes"] == copy[0]["logical_bytes"] + 5
            encode_copy += 1
        for proto in group.get("grpc_proto_decode", []) + group.get("grpc_proto_encode", []):
            if handler:
                assert inside(handler[0], proto), (key, handler, proto)
                proto_handler += 1
        if group.get("grpc_proto_decode") and borrow:
            assert group["grpc_proto_decode"][0]["logical_bytes"] == borrow[0]["logical_bytes"]
        if group.get("grpc_proto_encode") and copy:
            assert group["grpc_proto_encode"][0]["logical_bytes"] == copy[0]["logical_bytes"]
            proto_copy += 1

    if target:
        assert meta["sample_rate"] == 1 and not meta["capacity_dropped"] and not meta["missing_clock"], meta
        assert dispatch_worker and dispatch_outer_handler and handler_dispatch and draft_dispatch and marker_draft
        assert decode_borrow and encode_copy and proto_handler and proto_copy and terminal_dispatch and terminal_completion
        assert deadline_terminal and cancel_discard, "no retained deadline/terminal or cancellation/discard identity pairs"
    return {"retained_pair_status": "observed" if dispatch_worker else "no_retained_pair",
            "socket_observations": socket_observations,
            "retained_rpc_identities": len(rpc), "retained_h2_stream_identities": len(stream),
            "retained_h2_connection_identities": len(conn), "dispatch_inside_h2_worker_pairs": dispatch_worker,
            "dispatch_inside_outer_handler_pairs": dispatch_outer_handler, "handler_inside_dispatch_pairs": handler_dispatch,
            "draft_inside_dispatch_pairs": draft_dispatch, "marker_inside_draft_pairs": marker_draft,
            "decode_borrow_length_pairs": decode_borrow, "encode_copy_length_pairs": encode_copy,
            "proto_inside_handler_pairs": proto_handler, "proto_encode_copy_length_pairs": proto_copy,
            "terminal_after_dispatch_pairs": terminal_dispatch, "terminal_after_owner_completion_pairs": terminal_completion,
            "deadline_draft_with_terminal_cursor_pairs": deadline_terminal,
            "cancel_draft_with_owner_discard_pairs": cancel_discard}


def run(binary, core, target, directory, placement_name, placement):
    directory.mkdir()
    process = None
    with ex.affinity(placement["client"]):
        try:
            with ex.affinity(placement["server"]):
                process = subprocess.Popen([str(binary)] + (["--trace-all"] if target else []),
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=10):
                    raise RuntimeError("gRPC fixture failed to announce readiness")
                ready = process.stdout.readline().decode().strip().split()
            if len(ready) != 2 or ready[0] != "READY":
                raise RuntimeError("invalid gRPC fixture readiness")
            port = int(ready[1])
            initial_affinity = ex.verify_server_affinity(process.pid, placement["server"])
            if target:
                result = targeted(port, process)
                result["server_affinity_observed"] = {"first": initial_affinity}
            else:
                start_ticks = ex.prof.stat_fields(ex.prof.bounded_text(Path("/proc") / str(process.pid) / "stat", 65536))["start_ticks"]
                sched = ex.prof.schedstats_state(Path("/proc"))
                first = ex.process_endpoint(process.pid, start_ticks, sched["value"] is True)
                client_first = ex.client_usage()
                result = load(port, placement["client"])
                client_last = ex.client_usage()
                last = ex.process_endpoint(process.pid, start_ticks, sched["value"] is True)
                sched_last = ex.prof.schedstats_state(Path("/proc"))
                metrics = ex.process_metrics(first, last, sched["value"] is True and sched_last["value"] is True, result["completed_rpcs"])
                if metrics.get("cpu", {}).get("value") is not None:
                    metrics["cpu"]["value"]["cpu_ns_per_completed_rpc"] = metrics["cpu"]["value"].pop("cpu_ns_per_request")
                result["server_metrics"] = metrics
                user, system = (b - a for a, b in zip(client_first, client_last, strict=True))
                assert user >= 0 and system >= 0
                result["client_cpu"] = {"user_seconds": user, "system_seconds": system,
                                        "cpu_ns_per_completed_rpc": (user + system) * 1e9 / result["completed_rpcs"]}
                result["scheduler_control"] = {"first": sched, "last": sched_last}
                result["server_affinity_observed"] = {"first": initial_affinity, "last": ex.verify_server_affinity(process.pid, placement["server"])}
            process.stdin.close()
            process.stdin = None
            stdout, _ = process.communicate(timeout=10)
            if process.returncode:
                raise RuntimeError("gRPC fixture failed")
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
    timeline = ex.parse_timeline(stdout.decode())
    stages = ex.parse_stages(stdout.decode(), "CORE_STAGE", ex.CORE_NAMES)
    if core:
        result["correlation_checks"] = validate(timeline, stages, target, result.get("completed_rpcs"), result.get("connections"))
    else:
        assert not stages and timeline is None
    # Export bounded numeric profile and case outcomes, never raw fixture output.
    return dict(result, timeline=timeline, core_stages=stages, placement=placement_name, cpu_sets=placement,
                arm="core_instrumented" if core else "baseline")


def metric(row, field):
    if field in row:
        return row[field]
    if field == "server_cpu_ns_per_completed_rpc":
        value = row["server_metrics"].get("cpu", {}).get("value")
        return value and value["cpu_ns_per_completed_rpc"]
    if field == "client_cpu_ns_per_completed_rpc":
        return row["client_cpu"]["cpu_ns_per_completed_rpc"]
    if "last_memory" not in row["server_metrics"]:
        return None
    return ex.memory_value(row, "status", "VmRSS") if field == "rss_bytes" else ex.memory_value(row, "rollup", "Pss")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--core-binary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    inputs = ex.h2_profile_inputs(args.binary.resolve(), args.core_binary.resolve(), Path(__file__).resolve())
    args.output.mkdir()
    masks = ex.placements(sorted(os.sched_getaffinity(0)), "both")
    rows = []
    for rep in range(ex.REPS):
        for name, mask in masks.items():
            for core in ([False, True] if rep % 2 == 0 else [True, False]):
                row = run((args.core_binary if core else args.binary).resolve(), core, False,
                          args.output / f"{name}-{rep}-{int(core)}", name, mask)
                rows.append(dict(row, repetition=rep))
    normal_socket_observations = ex.require_normal_h2_socket_observations(rows)
    target = run(args.core_binary.resolve(), True, True, args.output / "target", "shared", masks["shared"])
    comparisons = {}
    fields = ("rpcs_per_second_including_connections", "rpc_status_roundtrip_p99_ns", "server_cpu_ns_per_completed_rpc",
              "client_cpu_ns_per_completed_rpc", "rss_bytes", "pss_bytes")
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
    if ex.h2_profile_inputs(args.binary.resolve(), args.core_binary.resolve(), Path(__file__).resolve()) != inputs:
        raise RuntimeError("H2 profiling input files changed")
    report = {"schema_version": 3, "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "h2_completion_phase_policy": ex.H2_COMPLETION_POLICY, "profile_input_files": inputs,
              "h2_socket_correlation_policy": ex.H2_SOCKET_CORRELATION_POLICY,
              "h2_socket_stage_map_sha256": ex.H2_SOCKET_STAGE_MAP_SHA256,
              "normal_socket_observations": normal_socket_observations,
              "toolchain": os.environ.get("RATTLE_COMMIT"), "cpu_model": ex.cpu_model(), "kernel": platform.release(),
              "placements": masks, "samples": rows, "target": target, "paired_by_placement": comparisons}
    (args.output / "grpc-comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"paired": comparisons, "target": target["correlation_checks"], "cases": target["cases"]}, indent=2))


if __name__ == "__main__":
    main()
