#!/usr/bin/env python3
"""Profile the existing cleartext HTTP/2 wire fixture in distinct stream units."""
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
wire = sibling("http2_wire", HERE.parent.parent / "tests" / "http2_wire.py")
CONNECTIONS_PER_CLIENT = 16
STREAMS_PER_BATCH = 8


def load(port, cpus):
    def client():
        if set(os.sched_getaffinity(0)) != set(cpus):
            raise RuntimeError("load client affinity differs from selected placement")
        durations = []
        ids = list(range(1, STREAMS_PER_BATCH * 2, 2))
        block = wire.request(b"/health")
        frames = b"".join(wire.frame(wire.HEADERS, wire.END | wire.END_HEADERS, sid, block) for sid in ids)
        for _ in range(CONNECTIONS_PER_CLIENT):
            with wire.connect(port, table_zero=True) as conn:
                start = time.monotonic_ns()
                conn.sendall(frames)
                responses = wire.collect(conn, ids, True)
                duration = time.monotonic_ns() - start
                if any(response["status"] != b"200" or response["body"] != b"ok" or not response["end"]
                       for response in responses.values()):
                    raise RuntimeError("invalid multiplex response")
                durations.append(duration)
        return durations
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=ex.CLIENTS) as pool:
        futures = [pool.submit(client) for _ in range(ex.CLIENTS)]
        times = sorted(n for future in futures for n in future.result())
    elapsed = time.monotonic() - start
    streams = len(times) * STREAMS_PER_BATCH
    return {"connections": len(times), "completed_streams": streams, "multiplex_batches": len(times),
            "elapsed_seconds": elapsed, "streams_per_second_including_connections": streams / elapsed,
            "batch_p99_ns": times[(len(times) * 99 + 99) // 100 - 1]}


def ping(conn, opaque):
    wire.send(conn, wire.PING, 0, 0, opaque)
    assert wire.receive(conn) == (wire.PING, wire.ACK, 0, opaque)


def queued_cancellation(port):
    """Four gated callbacks precede four queued health streams.

    The owner parses HEADERS, submits ready work, then writes PING ACK. The
    ACK after the queued requests establishes successful owner progress; FIFO
    and four occupied/dequeueable blockers precede the four queued requests.
    Another ACK after resets observes the subsequent owner turn and prune
    before the blocker callbacks are released. Actual terminal wait spans
    validate the queue outcome, not the ACK alone.
    """
    with wire.connect(port) as conn:
        blockers = (1, 3, 5, 7)
        queued = (9, 11, 13, 15)
        start = time.monotonic()
        for sid in blockers[:3]:
            wire.send(conn, wire.HEADERS, wire.END | wire.END_HEADERS, sid, wire.request(b"/cancel"))
        # The preceding existing cancellation scenario has observed 2:2.
        # With one worker spare, confirm three new callbacks actually started.
        wire.observe(port, b"5:2")
        wire.send(conn, wire.HEADERS, wire.END | wire.END_HEADERS, blockers[3], wire.request(b"/cancel"))
        ping(conn, b"blockers")
        for sid in queued:
            wire.send(conn, wire.HEADERS, wire.END | wire.END_HEADERS, sid, wire.request(b"/health"))
        ping(conn, b"queued!!")
        for sid in queued:
            wire.send(conn, wire.RST, 0, sid, b"\x00\x00\x00\x08")
        ping(conn, b"cancel!!")
        ping(conn, b"pruned!!")
        # No blocker is allowed to reach its existing 30-second deadline.
        assert time.monotonic() - start < 10, "queued-cancellation fixture exceeded its bounded witness interval"
        for sid in blockers:
            wire.send(conn, wire.RST, 0, sid, b"\x00\x00\x00\x08")
        ping(conn, b"released")


def targeted(port, server):
    cases = {}
    for case in (wire.health, wire.padded_echo, wire.slow_stream, wire.invalid_length_isolated,
                 wire.trailers, wire.cooperative_cancellation, queued_cancellation, wire.malformed_sequence):
        case(port)
        cases[case.__name__] = "passed"
    cases["curl"] = wire.curl_probe(port)
    wire.drain(port, server)
    cases["drain"] = "passed"
    return {"cases": cases, "queued_cancellation_attempts": 4,
            "scope": "targeted existing raw/curl scenarios; not a matched performance sample"}


def validate(trace, stages, target, streams=None, connections=None):
    if trace is None or set(stages) != set(ex.CORE_NAMES):
        raise RuntimeError("missing core profile")
    ex.require_h2_completion_policy(trace)
    socket_observations = ex.h2_connection_socket_observations(trace)
    meta = trace["metadata"]
    assert meta["recorded"] and not meta["counter_overflow"] and not meta["generation_exhausted"], meta
    for stage in stages.values():
        assert stage["selected"] == (stage["calls"] + 15) // 16, stage
        assert stage["measured"] + stage["missing_clock"] == stage["selected"]
    for name in ("h2_connection", "h2_owner_read", "h2_owner_write", "h2_preface", "h2_frame_receive", "h2_frame_decode",
                 "h2_hpack_push", "h2_hpack_encode", "h2_ready", "h2_work_take", "h2_queue_wait", "h2_worker_run",
                 "h2_completion", "h2_header_output", "h2_data_output", "h2_wire_encode", "h2_write_progress", "h2_stream_finished"):
        assert stages[name]["calls"] > 0, (name, stages)
    if target:
        for name in ("h2_zero_allowance", "h2_window_update", "h2_receive_credit", "h2_credit_written", "h2_body_copy",
                     "h2_trailer_output", "h2_stream_reset", "h2_stream_discard", "h2_drain", "h2_connection_fail"):
            assert stages[name]["calls"] > 0, (name, stages)
    else:
        assert stages["h2_connection"]["calls"] == connections
        for name in ("h2_queue_wait", "h2_worker_run", "h2_completion", "h2_stream_finished"):
            assert stages[name]["calls"] == streams, (name, stages)
    conn = {}
    stream = {}
    for event in trace["events"]:
        ident = event["correlation"]
        if ident is None:
            continue
        key = (ident["slot"], ident["generation"])
        if ident.get("kind") == "http2_connection":
            assert ident["stream_id"] == 0 and "ordinal" not in ident
            conn.setdefault(key, {}).setdefault(event["stage"], []).append(event)
        elif ident.get("kind") == "http2_stream":
            assert 0 < ident["stream_id"] <= 0x7fff_ffff and "ordinal" not in ident
            stream.setdefault((*key, ident["stream_id"]), {}).setdefault(event["stage"], []).append(event)
        else:
            raise RuntimeError("H2-only fixture mislabeled a correlated identity")
    connections_seen = 0
    queue_worker = handler_worker = worker_completion = frame_lifetime = 0
    terminals = 0
    intended_terminal = {}
    for group in conn.values():
        lifetime = group.get("h2_connection", [])
        assert len(lifetime) <= 1, group
        connections_seen += len(lifetime)
    for key, group in stream.items():
        waits = group.get("h2_queue_wait", [])
        workers = group.get("h2_worker_run", [])
        completions = group.get("h2_completion", [])
        assert len(waits) <= 1 and len(workers) <= 1 and len(completions) <= 1, (key, group)
        if waits:
            if waits[0]["completion"] == "terminal":
                assert not workers and not group.get("handler") and not completions, (key, group)
                terminals += 1
                if key[2] in (9, 11, 13, 15):
                    intended_terminal[key[:2]] = intended_terminal.get(key[:2], 0) + 1
            elif workers:
                assert ex.span_end(waits[0]) <= workers[0]["start_ns"], (key, group)
                queue_worker += 1
        for handler in group.get("handler", []):
            if workers:
                assert workers[0]["start_ns"] <= handler["start_ns"] and ex.span_end(handler) <= ex.span_end(workers[0]), (key, group)
                handler_worker += 1
        if workers and completions:
            assert ex.span_end(workers[0]) <= completions[0]["start_ns"], (key, group)
            worker_completion += 1
        life = conn.get(key[:2], {}).get("h2_connection", [])
        if life:
            # Work/completion and queued disposal may outlive the socket.
            # Only actual owner frame processing is inside its session life.
            for event in group.get("h2_frame_receive", []):
                assert life[0]["start_ns"] <= event["start_ns"] and ex.span_end(event) <= ex.span_end(life[0]), (key, life, event)
                frame_lifetime += 1
    outcomes = trace["h2_queue_outcomes"]
    checked_queued = 0
    if target:
        assert meta["sample_rate"] == 1 and not meta["capacity_dropped"] and not meta["missing_clock"], meta
        assert connections_seen and frame_lifetime and queue_worker and handler_worker and worker_completion and terminals
        assert len(intended_terminal) == 1, intended_terminal
        owner, intended = next(iter(intended_terminal.items()))
        assert 0 < intended <= 4, intended_terminal
        assert intended + meta["contended_dropped"] >= 4, (intended_terminal, meta)
        # Identify this target connection from a retained terminal wait.
        # Check every retained intended stream on it, even when its own
        # wait span was dropped by the non-waiting writer gate.
        for sid in (9, 11, 13, 15):
            group = stream.get((*owner, sid))
            if group:
                assert not group.get("h2_worker_run") and not group.get("handler") and not group.get("h2_completion"), (owner, sid, group)
                waits = group.get("h2_queue_wait", [])
                assert all(wait["completion"] == "terminal" for wait in waits), (owner, sid, waits)
                checked_queued += 1
    else:
        assert outcomes["terminal"]["count"] == 0, outcomes
    return {"retained_pair_status": "observed" if queue_worker else "no_retained_pair",
            "socket_observations": socket_observations,
            "retained_connection_identities": len(conn), "retained_connection_lifetimes": connections_seen,
            "retained_stream_identities": len(stream), "queue_worker_pairs": queue_worker,
            "handler_worker_pairs": handler_worker, "worker_completion_pairs": worker_completion,
            "owner_frame_inside_connection_lifetime_pairs": frame_lifetime,
            "retained_terminal_queue_waits": terminals,
            "retained_target_queued_terminal_streams": max(intended_terminal.values(), default=0),
            "retained_target_queued_ids_without_worker_handler_or_completion": checked_queued}


def run(binary, core, target, directory, placement_name, placement):
    directory.mkdir()
    process = None
    with ex.affinity(placement["client"]), (directory / "stderr.log").open("w") as err:
        try:
            with ex.affinity(placement["server"]):
                process = subprocess.Popen([str(binary)] + (["--trace-all"] if target else []),
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err)
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=10):
                    raise RuntimeError("H2 fixture failed to announce readiness")
                ready = process.stdout.readline().decode().strip().split()
            if len(ready) != 2 or ready[0] != "READY":
                raise RuntimeError("invalid H2 fixture readiness")
            port = int(ready[1])
            initial_affinity = ex.verify_server_affinity(process.pid, placement["server"])
            if target:
                result = targeted(port, process)
            else:
                start_ticks = ex.prof.stat_fields(ex.prof.bounded_text(Path("/proc") / str(process.pid) / "stat", 65536))["start_ticks"]
                sched = ex.prof.schedstats_state(Path("/proc"))
                first = ex.process_endpoint(process.pid, start_ticks, sched["value"] is True)
                client_first = ex.client_usage()
                result = load(port, placement["client"])
                client_last = ex.client_usage()
                last = ex.process_endpoint(process.pid, start_ticks, sched["value"] is True)
                sched_last = ex.prof.schedstats_state(Path("/proc"))
                metrics = ex.process_metrics(first, last, sched["value"] is True and sched_last["value"] is True, result["completed_streams"])
                if metrics.get("cpu", {}).get("value") is not None:
                    metrics["cpu"]["value"]["cpu_ns_per_completed_stream"] = metrics["cpu"]["value"].pop("cpu_ns_per_request")
                result["server_metrics"] = metrics
                user, system = (b - a for a, b in zip(client_first, client_last, strict=True))
                assert user >= 0 and system >= 0
                result["client_cpu"] = {"user_seconds": user, "system_seconds": system,
                                        "cpu_ns_per_completed_stream": (user + system) * 1e9 / result["completed_streams"]}
                result["scheduler_control"] = {"first": sched, "last": sched_last}
                result["server_affinity_observed"] = {"first": initial_affinity, "last": ex.verify_server_affinity(process.pid, placement["server"])}
            if target:
                result["server_affinity_observed"] = {"first": initial_affinity}
            process.stdin.close()
            process.stdin = None
            stdout, _ = process.communicate(timeout=10)
            if process.returncode:
                raise RuntimeError("H2 fixture failed")
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
    timeline = ex.parse_timeline(stdout.decode())
    stages = ex.parse_stages(stdout.decode(), "CORE_STAGE", ex.CORE_NAMES)
    if core:
        result["correlation_checks"] = validate(timeline, stages, target, result.get("completed_streams"), result.get("connections"))
    else:
        assert not stages and timeline is None
    return dict(result, timeline=timeline, core_stages=stages, placement=placement_name, cpu_sets=placement,
                arm="core_instrumented" if core else "baseline")


def metric(row, field):
    if field in row:
        return row[field]
    if field == "server_cpu_ns_per_completed_stream":
        value = row["server_metrics"].get("cpu", {}).get("value")
        return value and value["cpu_ns_per_completed_stream"]
    if field == "client_cpu_ns_per_completed_stream":
        return row["client_cpu"]["cpu_ns_per_completed_stream"]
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
    fields = ("streams_per_second_including_connections", "batch_p99_ns", "server_cpu_ns_per_completed_stream",
              "client_cpu_ns_per_completed_stream", "rss_bytes", "pss_bytes")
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
    (args.output / "http2-comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"paired": comparisons, "target": target["correlation_checks"], "cases": target["cases"]}, indent=2))


if __name__ == "__main__":
    main()
