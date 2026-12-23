#!/usr/bin/env python3
"""Distinct WebSocket session/message profiling fixture, not HTTP RPS."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import platform
import selectors
import socket
import statistics
import struct
import subprocess
import time

_SPEC = importlib.util.spec_from_file_location("exercise", Path(__file__).resolve().with_name("exercise.py"))
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("profiling exercise unavailable")
ex = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ex)

SESSIONS_PER_CLIENT = 16
MESSAGES_PER_SESSION = 8
TARGET_ECHO = 12
TARGET_IDLE = 8
KEY = b"dGhlIHNhbXBsZSBub25jZQ=="
ACCEPT = b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def recv_exact(conn, count):
    data = bytearray()
    while len(data) < count:
        part = conn.recv(count - len(data))
        if not part:
            raise RuntimeError("truncated WebSocket message")
        data.extend(part)
    return bytes(data)


@contextmanager
def session(port, path=b"/ws"):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(b"GET " + path + b" HTTP/1.1\r\nHost:x\r\nConnection: Upgrade\r\n"
                     b"Upgrade: websocket\r\nSec-WebSocket-Key: " + KEY +
                     b"\r\nSec-WebSocket-Version: 13\r\n\r\n")
        # No buffered overread into the first frame; bounded HTTP header.
        header = bytearray()
        while not header.endswith(b"\r\n\r\n"):
            if len(header) >= 4096:
                raise RuntimeError("oversized upgrade")
            header.extend(recv_exact(conn, 1))
        lines = bytes(header).split(b"\r\n")
        if lines[0] != b"HTTP/1.1 101 Switching Protocols" or not any(
                line.partition(b":")[0].lower() == b"sec-websocket-accept" and line.partition(b":")[2].strip() == ACCEPT for line in lines[1:]):
            raise RuntimeError("upgrade failed")
        yield conn


def frame(opcode, payload, fin=True):
    assert len(payload) <= 65536
    length = len(payload)
    head = bytes([(128 if fin else 0) | opcode])
    if length <= 125:
        head += bytes([128 | length])
    elif length <= 65535:
        head += bytes([128 | 126]) + struct.pack("!H", length)
    else:
        head += bytes([128 | 127]) + struct.pack("!Q", length)
    mask = b"\x12\x34\x56\x78"
    return head + mask + bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))


def expect_frame(conn, opcode, payload):
    flags, code = recv_exact(conn, 2)
    if flags != 128 | opcode or code & 128:
        raise RuntimeError("unexpected server frame")
    length = code
    if length == 126:
        length, = struct.unpack("!H", recv_exact(conn, 2))
    elif length == 127:
        length, = struct.unpack("!Q", recv_exact(conn, 8))
    if length != len(payload) or recv_exact(conn, length) != payload:
        raise RuntimeError("incorrect server frame contents")


def close_session(conn):
    payload = b"\x03\xe8"
    conn.sendall(frame(8, payload))
    expect_frame(conn, 8, payload)
    if conn.recv(1):
        raise RuntimeError("unexpected data after close")


def matched_load(port, client_cpus):
    def client():
        if set(os.sched_getaffinity(0)) != set(client_cpus):
            raise RuntimeError("client affinity mismatch")
        times = []
        for _ in range(SESSIONS_PER_CLIENT):
            with session(port) as conn:
                for index in range(MESSAGES_PER_SESSION):
                    payload = (b"profile-frame-" + bytes([index])) * 8
                    packet = frame(2, payload)
                    begin = time.monotonic_ns()
                    conn.sendall(packet)
                    expect_frame(conn, 2, payload)
                    times.append(time.monotonic_ns() - begin)
                close_session(conn)
        return times
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=ex.CLIENTS) as pool:
        futures = [pool.submit(client) for _ in range(ex.CLIENTS)]
        times = sorted(t for future in futures for t in future.result())
    elapsed = time.monotonic() - start
    return {"sessions": ex.CLIENTS * SESSIONS_PER_CLIENT, "echoed_messages": len(times),
            "elapsed_seconds": elapsed, "messages_per_second_including_sessions": len(times) / elapsed,
            "echo_p99_ns": times[(len(times) * 99 + 99) // 100 - 1]}


def target_load(port, idle):
    for _ in range(TARGET_ECHO):
        with session(port) as conn:
            # Fragmented data, interleaved control frame, then binary and close.
            conn.sendall(frame(1, b"hel", False) + frame(9, b"ping") + frame(0, b"lo"))
            expect_frame(conn, 10, b"ping")
            expect_frame(conn, 1, b"hello")
            payload = bytes(range(256))
            packet = frame(2, payload)
            conn.sendall(packet[:7])
            conn.sendall(packet[7:])
            expect_frame(conn, 2, payload)
            close_session(conn)
    with session(port, b"/ws-overflow") as conn:
        conn.sendall(frame(2, b"x"))
        try:
            if conn.recv(1):
                raise RuntimeError("queue rejection unexpectedly sent queued data")
        except ConnectionResetError:
            pass
    # Hold admitted idle sessions through stop. Their independent HTTP health
    # exchange verifies that the idle sessions have not retained all workers.
    for _ in range(TARGET_IDLE):
        manager = session(port)
        idle.append((manager, manager.__enter__()))
    import http.client
    health = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        health.request("GET", "/fast", headers={"Connection": "close"})
        response = health.getresponse()
        if response.status != 200 or response.read() != b"fast":
            raise RuntimeError("HTTP request during idle WebSocket sessions failed")
    finally:
        health.close()
    return {"echo_sessions": TARGET_ECHO, "echoed_messages": TARGET_ECHO * 2,
            "verified_pongs": TARGET_ECHO, "verified_close_echoes": TARGET_ECHO,
            "queue_rejected_sessions": 1, "idle_sessions_at_stop": TARGET_IDLE, "http_health_responses": 1}


def validate_session_trace(trace, stages, sessions, target):
    if trace is None or set(stages) != set(ex.CORE_NAMES):
        raise RuntimeError("missing core profile")
    meta = trace["metadata"]
    assert meta["recorded"] and not meta["counter_overflow"] and not meta["generation_exhausted"], meta
    assert stages["ws_session"]["calls"] == sessions, stages
    assert stages["ws_release"]["calls"] == sessions, stages
    for name in ("ws_upgrade_write", "ws_turn", "ws_callback", "ws_decoder_feed", "ws_payload_copy",
                 "ws_enqueue", "ws_encode_copy", "ws_flush", "ws_frame_dispatch", "ws_close_frame"):
        assert stages[name]["calls"] > 0, (name, stages)
    assert stages["ws_queue_reject"]["calls"] == (1 if target else 0), stages
    events = {}
    http = {}
    for event in trace["events"]:
        ident = event["correlation"]
        if ident is not None:
            key = (ident["slot"], ident["generation"])
            if ident.get("kind") == "websocket_session":
                assert ident["ordinal"] == 0
                events.setdefault(key, {}).setdefault(event["stage"], []).append(event)
            elif event["stage"] == "exchange":
                http.setdefault(key, []).append(event)
    scopes = callbacks = handoffs = 0
    for key, group in events.items():
        lifetime = group.get("ws_session", [])
        assert len(lifetime) <= 1, group
        if not lifetime:
            continue
        life = lifetime[0]
        scopes += 1
        # The release and turn envelopes can extend beyond logical session
        # disposal. Compare only actions guaranteed to precede that boundary.
        for stage in ("ws_callback", "ws_frame_dispatch", "ws_decoder_feed", "ws_upgrade_write",
                      "ws_payload_copy", "ws_encode_copy", "ws_queue_reject", "ws_close_frame"):
            for action in group.get(stage, []):
                assert life["start_ns"] <= action["start_ns"] and ex.span_end(action) <= ex.span_end(life), (key, stage)
                callbacks += stage == "ws_callback"
        for exchange in http.get(key, []):
            assert ex.span_end(exchange) <= life["start_ns"], (key, exchange, life)
            handoffs += 1
    # Matched cohort selection can legitimately retain no session/callback
    # pair (or lose one side to bounded retention). Aggregate counts still
    # validate the workload; only the separate cohort-one target requires a
    # retained pair, regardless of the paired performance result.
    # Cohort sampling differs between HTTP ordinal1 and WS session ordinal0;
    # only a targeted cohort-one run requires a retained handoff.
    if target:
        assert scopes and callbacks, "no retained session/callback containment pairs"
        assert handoffs and meta["sample_rate"] == 1 and not meta["capacity_dropped"] and not meta["missing_clock"], meta
        assert stages["ws_close_frame"]["calls"] == TARGET_ECHO
        assert stages["ws_callback"]["calls"] >= 4 * TARGET_ECHO + TARGET_IDLE + 2
        assert stages["ws_abort"]["calls"] >= TARGET_IDLE + 1
        assert len(events) + meta["contended_dropped"] >= sessions
    else:
        assert stages["ws_close_frame"]["calls"] == sessions
        assert stages["ws_callback"]["calls"] == sessions * (MESSAGES_PER_SESSION + 2)
    return {"retained_pair_status": "observed" if callbacks else "no_retained_pair",
            "retained_session_identities": len(events), "retained_lifetimes": scopes,
            "callback_inside_lifetime_pairs": callbacks, "http_to_session_handoff_pairs": handoffs}


def run(binary, core, target, directory, placement_name, placement):
    directory.mkdir()
    idle = []
    server = None
    with ex.affinity(placement["client"]), (directory / "stderr.log").open("w") as err:
        try:
            with ex.affinity(placement["server"]):
                server = subprocess.Popen([str(binary)] + (["--trace-all"] if target else []),
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True)
            with selectors.DefaultSelector() as selector:
                selector.register(server.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=10):
                    raise RuntimeError("fixture failed to announce readiness")
                ready = server.stdout.readline().strip().split()
            if len(ready) != 2 or ready[0] != "READY":
                raise RuntimeError("invalid fixture readiness")
            port = int(ready[1])
            initial_affinity = ex.verify_server_affinity(server.pid, placement["server"])
            start_ticks = ex.prof.stat_fields(ex.prof.bounded_text(Path("/proc") / str(server.pid) / "stat", 65536))["start_ticks"]
            sched = ex.prof.schedstats_state(Path("/proc"))
            first = ex.process_endpoint(server.pid, start_ticks, sched["value"] is True)
            client_first = ex.client_usage()
            result = target_load(port, idle) if target else matched_load(port, placement["client"])
            client_last = ex.client_usage()
            last = ex.process_endpoint(server.pid, start_ticks, sched["value"] is True)
            sched_last = ex.prof.schedstats_state(Path("/proc"))
            final_affinity = ex.verify_server_affinity(server.pid, placement["server"])
            metrics = ex.process_metrics(first, last, sched["value"] is True and sched_last["value"] is True, result["echoed_messages"])
            if metrics.get("cpu", {}).get("value") is not None:
                metrics["cpu"]["value"]["cpu_ns_per_echoed_message"] = metrics["cpu"]["value"].pop("cpu_ns_per_request")
            result["server_metrics"] = metrics
            user, system = (b - a for a, b in zip(client_first, client_last, strict=True))
            assert user >= 0 and system >= 0
            result["client_cpu"] = {"user_seconds": user, "system_seconds": system,
                                    "cpu_ns_per_echoed_message": (user + system) * 1e9 / result["echoed_messages"]}
            result["scheduler_control"] = {"first": sched, "last": sched_last}
            result["server_affinity_observed"] = {"first": initial_affinity, "last": final_affinity}
            server.stdin.close()
            server.stdin = None
            stdout, _ = server.communicate(timeout=10)
            if server.returncode:
                raise RuntimeError("WebSocket fixture failed")
            for manager, conn in idle:
                tail = bytearray()
                while True:
                    data = conn.recv(5)
                    if not data:
                        break
                    tail.extend(data)
                    if len(tail) > 4:
                        raise RuntimeError("unexpected idle terminal response")
                if bytes(tail) not in (b"", b"\x88\x02\x03\xe9"):
                    raise RuntimeError("invalid idle terminal response")
            if target:
                result["idle_terminal_verified"] = len(idle)
        finally:
            for manager, _ in idle:
                manager.__exit__(None, None, None)
            if server is not None and server.poll() is None:
                server.kill()
                server.wait()
    timeline = ex.parse_timeline(stdout)
    stages = ex.parse_stages(stdout, "CORE_STAGE", ex.CORE_NAMES)
    if core:
        total = TARGET_ECHO + TARGET_IDLE + 1 if target else result["sessions"]
        result["correlation_checks"] = validate_session_trace(timeline, stages, total, target)
    else:
        assert not stages and timeline is None
    return dict(result, timeline=timeline, core_stages=stages, placement=placement_name, cpu_sets=placement,
                arm="core_instrumented" if core else "baseline")


def metric(row, field):
    if field in row:
        return row[field]
    if field == "server_cpu_ns_per_echoed_message":
        value = row["server_metrics"].get("cpu", {}).get("value")
        return value and value["cpu_ns_per_echoed_message"]
    if field == "client_cpu_ns_per_echoed_message":
        return row["client_cpu"][field.removeprefix("client_")]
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
    for rep in range(ex.REPS):
        for name, mask in masks.items():
            for core in ([False, True] if rep % 2 == 0 else [True, False]):
                row = run((args.core_binary if core else args.binary).resolve(), core, False,
                          args.output / f"{name}-{rep}-{int(core)}", name, mask)
                rows.append(dict(row, repetition=rep))
    target = run(args.core_binary.resolve(), True, True, args.output / "target", "shared", masks["shared"])
    comparisons = {}
    fields = ("messages_per_second_including_sessions", "echo_p99_ns", "server_cpu_ns_per_echoed_message",
              "client_cpu_ns_per_echoed_message", "rss_bytes", "pss_bytes")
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
              "placements": masks, "samples": rows, "target": target, "paired_by_placement": comparisons}
    (args.output / "websocket-comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"paired": comparisons, "target": target["correlation_checks"]}, indent=2))


if __name__ == "__main__":
    main()
