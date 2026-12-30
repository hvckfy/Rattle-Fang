#!/usr/bin/env python3
"""Exercise the optional profiler on a proof-enabled Fang fixture in hosted Linux CI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import importlib.util
import hashlib
import os
import platform
import resource
import json
from pathlib import Path
import selectors
import select
import socket
import statistics
import subprocess
import sys
import time

# Isolated Python mode does not put the script directory on sys.path.
# Load only the exact sibling observer, not ambient/user module search paths.
_OBSERVER_SPEC = importlib.util.spec_from_file_location("fang_prof", Path(__file__).resolve().with_name("fang_prof.py"))
if _OBSERVER_SPEC is None or _OBSERVER_SPEC.loader is None:
    raise RuntimeError("profiling observer source unavailable")
prof = importlib.util.module_from_spec(_OBSERVER_SPEC)
_OBSERVER_SPEC.loader.exec_module(prof)

CLIENTS = 4
PER_CLIENT = 256
REPS = 3
WORKLOADS = ("wait", "cpu", "buffer", "defer")


def expected(workload):
    if workload == "wait":
        return b"wait"
    if workload == "buffer":
        return b"x" * 65536
    if workload == "defer":
        return b"defer"
    value = len("/cpu")
    mask = (1 << 64) - 1
    for _ in range(100_000):
        value = ((((value << 7) | (value >> 57)) & mask) * 3 + 1) & mask
    return value.to_bytes(8, "little")


def timed_load(client, clients):
    """Run `client` in each thread and stop the clock after the last one, before anything is sorted."""
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=clients) as executor:
        results = [future.result() for future in [executor.submit(client) for _ in range(clients)]]
    return results, time.monotonic() - start


def p99(values):
    ordered = sorted(values)
    return ordered[(len(ordered) * 99 + 99) // 100 - 1]


def load(port, workload, client_cpus, payload):
    def client():
        if set(os.sched_getaffinity(0)) != set(client_cpus):
            raise RuntimeError("load client affinity differs from selected placement")
        durations = []
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            for index in range(PER_CLIENT):
                begin = time.monotonic_ns()
                connection.request("POST" if workload == "buffer" else "GET", "/" + workload,
                                   body=b"b" * 16384 if workload == "buffer" else None,
                                   headers={"Connection": "close" if (index + 1) % 16 == 0 else "keep-alive"})
                response = connection.getresponse()
                if response.status != 200 or response.getheader("X-Profile-Fixture") != "yes" or response.read() != payload:
                    raise RuntimeError("incorrect response")
                durations.append(time.monotonic_ns() - begin)
        finally:
            connection.close()
        return durations
    results, elapsed = timed_load(client, CLIENTS)
    durations = [n for result in results for n in result]
    return {"requests": len(durations), "elapsed_seconds": elapsed,
            "requests_per_second": len(durations) / elapsed,
            "p99_ns": p99(durations)}


def parse_stages(stdout, prefix, names):
    stages = {}
    for line in stdout.splitlines():
        if line.startswith(prefix + " "):
            _, name, *numbers = line.split()
            if name not in names or name in stages:
                raise RuntimeError("invalid stage")
            stages[name] = dict(zip(("calls", "selected", "measured", "missing_clock",
                                     "total_ns", "max_ns", "observed_bytes"), map(int, numbers), strict=True))
    return stages


CORE_NAMES = ('head_buffer', 'body_read', 'socket_fill', 'socket_write', 'route_lookup', 'dispatch',
              'pre_middleware', 'post_middleware', 'context_pre', 'handler', 'serialize', 'readiness',
              'socket_receive', 'socket_body_read', 'worker_wait', 'admission', 'slot_claim', 'body_reservation',
              'park', 'release', 'finish', 'suspend', 'resume', 'exchange',
              'accept_call', 'watch_join', 'watch_leave', 'epoll_ctl_add', 'epoll_ctl_mod',
              'epoll_ctl_del', 'socket_peek', 'socket_send', 'deferred_buffer_copy', 'deferred_buffer_restore',
              'deferred_wait', 'deferred_callback', 'ws_session', 'ws_upgrade_write', 'ws_turn', 'ws_release',
              'ws_decoder_feed', 'ws_flush', 'ws_frame_dispatch', 'ws_abort', 'ws_enqueue', 'ws_callback',
              'ws_payload_copy', 'ws_queue_reject', 'ws_queue_copy', 'ws_encode_copy', 'ws_backpressure_tail',
              'ws_close_frame', 'ws_send_would_block',
              'h2_connection', 'h2_owner_read', 'h2_owner_write', 'h2_owner_submit', 'h2_owner_tick', 'h2_owner_arm', 'h2_owner_error', 'h2_input_copy', 'h2_preface', 'h2_frame_length', 'h2_frame_receive', 'h2_frame_decode', 'h2_hpack_push', 'h2_hpack_encode', 'h2_body_copy', 'h2_ready', 'h2_work_take', 'h2_queue_wait', 'h2_worker_run', 'h2_completion', 'h2_header_output', 'h2_data_output', 'h2_trailer_output', 'h2_zero_allowance', 'h2_wire_encode', 'h2_write_progress', 'h2_receive_credit', 'h2_window_update', 'h2_credit_written', 'h2_stream_reset', 'h2_stream_discard', 'h2_stream_finished', 'h2_drain', 'h2_connection_fail',
              'tls_reserve', 'tls_reserve_refused', 'tls_permit_hold', 'tls_accept_wait', 'tls_accept_call', 'tls_accept_poll', 'tls_accept_sleep', 'tls_connection', 'tls_context_new', 'tls_context_dispose', 'tls_reload', 'tls_context_lock', 'tls_session_create', 'tls_handshake_call', 'tls_handshake_ok', 'tls_handshake_error', 'tls_read_call', 'tls_read_eof', 'tls_read_error', 'tls_write_call', 'tls_write_error', 'tls_shutdown_call', 'tls_shutdown_ok', 'tls_shutdown_error', 'tls_close_ffi', 'tls_socket_drop', 'tls_outcome_served', 'tls_outcome_rejected', 'tls_outcome_exchange_failed', 'tls_outcome_cancelled', 'tls_exchange', 'tls_idle_read', 'tls_body_copy', 'h2_terminal_trailer_written',
              'grpc_dispatch', 'grpc_header_check', 'grpc_method_lookup', 'grpc_method_reject', 'grpc_media_reject', 'grpc_header_budget_reject', 'grpc_admission', 'grpc_admission_error', 'grpc_timeout_parse', 'grpc_metadata', 'grpc_metadata_field', 'grpc_check', 'grpc_deadline_observed', 'grpc_cancel_observed', 'grpc_clock_error', 'grpc_envelope_decode', 'grpc_decode_error', 'grpc_payload_borrow', 'grpc_handler', 'grpc_envelope_encode', 'grpc_encode_error', 'grpc_envelope_copy', 'grpc_draft', 'grpc_draft_ok', 'grpc_draft_deadline', 'grpc_draft_cancelled', 'grpc_draft_error', 'grpc_proto_decode', 'grpc_proto_encode')

PRE_WAIT_VOCABULARY = frozenset(CORE_NAMES)
WAIT_NAMES = ("timer_create", "timer_arm", "timer_read", "claim_slot_lock",
              "take_room_lock", "join_watch_lock", "leave_watch_lock", "deferred_reserve",
              "deferred_refund", "timer_resume_drop")
CORE_NAMES += WAIT_NAMES
WS_NAMES = frozenset(name for name in CORE_NAMES if name.startswith("ws_"))
# These shared wrappers can run under either ownership context.
WS_SHARED_NAMES = frozenset(("socket_write", "socket_receive", "socket_send", "park", "release", "finish",
                             "epoll_ctl_add", "epoll_ctl_mod", "epoll_ctl_del"))
H2_NAMES = frozenset(name for name in CORE_NAMES if name.startswith("h2_"))
H2_COMPLETION_POLICY = "h2_completion_attempt_v2"
H2_SOCKET_CORRELATION_POLICY = "h2_connection_socket_observation_v1"
H2_SOCKET_STAGE_MAP_SHA256 = "3371831c77dc71f363f2b3e638c94b4809c6f9405f0b1d18d18905e50d631f0e"
H2_SOCKET_PEEK_STAGE = 17
TLS_NAMES = frozenset(name for name in CORE_NAMES if name.startswith("tls_"))
GRPC_NAMES = frozenset(name for name in CORE_NAMES if name.startswith("grpc_"))
GRPC_H2_ADDITION = frozenset(("h2_terminal_trailer_written",))
PRE_GRPC_VOCABULARY = PRE_WAIT_VOCABULARY - GRPC_NAMES - GRPC_H2_ADDITION
PRE_TLS_VOCABULARY = PRE_GRPC_VOCABULARY - TLS_NAMES
# Exact known eight-field vocabularies from the deferred-only and WebSocket
# releases. Earlier shapes without completion disposition are not this format.
LEGACY_CORE_NAMES = tuple(name for name in CORE_NAMES if name in PRE_TLS_VOCABULARY - H2_NAMES)
LEGACY_HTTP_DEFERRED_NAMES = tuple(name for name in LEGACY_CORE_NAMES if name not in WS_NAMES)
LEGACY_VOCABULARIES = (frozenset(LEGACY_HTTP_DEFERRED_NAMES), frozenset(LEGACY_CORE_NAMES))
H2_STREAM_ONLY = frozenset(("h2_body_copy", "h2_ready", "h2_work_take", "h2_queue_wait", "h2_worker_run",
                           "h2_completion", "h2_header_output", "h2_data_output", "h2_trailer_output", "h2_zero_allowance",
                           "h2_hpack_push", "h2_hpack_encode",
                           "h2_stream_reset", "h2_stream_discard", "h2_stream_finished", "h2_terminal_trailer_written"))
H2_CONNECTION_ONLY = frozenset(("h2_connection", "h2_owner_read", "h2_owner_write", "h2_owner_submit",
                               "h2_owner_tick", "h2_owner_arm", "h2_owner_error", "h2_input_copy",
                               "h2_preface", "h2_frame_length", "h2_drain", "h2_connection_fail"))
H2_CONNECTION_SHARED = frozenset(("socket_receive", "socket_send", "epoll_ctl_add", "epoll_ctl_mod", "epoll_ctl_del"))
H2_SHARED_NAMES = H2_CONNECTION_SHARED | frozenset(("body_reservation", "route_lookup", "dispatch",
                                                   "pre_middleware", "post_middleware", "context_pre", "handler"))
# Only actual connection-owned or attempted request phases are correlated.
TLS_CONNECTION_ONLY = frozenset(("tls_connection", "tls_context_lock", "tls_session_create", "tls_handshake_call",
                                 "tls_handshake_ok", "tls_handshake_error", "tls_shutdown_call", "tls_shutdown_ok",
                                 "tls_shutdown_error", "tls_outcome_served", "tls_outcome_rejected",
                                 "tls_outcome_exchange_failed", "tls_outcome_cancelled", "tls_idle_read"))
TLS_REQUEST_ONLY = frozenset(("tls_exchange", "tls_body_copy"))
TLS_UNOWNED_ONLY = frozenset(("tls_reserve", "tls_reserve_refused", "tls_permit_hold", "tls_accept_wait",
                              "tls_accept_call", "tls_accept_poll", "tls_accept_sleep"))
TLS_REQUEST_SHARED = frozenset(("head_buffer", "body_read", "socket_fill", "socket_body_read", "route_lookup",
                                "dispatch", "pre_middleware", "post_middleware", "context_pre", "handler",
                                "serialize", "body_reservation"))


MAX_TRACE = 65536
MAX_U64 = (1 << 64) - 1


LOGICAL_NAMES = ("budget_acquire", "budget_refuse", "budget_release", "budget_noop",
                 "unbudgeted_noop", "unbudgeted_grow", "unbudgeted_drop",
                 "body_initial_resize", "body_grow_resize", "chunk_growth",
                 "body_buffer_copy", "serialized_output", "serialized_body_copy")


def parse_logical(stdout):
    counters = {}
    for line in stdout.splitlines():
        if line.startswith("LOGICAL_COUNTER "):
            parts = line.split()
            if len(parts) != 8 or parts[1] not in LOGICAL_NAMES or parts[1] in counters:
                raise RuntimeError("invalid logical counter vocabulary or width")
            try:
                values = [int(value) for value in parts[2:]]
            except ValueError as error:
                raise RuntimeError("invalid logical counter number") from error
            if any(value < 0 or value > 2**64 - 1 for value in values) or values[-1] not in (0, 1):
                raise RuntimeError("invalid logical counter value")
            row = dict(zip(("calls", "before_bytes_sum", "after_bytes_sum", "logical_bytes",
                            "dropped_calls", "overflow"), values, strict=True))
            if not row["overflow"] and row["calls"] == 0 and any(row[key] for key in
                    ("before_bytes_sum", "after_bytes_sum", "logical_bytes")):
                raise RuntimeError("nonzero logical observations without recorded calls")
            if not row["overflow"]:
                name = parts[1]
                before, after, size = row["before_bytes_sum"], row["after_bytes_sum"], row["logical_bytes"]
                valid = True
                if name == "budget_acquire":
                    valid = before - after == size
                elif name == "budget_refuse":
                    valid = before == after
                elif name in ("budget_noop", "unbudgeted_noop"):
                    valid = before == after and size <= before
                elif name == "unbudgeted_drop":
                    valid = before == size and after == 0
                elif name in ("body_buffer_copy", "serialized_output"):
                    valid = before == 0 and after == size
                else:
                    valid = after - before == size
                if not valid:
                    raise RuntimeError("inconsistent logical counter arithmetic")
            row["complete"] = not row["dropped_calls"] and not row["overflow"]
            counters[parts[1]] = row
    if not counters:
        return None
    if set(counters) != set(LOGICAL_NAMES):
        raise RuntimeError("incomplete logical counter vocabulary")
    return {"scope": "all-event logical operation totals; no heap or physical allocation accounting",
            "complete": all(row["complete"] for row in counters.values()), "counters": counters}


def trace_distribution(events):
    return {**duration_distribution(event["duration_ns"] for event in events),
            "correlated_count": sum(event["correlation"] is not None for event in events)}


def duration_distribution(durations):
    values = sorted(durations)
    count = len(values)
    result = {"count": count, "total_ns": sum(values)}
    for label, per_mille in (("p50_ns", 500), ("p95_ns", 950), ("p99_ns", 990), ("p999_ns", 999)):
        result[label] = values[(count * per_mille + 999) // 1000 - 1] if count else None
    return result


def numeric_fields(line, count):
    parts = line.split()
    if len(parts) != count or any(not part.isascii() or not part.isdecimal() or len(part) > 20 for part in parts):
        raise RuntimeError("invalid timeline numeric fields")
    values = [int(part) for part in parts]
    if any(v > MAX_U64 for v in values):
        raise RuntimeError("timeline number exceeds u64")
    return values


def parse_timeline(stdout):
    names = {}
    meta = None
    events = []
    row_width = None
    phase_policy = None
    socket_policy = None
    for line in stdout.splitlines():
        if line.startswith("TRACE_STAGE "):
            parts = line.split()
            if len(parts) != 3:
                raise RuntimeError("invalid timeline vocabulary")
            stage, = numeric_fields(parts[1], 1)
            name = parts[2]
            if stage >= len(CORE_NAMES) or stage in names or name in names.values() or name not in CORE_NAMES:
                raise RuntimeError("invalid timeline stage")
            names[stage] = name
        elif line.startswith("TRACE_PHASE_POLICY"):
            if (phase_policy is not None or meta is not None
                    or line != f"TRACE_PHASE_POLICY {H2_COMPLETION_POLICY}"
                    or frozenset(names.values()) != frozenset(CORE_NAMES)
                    or set(names) != set(range(len(names)))):
                raise RuntimeError("invalid timeline phase policy")
            phase_policy = H2_COMPLETION_POLICY
        elif line.startswith("TRACE_CORRELATION_POLICY"):
            if (socket_policy is not None or meta is not None or phase_policy != H2_COMPLETION_POLICY
                    or line != f"TRACE_CORRELATION_POLICY {H2_SOCKET_CORRELATION_POLICY} {H2_SOCKET_STAGE_MAP_SHA256}"
                    or frozenset(names.values()) != frozenset(CORE_NAMES)
                    or set(names) != set(range(len(names)))):
                raise RuntimeError("invalid H2 socket correlation policy")
            stage_map = "".join(f"{index} {names[index]}\n" for index in range(len(names)))
            if (hashlib.sha256(stage_map.encode("ascii")).hexdigest() != H2_SOCKET_STAGE_MAP_SHA256
                    or names.get(H2_SOCKET_PEEK_STAGE) != "socket_peek"):
                raise RuntimeError("invalid H2 socket correlation stage map")
            socket_policy = H2_SOCKET_CORRELATION_POLICY
        elif line.startswith("TRACE_META "):
            if meta is not None:
                raise RuntimeError("duplicate timeline metadata")
            values = numeric_fields(line[len("TRACE_META "):], 8)
            meta = dict(zip(("sample_rate", "capacity", "recorded", "capacity_dropped", "missing_clock",
                             "contended_dropped", "counter_overflow", "generation_exhausted"), values, strict=True))
            if not (1 <= meta["sample_rate"] <= MAX_TRACE and 1 <= meta["capacity"] <= MAX_TRACE
                    and meta["recorded"] <= meta["capacity"] and meta["counter_overflow"] in (0, 1)
                    and meta["generation_exhausted"] in (0, 1)):
                raise RuntimeError("invalid timeline bounds")
        elif line.startswith("TRACE_EVENT "):
            if meta is None or len(events) >= meta["capacity"]:
                raise RuntimeError("timeline exceeds capacity or lacks metadata")
            fields = line[len("TRACE_EVENT "):]
            count = len(fields.split())
            if count not in (8, 9) or (row_width is not None and row_width != count):
                raise RuntimeError("invalid or mixed timeline identity shape")
            row_width = count
            values = numeric_fields(fields, count)
            stage, slot, generation, ordinal, start, duration, logical_bytes, completion = values[:8]
            # Historical HTTP/WS profiles used an implicit domain. Never infer
            # HTTP/2 from a legacy record or from the numeric identifier alone.
            domain = values[8] if count == 9 else (0 if generation == 0 else 2 if ordinal == 0 else 1)
            if stage not in names or domain not in (0, 1, 2, 3, 4, 5, 6, 7):
                raise RuntimeError("invalid timeline correlation")
            name = names[stage]
            # One prospective generated socket observation, never shared with H2 streams.
            connection_peek = (socket_policy == H2_SOCKET_CORRELATION_POLICY and count == 9
                               and stage == H2_SOCKET_PEEK_STAGE and name == "socket_peek"
                               and domain == 3 and ordinal == 0 and generation != 0
                               and logical_bytes == 1 and completion == 0)
            if ((domain == 0 and (generation != 0 or slot != 0 or ordinal != 0))
                    or (domain != 0 and generation == 0)
                    or (domain == 1 and (ordinal == 0 or name in WS_NAMES | H2_NAMES | TLS_NAMES | GRPC_NAMES))
                    or (domain == 2 and (ordinal != 0 or name not in WS_NAMES | WS_SHARED_NAMES))
                    or (domain == 3 and (ordinal != 0 or (name not in ((H2_NAMES - H2_STREAM_ONLY) | H2_CONNECTION_SHARED)
                                                          and not connection_peek)))
                    or (domain == 4 and (not 0 < ordinal <= 0x7fff_ffff or name not in (H2_NAMES - H2_CONNECTION_ONLY) | H2_SHARED_NAMES))
                    or (domain == 5 and (slot != 0 or ordinal != 0 or name not in TLS_NAMES - TLS_REQUEST_ONLY - TLS_UNOWNED_ONLY))
                    or (domain == 6 and (slot != 0 or not 1 <= ordinal <= 100
                                         or name not in (TLS_NAMES - TLS_CONNECTION_ONLY - TLS_UNOWNED_ONLY) | TLS_REQUEST_SHARED))
                    or (domain == 7 and (not 0 < ordinal <= 0x7fff_ffff or name not in GRPC_NAMES))):
                if socket_policy is not None and name == "socket_peek":
                    raise RuntimeError("invalid timeline correlation: current socket observation")
                raise RuntimeError("invalid timeline correlation")
            wait = name in ("deferred_wait", "h2_queue_wait")
            if (wait and completion not in (1, 2)) or (not wait and completion != 0):
                raise RuntimeError("invalid timeline completion disposition")
            identity = None if domain == 0 else {"slot": slot, "generation": generation, "ordinal": ordinal}
            if domain == 2:
                identity["kind"] = "websocket_session"
            elif domain in (3, 4):
                identity = {"slot": slot, "generation": generation,
                            "kind": "http2_connection" if domain == 3 else "http2_stream",
                            "stream_id": ordinal}
            elif domain in (5, 6):
                identity["kind"] = "tls_connection" if domain == 5 else "tls_request"
            elif domain == 7:
                identity = {"slot": slot, "generation": generation, "kind": "grpc_call", "stream_id": ordinal}
            outcomes = (None, "dequeued", "terminal") if name == "h2_queue_wait" else (None, "resumed", "terminal")
            events.append({"stage": name, "correlation": identity,
                           "start_ns": start, "duration_ns": duration, "logical_bytes": logical_bytes,
                           "completion": outcomes[completion]})
    if meta is None:
        if names or events or phase_policy is not None or socket_policy is not None:
            raise RuntimeError("timeline lacks metadata")
        return None
    vocabulary = frozenset(names.values())
    legacy = vocabulary in LEGACY_VOCABULARIES
    previous = vocabulary == PRE_TLS_VOCABULARY
    previous_tls = vocabulary == PRE_GRPC_VOCABULARY
    current = vocabulary in (PRE_WAIT_VOCABULARY, frozenset(CORE_NAMES))
    if (not (legacy or previous or previous_tls or current) or set(names) != set(range(len(names)))
            or (legacy and row_width not in (None, 8))
            or ((current or previous or previous_tls) and row_width not in (None, 9))
            or (previous and any((event["correlation"] or {}).get("kind") in ("tls_connection", "tls_request") for event in events))
            or len(events) != meta["recorded"]):
        raise RuntimeError("incomplete or incompatible timeline vocabulary")
    meta["selected_outcomes"] = None if meta["counter_overflow"] else sum(meta[key] for key in
        ("recorded", "capacity_dropped", "missing_clock", "contended_dropped"))
    # Do not synthesize zero observations for stages absent in a historical vocabulary.
    groups = {name: [] for name in CORE_NAMES if name in vocabulary}
    for event in events:
        groups[event["stage"]].append(event)
    result = {"metadata": meta, "clock": "process-local monotonic ns relative to trace initialization",
              "events": events, "stages": {name: trace_distribution(group) for name, group in groups.items()},
              "deferred_wait_outcomes": {outcome: trace_distribution([event for event in groups["deferred_wait"]
                  if event["completion"] == outcome]) for outcome in ("resumed", "terminal")}}
    if "h2_queue_wait" in groups:
        result["h2_queue_outcomes"] = {outcome: trace_distribution([event for event in groups["h2_queue_wait"]
            if event["completion"] == outcome]) for outcome in ("dequeued", "terminal")}
        result["h2_completion_phase_policy"] = phase_policy
    if socket_policy is not None:
        result["h2_socket_correlation_policy"] = socket_policy
        result["h2_socket_stage_map_sha256"] = H2_SOCKET_STAGE_MAP_SHA256
    return result


def require_h2_completion_policy(timeline):
    if timeline is None or timeline.get("h2_completion_phase_policy") != H2_COMPLETION_POLICY:
        raise RuntimeError("missing current H2 completion phase policy")


def require_h2_socket_correlation_policy(timeline):
    if (timeline is None or timeline.get("h2_socket_correlation_policy") != H2_SOCKET_CORRELATION_POLICY
            or timeline.get("h2_socket_stage_map_sha256") != H2_SOCKET_STAGE_MAP_SHA256):
        raise RuntimeError("missing current H2 socket correlation policy")


def h2_connection_socket_observations(timeline):
    """Only for the current H2-only and gRPC-over-H2 exercises."""
    require_h2_completion_policy(timeline)
    require_h2_socket_correlation_policy(timeline)
    lifetimes, observations = {}, []
    for event in timeline["events"]:
        name = event["stage"]
        if name not in ("h2_connection", "socket_peek"):
            continue
        identity = event["correlation"]
        if identity is None and name == "h2_connection":
            # An uncorrelated lifetime is not a witness.
            continue
        if (identity is None or identity.get("kind") != "http2_connection"
                or identity.get("stream_id") != 0 or "ordinal" in identity
                or not identity["generation"]):
            raise RuntimeError("missing H2 connection socket observation identity")
        key = (identity["slot"], identity["generation"])
        if name == "h2_connection":
            if key in lifetimes:
                raise RuntimeError("duplicate H2 connection lifetime")
            lifetimes[key] = event
        else:
            if event["logical_bytes"] != 1 or event["completion"] is not None:
                raise RuntimeError("invalid H2 connection socket observation receipt")
            observations.append((key, event))
    pairs = 0
    for key, event in observations:
        lifetime = lifetimes.get(key)
        if lifetime is None:
            continue
        if not (lifetime["start_ns"] <= event["start_ns"] and span_end(event) <= span_end(lifetime)):
            raise RuntimeError("H2 connection socket observation outside retained lifetime")
        pairs += 1
    return {"status": "observed" if pairs else "no_retained_pair" if observations else "not_observed",
            "retained_observations": len(observations), "retained_own_lifetime_pairs": pairs,
            "without_retained_own_lifetime": len(observations) - pairs}


def require_normal_h2_socket_observations(rows):
    # The ordinary matched rows, not a separate targeted scenario, supply the positive witness.
    reports = [row["correlation_checks"]["socket_observations"] for row in rows
               if row["arm"] == "core_instrumented"]
    count = sum(report["retained_observations"] for report in reports)
    pairs = sum(report["retained_own_lifetime_pairs"] for report in reports)
    if not reports or not pairs:
        raise RuntimeError("no retained normal H2 socket observation with own lifetime")
    return {"status": "observed", "normal_core_rows": len(reports),
            "retained_observations": count, "retained_own_lifetime_pairs": pairs,
            "without_retained_own_lifetime": count - pairs}


def h2_profile_inputs(binary, core_binary, driver):
    """Digests of the input files, not a certificate of a running process."""
    source = Path(__file__).resolve()
    paths = {"binary_sha256": binary, "core_binary_sha256": core_binary,
             "prepare_core_sha256": source.with_name("prepare_core.py"),
             "exercise_sha256": source, "driver_sha256": driver}
    result = {}
    for name, path in paths.items():
        with path.open("rb") as stream:
            result[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def validate_fixture_correlation(timeline):
    # The initial handler (including deferred response setup) must lie inside
    # its original exchange. The actual resumed callback has a separate span.
    by_id = {}
    for event in timeline["events"]:
        correlation = event["correlation"]
        if correlation is not None and "ordinal" in correlation:
            key = (correlation["slot"], correlation["generation"], correlation["ordinal"])
            by_id.setdefault(key, []).append(event)
    compared = 0
    for events in by_id.values():
        exchanges = [e for e in events if e["stage"] == "exchange"]
        handlers = [e for e in events if e["stage"] == "handler"]
        for handler in handlers:
            if exchanges:
                assert any(exchange["start_ns"] <= handler["start_ns"] and
                           handler["start_ns"] + handler["duration_ns"] <= exchange["start_ns"] + exchange["duration_ns"]
                           for exchange in exchanges), events
                compared += 1
    assert compared > 0, "no retained correlated handler/exchange pairs"


def correlation_key(event):
    identity = event["correlation"]
    return None if identity is None or "ordinal" not in identity else (identity["slot"], identity["generation"], identity["ordinal"])


def span_end(event):
    return event["start_ns"] + event["duration_ns"]


def timer_lateness(timeline, delay_ns):
    """Bound timer lateness using the userspace interval containing settime."""
    events = {}
    for event in timeline["events"]:
        name = event["stage"]
        key = correlation_key(event)
        if key is not None and name in ("timer_arm", "timer_read", "deferred_callback"):
            group = events.setdefault(key, {})
            if name in group:
                raise ValueError("duplicate timer operation in request")
            group[name] = event
    bounds = []
    for group in events.values():
        if len(group) != 3:
            continue
        arm, read, callback = (group[k] for k in ("timer_arm", "timer_read", "deferred_callback"))
        if span_end(arm) > read["start_ns"] or span_end(read) > callback["start_ns"]:
            raise ValueError("inconsistent deferred timer order")
        # A timer can fire while the worker is still inside settime. Clamp
        # only the lower bound. Never report a missing observation as zero.
        upper = callback["start_ns"] - arm["start_ns"] - delay_ns
        if upper < 0:
            raise ValueError("callback before requested timer delay")
        bounds.append((max(0, upper - arm["duration_ns"]), upper))
    return {key: duration_distribution(pair[i] for pair in bounds)
            for i, key in enumerate(("lower", "upper"))}


def validate_deferred_correlation(timeline, expect_terminal=False, expect_pipeline=False):
    by_id = {}
    for event in timeline["events"]:
        key = correlation_key(event)
        if key is not None:
            by_id.setdefault(key, {}).setdefault(event["stage"], []).append(event)
    compared = copied = 0
    for key, stages in by_id.items():
        waits = stages.get("deferred_wait", [])
        callbacks = stages.get("deferred_callback", [])
        resumes = stages.get("resume", [])
        copies = stages.get("deferred_buffer_copy", [])
        restores = stages.get("deferred_buffer_restore", [])
        assert len(waits) <= 1 and len(callbacks) <= 1, (key, stages)
        if waits:
            wait = waits[0]
            if wait["completion"] == "terminal":
                assert not callbacks, (key, stages)
            elif callbacks:
                assert span_end(wait) <= callbacks[0]["start_ns"], (key, stages)
                compared += 1
        if callbacks and resumes:
            callback = callbacks[0]
            assert any(r["start_ns"] <= callback["start_ns"] and span_end(callback) <= span_end(r)
                       for r in resumes), (key, stages)
        # When both copy spans are retained, the restored length is exactly the
        # retained suffix length, not heap usage. A later pipelined request has
        # its own ordinal and cannot be inside the earlier resume scope.
        if copies and restores:
            assert len(copies) == 1 and len(restores) == 1, (key, stages)
            assert copies[0]["logical_bytes"] == restores[0]["logical_bytes"], (key, stages)
            if copies[0]["logical_bytes"] > 0:
                later = by_id.get((key[0], key[1], key[2] + 1), {}).get("exchange", [])
                if later and resumes and callbacks:
                    assert span_end(restores[0]) <= later[0]["start_ns"], (key, stages, later)
                    assert span_end(resumes[0]) <= later[0]["start_ns"], (key, stages, later)
                    copied += 1
    assert compared > 0, "no retained correlated deferred wait/callback pair"
    outcomes = timeline["deferred_wait_outcomes"]
    assert outcomes["resumed"]["count"] > 0, outcomes
    if expect_terminal:
        assert outcomes["terminal"]["count"] > 0, outcomes
    else:
        assert outcomes["terminal"]["count"] == 0, outcomes
    if expect_pipeline:
        assert copied > 0, "no retained nonempty deferred suffix with a separate next request"
    return {"wait_callback_pairs": compared, "nonempty_suffix_next_exchange_pairs": copied}


def placements(available, selected):
    cpus = sorted(set(available))
    if not cpus:
        raise ValueError("no available CPUs")
    if selected in ("both", "split") and len(cpus) < 4:
        raise ValueError("split placement requires at least four available CPUs")
    # Use the same four CPU budget for shared and split comparisons.
    cpus = cpus[:4]
    candidates = {"shared": {"server": cpus, "client": cpus}}
    if len(cpus) == 4:
        candidates["split"] = {"server": cpus[:2], "client": cpus[2:]}
    return candidates if selected == "both" else {selected: candidates[selected]}


@contextmanager
def affinity(cpus):
    previous = os.sched_getaffinity(0)
    os.sched_setaffinity(0, cpus)
    try:
        if set(os.sched_getaffinity(0)) != set(cpus):
            raise RuntimeError("CPU affinity was not applied exactly")
        yield
    finally:
        os.sched_setaffinity(0, previous)


def verify_server_affinity(pid, cpus):
    expected = set(cpus)
    if os.sched_getaffinity(pid) != expected:
        raise RuntimeError("server process affinity differs from selected placement")
    checked = 0
    disappeared = 0
    for task in (Path("/proc") / str(pid) / "task").iterdir():
        if not task.name.isascii() or not task.name.isdecimal():
            continue
        if checked + disappeared >= prof.MAX_THREADS:
            raise RuntimeError("server affinity thread bound exceeded")
        try:
            actual = os.sched_getaffinity(int(task.name))
        except ProcessLookupError:
            disappeared += 1
            continue
        if actual != expected:
            raise RuntimeError("server thread affinity differs from selected placement")
        checked += 1
    if not checked:
        raise RuntimeError("no observed server threads")
    return {"observed_threads": checked, "disappeared_threads": disappeared}


def process_endpoint(pid, start_ticks, schedstats):
    try:
        return prof.snapshot(pid, start_ticks, schedstats=schedstats)
    except (OSError, ValueError, IndexError):
        return None


def process_metrics(before, after, schedstats, requests):
    if before is None or after is None:
        return {"status": "unavailable", "reason": "process endpoint snapshot unavailable"}
    first, first_threads = before
    last, last_threads = after
    ticks = os.sysconf("SC_CLK_TCK")
    cpu = prof.cpu_delta(first, last, ticks)
    if cpu["value"] is not None:
        value = cpu["value"]
        value["cpu_ns_per_request"] = (value["user_seconds"] + value["system_seconds"]) * 1e9 / requests
    return {"status": "measured" if cpu["status"] == "measured" else "partial",
            "scope": "server process snapshots bordering workload; not exact client timer",
            "cpu": cpu, "threads": prof.thread_cpu_delta(first_threads, last_threads, ticks, schedstats),
            "context_switches": prof.switch_delta(first_threads, last_threads),
            "first_memory": {"status": first["status_memory_bytes"], "rollup": first["smaps_rollup_bytes"]},
            "last_memory": {"status": last["status_memory_bytes"], "rollup": last["smaps_rollup_bytes"]}}


def client_usage():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return usage.ru_utime, usage.ru_stime


def cpu_model():
    try:
        for line in prof.bounded_text(Path("/proc/cpuinfo"), 1048576).splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "model name":
                return value.strip()[:240]
    except (OSError, ValueError):
        pass
    return None


def read_ready_port(process, timeout=10):
    """Consume only the first line so communicate() still sees every report."""
    deadline = time.monotonic() + timeout

    def remaining():
        if process.poll() is not None:
            raise RuntimeError("fixture exited before readiness")
        left = deadline - time.monotonic()
        if left <= 0:
            raise RuntimeError("fixture readiness timed out")
        return left

    record = bytearray()
    fd = process.stdout.fileno()
    blocking = os.get_blocking(fd)
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        os.set_blocking(fd, False)
        try:
            while len(record) < len(b"READY 65535\r\n"):
                if not selector.select(remaining()):
                    raise RuntimeError("fixture readiness timed out")
                try:
                    byte = os.read(fd, 1)
                except BlockingIOError:
                    continue
                if not byte:
                    raise RuntimeError("incomplete fixture readiness at EOF")
                record.extend(byte)
                if byte == b"\n":
                    break
            else:
                raise RuntimeError("fixture readiness record too long")
        finally:
            os.set_blocking(fd, blocking)
    digits = record[len(b"READY "):-1].removesuffix(b"\r")
    if not record.startswith(b"READY ") or not 1 <= len(digits) <= 5 or not digits.isdigit():
        raise RuntimeError("invalid fixture readiness record")
    port = int(digits)
    if not 1 <= port <= 65535:
        raise RuntimeError("invalid fixture port")
    remaining()
    return port


def close_fixture(process):
    if process is None:
        return
    try:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    finally:
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()


def one(binary, workload, instrumented, mode, directory, placement_name, placement, core=False):
    with affinity(placement["client"]):
        return run_one(binary, workload, instrumented, mode, directory, placement_name, placement, core)


def run_one(binary, workload, instrumented, mode, directory, placement_name, placement, core):
    directory.mkdir()
    with (directory / "stderr.log").open("w") as err:
        # The child inherits the server CPU mask; restore the client mask before
        # starting any load-generating threads or the external observer.
        server = None
        observer = None
        try:
            with affinity(placement["server"]):
                server = subprocess.Popen([str(binary)] + (["--instrument"] if instrumented else []),
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True)
            port = read_ready_port(server)
            initial_affinity = verify_server_affinity(server.pid, placement["server"])
            start_ticks = prof.stat_fields(prof.bounded_text(Path("/proc") / str(server.pid) / "stat", 65536))["start_ticks"]
            schedstats_initial = prof.schedstats_state(Path("/proc"))
            if mode is not None:
                observer = subprocess.Popen([sys.executable, str(Path(__file__).with_name("fang_prof.py")),
                                             "--pid", str(server.pid), "--seconds", "0.5",
                                             "--interval", "0.1", "--perf", mode,
                                             "--output", str(directory / "process")])
                # The observer also sees startup and idle; not a pure workload-only interval.
                time.sleep(0.1)
            payload = expected(workload)
            first = process_endpoint(server.pid, start_ticks, schedstats_initial["value"] is True)
            client_first = client_usage()
            result = load(port, workload, placement["client"], payload)
            client_last = client_usage()
            last = process_endpoint(server.pid, start_ticks, schedstats_initial["value"] is True)
            schedstats_final = prof.schedstats_state(Path("/proc"))
            final_affinity = verify_server_affinity(server.pid, placement["server"])
            result["server_metrics"] = process_metrics(first, last,
                schedstats_initial["value"] is True and schedstats_final["value"] is True, result["requests"])
            result["scheduler_control"] = {"first": schedstats_initial, "last": schedstats_final}
            result["server_affinity_observed"] = {"first": initial_affinity, "last": final_affinity}
            user, system = (b - a for a, b in zip(client_first, client_last, strict=True))
            if user < 0 or system < 0:
                raise RuntimeError("load generator CPU counter decreased")
            result["client_cpu"] = {"status": "measured", "user_seconds": user, "system_seconds": system,
                                    "cpu_ns_per_request": (user + system) * 1e9 / result["requests"]}
            if observer is not None and observer.wait(timeout=10):
                raise RuntimeError("external profiler failed")
            server.stdin.close()
            server.stdin = None
            stdout, _ = server.communicate(timeout=10)
            if server.returncode:
                raise RuntimeError("server failed")
        finally:
            if observer is not None and observer.poll() is None:
                observer.kill()
                observer.wait()
            close_fixture(server)
    stages = parse_stages(stdout, "STAGE", ("wait_handler", "cpu_handler", "response_buffer_handler", "deferred_initial_handler"))
    core_stages = parse_stages(stdout, "CORE_STAGE", CORE_NAMES)
    timeline = parse_timeline(stdout)
    logical = parse_logical(stdout)
    if core:
        assert logical is not None
        assert timeline is not None
        assert timeline["metadata"]["recorded"] > 0 and not timeline["metadata"]["counter_overflow"]
        assert not timeline["metadata"]["generation_exhausted"]
        validate_fixture_correlation(timeline)
        assert set(core_stages) == set(CORE_NAMES), core_stages
        for stage in core_stages.values():
            assert stage["selected"] == (stage["calls"] + 15) // 16, stage
            assert stage["measured"] + stage["missing_clock"] == stage["selected"], stage
            assert stage["total_ns"] >= stage["max_ns"], stage
        for name in ("head_buffer", "dispatch", "handler", "serialize", "post_middleware", "socket_write"):
            assert core_stages[name]["calls"] >= CLIENTS * PER_CLIENT, (name, core_stages[name])
            assert core_stages[name]["measured"] > 0, (name, core_stages[name])
        # Fixed localhost fixture sends short whole headers; this guards against
        # accidental per-byte span placement, not arbitrary TCP fragmentation.
        assert core_stages["head_buffer"]["calls"] <= CLIENTS * PER_CLIENT * 16, core_stages["head_buffer"]
        if workload == "defer":
            assert core_stages["deferred_wait"]["calls"] == CLIENTS * PER_CLIENT
            assert core_stages["deferred_callback"]["calls"] == CLIENTS * PER_CLIENT
            for name in ("timer_create", "timer_arm", "timer_read", "timer_resume_drop",
                         "deferred_reserve", "deferred_refund"):
                assert core_stages[name]["calls"] == CLIENTS * PER_CLIENT, core_stages[name]
            result["timer_lateness_ns"] = timer_lateness(timeline, 20_000_000)
            result["deferred_correlation"] = validate_deferred_correlation(timeline)
        else:
            assert core_stages["deferred_wait"]["calls"] == 0
            assert core_stages["deferred_callback"]["calls"] == 0
        if workload == "buffer":
            assert core_stages["socket_body_read"]["measured"] > 0
            assert core_stages["serialize"]["observed_bytes"] > 0
            assert core_stages["body_reservation"]["observed_bytes"] > 0
            # Known ordinary fixture has no aggregate body budget. Only
            # compare exact logical stage observations that report no loss.
            for name, count, size in (("unbudgeted_grow", CLIENTS * PER_CLIENT, 16384 * CLIENTS * PER_CLIENT),
                                      ("unbudgeted_drop", CLIENTS * PER_CLIENT, 16384 * CLIENTS * PER_CLIENT),
                                      ("body_initial_resize", CLIENTS * PER_CLIENT, 16384 * CLIENTS * PER_CLIENT),
                                      ("serialized_body_copy", CLIENTS * PER_CLIENT, 65536 * CLIENTS * PER_CLIENT)):
                observed = logical["counters"][name]
                if observed["complete"]:
                    assert (observed["calls"], observed["logical_bytes"]) == (count, size), (name, observed)
    else:
        assert not core_stages, core_stages
        assert timeline is None
        assert logical is None
    if instrumented:
        stage = stages[{"wait": "wait_handler", "cpu": "cpu_handler", "buffer": "response_buffer_handler",
                        "defer": "deferred_initial_handler"}[workload]]
        assert stage["calls"] == CLIENTS * PER_CLIENT, stage
        assert stage["selected"] == stage["calls"] // 16, stage
        assert stage["measured"] + stage["missing_clock"] == stage["selected"], stage
        assert stage["measured"] > 0 and stage["total_ns"] >= stage["max_ns"], stage
        assert stage["observed_bytes"] == (65536 * stage["measured"] if workload == "buffer" else 0), stage
        for other in stages.values():
            if other is not stage:
                assert other["calls"] == 0, stages
    else:
        assert not stages, stages
    result.update(workload=workload, arm="core_instrumented" if core else "instrumented" if instrumented else "baseline",
                  external_mode=mode, placement=placement_name, cpu_sets=placement, stages=stages, core_stages=core_stages,
                  timeline=timeline, logical=logical)
    assert result["server_metrics"]["status"] == "measured", result["server_metrics"]
    assert result["server_metrics"]["cpu"]["status"] == "measured", result["server_metrics"]
    if mode is not None:
        report = json.loads((directory / "process" / "profile.json").read_text())
        assert report["status"] == "complete"
        assert report["cpu"]["status"] == "measured"
        assert report["samples"][-1]["status_memory_bytes"]["value"]["VmRSS"]["status"] == "measured"
        result["external_profile"] = str(directory.name + "/process/profile.json")
    return result


PIPELINED_DEFERRED = 128
CANCELLED_DEFERRED = 48


def read_fixture_response(reader, payload):
    status = reader.readline(4097)
    if status != b"HTTP/1.1 200 OK\r\n":
        raise RuntimeError("incorrect pipelined response status")
    headers = {}
    for _ in range(32):
        line = reader.readline(4097)
        if line == b"\r\n":
            break
        if not line.endswith(b"\r\n") or len(line) > 4096:
            raise RuntimeError("invalid or oversized fixture header")
        name, sep, value = line[:-2].partition(b":")
        name = name.lower()
        if not sep or name in headers:
            raise RuntimeError("invalid fixture header")
        headers[name] = value.strip()
    else:
        raise RuntimeError("too many fixture headers")
    if headers.get(b"content-length") != str(len(payload)).encode() or headers.get(b"x-profile-fixture") != b"yes":
        raise RuntimeError("incorrect pipelined response headers")
    if reader.read(len(payload)) != payload:
        raise RuntimeError("incorrect pipelined response body")


def publication_probe(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/pending", headers={"Connection": "close"})
        response = connection.getresponse()
        payload = response.read(9)
        if response.status != 200 or response.getheader("X-Profile-Fixture") != "yes" or len(payload) != 8:
            raise RuntimeError("invalid publication probe")
        return int.from_bytes(payload, "little")
    finally:
        connection.close()


def run_deferred_lifecycle(binary, directory, placement_name, placement):
    # This targeted lifecycle trace is intentionally NOT a matched latency or
    # throughput sample. It uses cohort one, bounded retention and explicit
    # successful publication probes to exercise cancellation without a guess.
    directory.mkdir()
    pending = []
    server = None
    probes = 0
    with affinity(placement["client"]), (directory / "stderr.log").open("w") as err:
        try:
            with affinity(placement["server"]):
                server = subprocess.Popen([str(binary), "--trace-all"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=err, text=True)
            port = read_ready_port(server)
            initial_affinity = verify_server_affinity(server.pid, placement["server"])
            for _ in range(PIPELINED_DEFERRED):
                with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
                    conn.sendall(b"GET /defer HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive\r\n\r\n"
                                 b"GET /fast HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                    with conn.makefile("rb") as reader:
                        read_fixture_response(reader, b"defer")
                        read_fixture_response(reader, b"fast")
                        if reader.read(1) != b"":
                            raise RuntimeError("unexpected data after the terminal pipelined response")
            # These timers are deliberately much longer than the bounded fixture.
            # The callback panics if invoked. Keep the peers open until stop.
            for _ in range(CANCELLED_DEFERRED):
                conn = socket.create_connection(("127.0.0.1", port), timeout=5)
                pending.append(conn)
                conn.sendall(b"GET /cancel HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive\r\n\r\n")
            expected_publications = PIPELINED_DEFERRED + CANCELLED_DEFERRED
            for _ in range(100):
                published = publication_probe(port)
                probes += 1
                if published == expected_publications:
                    break
                if published > expected_publications:
                    raise RuntimeError("unexpected deferred publication count")
                time.sleep(0.05)
            else:
                raise RuntimeError("deferred publications were not observed before stop")
            if select.select(pending, [], [], 0)[0]:
                raise RuntimeError("a pending continuation responded or closed before stop")
            final_affinity = verify_server_affinity(server.pid, placement["server"])
            server.stdin.close()
            server.stdin = None
            stdout, _ = server.communicate(timeout=10)
            if server.returncode:
                raise RuntimeError("deferred lifecycle server failed")
            for conn in pending:
                try:
                    if conn.recv(1):
                        raise RuntimeError("terminal continuation sent a response")
                except ConnectionResetError:
                    pass  # Terminal socket disposal is also valid.
        finally:
            for conn in pending:
                conn.close()
            close_fixture(server)
    timeline = parse_timeline(stdout)
    stages = parse_stages(stdout, "CORE_STAGE", CORE_NAMES)
    assert timeline is not None and set(stages) == set(CORE_NAMES)
    meta = timeline["metadata"]
    assert meta["sample_rate"] == 1 and not meta["counter_overflow"] and not meta["generation_exhausted"], meta
    assert meta["capacity_dropped"] == 0 and meta["missing_clock"] == 0, meta
    assert stages["deferred_wait"]["calls"] == expected_publications, stages
    assert stages["deferred_callback"]["calls"] == PIPELINED_DEFERRED, stages
    assert stages["deferred_buffer_copy"]["calls"] == expected_publications, stages
    assert stages["deferred_buffer_restore"]["calls"] == PIPELINED_DEFERRED, stages
    assert stages["resume"]["calls"] == PIPELINED_DEFERRED, stages
    outcomes = timeline["deferred_wait_outcomes"]
    resumed, terminal = outcomes["resumed"]["count"], outcomes["terminal"]["count"]
    assert 0 < resumed <= PIPELINED_DEFERRED and 0 < terminal <= CANCELLED_DEFERRED, outcomes
    assert resumed + terminal + meta["contended_dropped"] >= expected_publications, outcomes
    correlation = validate_deferred_correlation(timeline, expect_terminal=True, expect_pipeline=True)
    return {"scope": "targeted isolated lifecycle fixture; not a matched performance sample",
            "placement": placement_name, "cpu_sets": placement,
            "affinity_observed": {"first": initial_affinity, "last": final_affinity},
            "pipelined_valid_responses": 2 * PIPELINED_DEFERRED, "publication_probe_responses": probes,
            "terminal_connections_without_response": CANCELLED_DEFERRED,
            "expected_publications": expected_publications, "expected_callbacks": PIPELINED_DEFERRED,
            "correlation_checks": correlation, "core_stages": stages, "timeline": timeline}


def elf_capabilities(binary):
    def run(option):
        try:
            return subprocess.check_output(["readelf", option, str(binary)],
                                           text=True, timeout=5, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
    sections = run("-SW")
    symbols = run("-Ws")
    return {"section_presence": {section: section in sections if sections is not None else None
                                 for section in (".debug_info", ".debug_line", ".eh_frame", ".symtab", ".dynsym")},
            "function_symbol_entries": sum(" FUNC " in line for line in symbols.splitlines()) if symbols is not None else None,
            "call_stack_fidelity": "not established; section presence is not an unwind verification",
            "source_line_or_inlining_fidelity": "not established; no source-level attribution"}


def write_fixture_elf_oracle(binary_arg, binary, digest, output):
    # The existing hosted invocation selects this canonical Bazel output.
    # Do not extend the diagnostic to the isolated instrumented or an
    # alternate user-selected executable. All normal reports are already saved.
    try:
        if (binary_arg != Path("bazel-bin/profile_fixture")
                or Path.cwd().resolve() != Path(__file__).resolve().parent):
            return
        selected = Path("bazel-bin/profile_fixture")
        if selected.is_symlink() or not selected.is_file() or selected.resolve(strict=True) != binary:
            report = {"schema_version": 1, "scope": "owned_profile_fixture_static_tables",
                      "status": "unavailable", "reason": "canonical_fixture"}
        else:
            spec = importlib.util.spec_from_file_location(
                "elf_profile_oracle", Path(__file__).resolve().with_name("elf_profile_oracle.py"))
            if spec is None or spec.loader is None:
                raise ValueError("oracle source unavailable")
            oracle = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(oracle)
            report = oracle.inspect_owned_fixture(binary, digest)
    except Exception:
        report = {"schema_version": 1, "scope": "owned_profile_fixture_static_tables",
                  "status": "unavailable", "reason": "diagnostic_refused"}
    try:
        # Optional separate receipt; never change the normal comparison schema.
        with (output / "compiled-layout-oracle.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    except Exception:
        # Even a receipt-write failure cannot change ordinary acceptance.
        try:
            print("Compiled ELF oracle receipt unavailable")
        except Exception:
            pass


def memory_value(row, source, name):
    entry = row["server_metrics"]["last_memory"][source]["value"]
    return entry[name]["value"] if entry and name in entry and entry[name]["status"] == "measured" else None


def metrics(row):
    return {"rps": row["requests_per_second"], "p99_ns": row["p99_ns"],
            "server_cpu_ns_per_request": row["server_metrics"]["cpu"]["value"]["cpu_ns_per_request"],
            "client_cpu_ns_per_request": row["client_cpu"]["cpu_ns_per_request"],
            "rss_bytes": memory_value(row, "status", "VmRSS"),
            "pss_bytes": memory_value(row, "rollup", "Pss")}


def median_metrics(group):
    observations = [metrics(row) for row in group]
    return {key: statistics.median(values) if (values := [entry[key] for entry in observations if entry[key] is not None]) else None
            for key in observations[0]}


def paired_changes(baseline, candidate):
    old_rows = {row["repetition"]: row for row in baseline}
    new_rows = {row["repetition"]: row for row in candidate}
    if len(old_rows) != len(baseline) or len(new_rows) != len(candidate) or old_rows.keys() != new_rows.keys() or not old_rows:
        raise ValueError("paired comparison requires unique matching repetitions")
    old = {key: metrics(row) for key, row in old_rows.items()}
    new = {key: metrics(row) for key, row in new_rows.items()}
    keys = old.keys()
    result = {}
    for metric in next(iter(old.values())):
        values = [100 * (new[k][metric] - old[k][metric]) / old[k][metric]
                  for k in keys if old[k][metric] is not None and old[k][metric] > 0 and new[k][metric] is not None]
        result[metric] = {"pairs": len(values),
                          "median_percent": statistics.median(values) if values else None,
                          "min_percent": min(values) if values else None,
                          "max_percent": max(values) if values else None}
    return result


def display(value, divisor=1, digits=2):
    return f"{value / divisor:.{digits}f}" if value is not None else "n/a"


def comparison_markdown(report):
    lines = ["# Matched Fang profiling workloads", "",
             f"Revision: {report['revision']}", "",
             "Elapsed spans overlap and are not exclusive CPU. Offered bytes are logical sizes, "
             "not allocation or resident memory. CPU process snapshots border workloads; RSS/PSS are endpoint "
             "observations, not peak allocator usage. Shared and split CPU placements are not pooled.", ""]
    for placement, comparison in report["comparison_by_placement"].items():
        masks = report["placements"][placement]
        lines += [f"## {placement} CPU placement", "",
                  f"Server CPUs: {masks['server']}; client CPUs: {masks['client']}.", "",
                  "| Workload | Arm | Median req/s | P99 (ms) | Server CPU (µs/req) | Client CPU (µs/req) | RSS (MiB) | PSS (MiB) |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for workload, arms in comparison.items():
            for arm, m in arms.items():
                values = [display(m["rps"]), display(m["p99_ns"], 1e6, 3),
                          display(m["server_cpu_ns_per_request"], 1000, 3),
                          display(m["client_cpu_ns_per_request"], 1000, 3),
                          display(m["rss_bytes"], 1048576), display(m["pss_bytes"], 1048576)]
                lines.append(f"| {workload} | {arm} | " + " | ".join(values) + " |")
        lines += ["", "Paired changes versus the baseline, median percent over matching repetitions:", "",
                  "| Workload | Arm | RPS | P99 | Server CPU/req | Client CPU/req | RSS | PSS |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for workload, arms in report["paired_by_placement"][placement].items():
            for arm, m in arms.items():
                values = [display(m[key]["median_percent"]) for key in
                          ("rps", "p99_ns", "server_cpu_ns_per_request", "client_cpu_ns_per_request", "rss_bytes", "pss_bytes")]
                lines.append(f"| {workload} | {arm} | " + " | ".join(values) + " |")
        for workload in WORKLOADS:
            rows = [row for row in report["samples"] if row["placement"] == placement and row["workload"] == workload
                    and row["core_stages"]]
            if not rows:
                continue
            core = [row["core_stages"] for row in rows]
            lines += ["", f"### {workload}: isolated core spans ({placement})", "",
                      "Totals over the matched repetitions; mean uses measured spans only.", "",
                      "| Stage | Calls | Selected | Measured | Missing clock | Mean elapsed (µs) | Offered bytes |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
            for name in CORE_NAMES:
                totals = {key: sum(row[name][key] for row in core)
                          for key in ("calls", "selected", "measured", "missing_clock", "total_ns", "observed_bytes")}
                mean = f"{totals['total_ns'] / totals['measured'] / 1000:.3f}" if totals["measured"] else "n/a"
                lines.append(f"| {name} | {totals['calls']} | {totals['selected']} | {totals['measured']} | "
                             f"{totals['missing_clock']} | {mean} | {totals['observed_bytes']} |")
            logical_rows = [row["logical"]["counters"] for row in rows if row.get("logical") is not None]
            if logical_rows:
                lines += ["", "#### Logical operation observations", "",
                          "All-event observed call counts and logical bytes, separate from sampled elapsed spans. "
                          "Incomplete rows are not totals; categories overlap and do not measure allocations.", "",
                          "| Operation | Recorded calls | Logical bytes | Dropped calls | Complete repetitions |",
                          "| --- | ---: | ---: | ---: | ---: |"]
                for name in LOGICAL_NAMES:
                    entries = [item[name] for item in logical_rows]
                    calls, size, dropped = [sum(entry[key] for entry in entries) for key in
                                              ("calls", "logical_bytes", "dropped_calls")]
                    complete = sum(entry["complete"] for entry in entries)
                    lines.append(f"| {name} | {calls} | {size} | {dropped} | {complete}/{len(entries)} |")
            traces = [row["timeline"] for row in rows if row["timeline"] is not None]
            timer_rows = [row for row in rows if "timer_lateness_ns" in row]
            if timer_rows:
                lines += ["", "#### Timer callback lateness", "",
                          "Bounds from the arm call and callback start for the 20 ms fixture. "
                          "Only complete, correlated arm/read/callback triples contribute.", "",
                          "| Repetition | Retained | P50 lower (µs) | P50 upper (µs) | P99 lower (µs) | P99 upper (µs) |",
                          "| --- | ---: | ---: | ---: | ---: | ---: |"]
                for row in timer_rows:
                    bounds = row["timer_lateness_ns"]
                    values = [display(bounds[k][q], 1000, 3) for q in ("p50_ns", "p99_ns")
                              for k in ("lower", "upper")]
                    lines.append(f"| {row['repetition']} | {bounds['lower']['count']} | " + " | ".join(values) + " |")
            if traces:
                lines += ["", "#### Retained timeline distribution", "",
                          "Nearest-rank percentiles across retained spans, not exclusive CPU. "
                          "Drops and missing clocks may bias this distribution.", "",
                          "| Stage | Retained | Correlated | Total (µs) | P50 (µs) | P95 (µs) | P99 (µs) | P99.9 (µs) |",
                          "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
                grouped = {name: [] for name in CORE_NAMES}
                for trace in traces:
                    for event in trace["events"]:
                        grouped[event["stage"]].append(event)
                for name in CORE_NAMES:
                    distribution = trace_distribution(grouped[name])
                    measures = [display(distribution[key], 1000, 3) for key in
                                ("total_ns", "p50_ns", "p95_ns", "p99_ns", "p999_ns")]
                    lines.append(f"| {name} | {distribution['count']} | {distribution['correlated_count']} | "
                                 + " | ".join(measures) + " |")
                labels = ("recorded", "capacity_dropped", "contended_dropped", "missing_clock")
                counts = {key: sum(trace["metadata"][key] for trace in traces) for key in labels}
                lines += ["", "; ".join(f"{key}: {value}" for key, value in counts.items()) + "."]
    lifecycle = report.get("deferred_lifecycle")
    if lifecycle is not None:
        timeline = lifecycle["timeline"]
        outcomes = timeline["deferred_wait_outcomes"]
        lines += ["", "## Targeted deferred lifecycle trace (not a performance sample)", "",
                  f"Validated pipelined responses: {lifecycle['pipelined_valid_responses']}; "
                  f"terminal connections without response: {lifecycle['terminal_connections_without_response']}.",
                  f"Correlated wait/callback pairs: {lifecycle['correlation_checks']['wait_callback_pairs']}; "
                  f"retained nonempty suffix/next exchange pairs: {lifecycle['correlation_checks']['nonempty_suffix_next_exchange_pairs']}.",
                  "", "| Wait disposition | Retained | P50 (µs) | P95 (µs) | P99 (µs) | P99.9 (µs) |",
                  "| --- | ---: | ---: | ---: | ---: | ---: |"]
        for outcome, values in outcomes.items():
            measures = [display(values[key], 1000, 3) for key in ("p50_ns", "p95_ns", "p99_ns", "p999_ns")]
            lines.append(f"| {outcome} | {values['count']} | " + " | ".join(measures) + " |")
    if report["split_vs_shared"]:
        lines += ["", "## Split versus shared (paired placement comparison)", "",
                  "The split placement also reduces CPUs available to each process; differences are not pure contention cost.", "",
                  "| Workload | Arm | RPS | P99 | Server CPU/req | Client CPU/req | RSS | PSS |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for workload, arms in report["split_vs_shared"].items():
            for arm, m in arms.items():
                values = [display(m[key]["median_percent"]) for key in
                          ("rps", "p99_ns", "server_cpu_ns_per_request", "client_cpu_ns_per_request", "rss_bytes", "pss_bytes")]
                lines.append(f"| {workload} | {arm} | " + " | ".join(values) + " |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--core-binary", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--placement", choices=("shared", "split", "both"), default="shared")
    args = parser.parse_args()
    binary = args.binary.resolve()
    core_binary = args.core_binary.resolve() if args.core_binary else None
    available = sorted(os.sched_getaffinity(0))
    try:
        masks = placements(available, args.placement)
    except ValueError as error:
        parser.error(str(error))
    args.output.mkdir()
    arms = ["baseline", "instrumented", "core_instrumented"] if core_binary else ["baseline", "instrumented"]
    rows = []
    placement_names = list(masks)
    for workload in WORKLOADS:
        for rep in range(REPS):
            # Keep matching repetitions close together and rotate both placement
            # and arm order instead of running all of one placement first.
            offset = rep % len(placement_names)
            placement_order = placement_names[offset:] + placement_names[:offset]
            order = arms[rep % len(arms):] + arms[:rep % len(arms)]
            for placement_name in placement_order:
                placement = masks[placement_name]
                for arm in order:
                    core = arm == "core_instrumented"
                    row = one(core_binary if core else binary, workload, arm == "instrumented", None,
                              args.output / f"{placement_name}-{workload}-{rep}-{arm}", placement_name, placement, core=core)
                    row["repetition"] = rep
                    rows.append(row)
        for placement_name, placement in masks.items():
            rows.append(one(binary, workload, False, "none", args.output / f"{placement_name}-{workload}-external",
                            placement_name, placement))
    # Perf arms are separate observer workloads, not a paired benchmark. Keep
    # their placement explicit and do not mix their counter windows with load.
    observer_placement = "shared" if "shared" in masks else "split"
    for mode in ("stat", "flat", "syscalls"):
        rows.append(one(binary, "cpu", False, mode, args.output / f"{observer_placement}-cpu-{mode}",
                        observer_placement, masks[observer_placement]))
    lifecycle = run_deferred_lifecycle(core_binary, args.output / "deferred-lifecycle", observer_placement,
                                       masks[observer_placement]) if core_binary else None
    try:
        paranoid = Path("/proc/sys/kernel/perf_event_paranoid").read_text().strip()
    except OSError:
        paranoid = None
    summary = {"schema_version": 9, "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
               "toolchain": os.environ.get("RATTLE_COMMIT"), "runner": platform.machine(), "kernel": platform.release(),
               "cpu_model": cpu_model(), "cpu_affinity": available, "placements": masks,
               "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
               "core_binary_sha256": hashlib.sha256(core_binary.read_bytes()).hexdigest() if core_binary else None,
               "clients": CLIENTS, "requests_per_client": PER_CLIENT,
               "repetitions": REPS, "perf_event_paranoid": paranoid, "elf": elf_capabilities(binary),
               "samples": rows, "deferred_lifecycle": lifecycle,
               "comparison_by_placement": {}, "paired_by_placement": {}, "split_vs_shared": {}}
    for placement_name in masks:
        summary["comparison_by_placement"][placement_name] = {}
        summary["paired_by_placement"][placement_name] = {}
        for workload in WORKLOADS:
            groups = {arm: [r for r in rows if r["placement"] == placement_name and r["workload"] == workload
                           and r["arm"] == arm and r["external_mode"] is None] for arm in arms}
            summary["comparison_by_placement"][placement_name][workload] = {arm: median_metrics(group)
                                                                             for arm, group in groups.items()}
            summary["paired_by_placement"][placement_name][workload] = {arm: paired_changes(groups["baseline"], group)
                                                                         for arm, group in groups.items() if arm != "baseline"}
    if "shared" in masks and "split" in masks:
        for workload in WORKLOADS:
            summary["split_vs_shared"][workload] = {}
            for arm in arms:
                groups = {placement: [row for row in rows if row["placement"] == placement and row["workload"] == workload
                                      and row["arm"] == arm and row["external_mode"] is None] for placement in ("shared", "split")}
                summary["split_vs_shared"][workload][arm] = paired_changes(groups["shared"], groups["split"])
    # Preserve the shared comparison field for existing artifact readers.
    summary["comparison"] = summary["comparison_by_placement"][observer_placement]
    (args.output / "comparison.json").write_text(json.dumps(summary, indent=2) + "\n")
    (args.output / "comparison.md").write_text(comparison_markdown(summary))
    print(json.dumps({"comparison_by_placement": summary["comparison_by_placement"], "elf": summary["elf"],
                      "perf_event_paranoid": paranoid}, indent=2))
    write_fixture_elf_oracle(args.binary, binary, summary["binary_sha256"], args.output)


if __name__ == "__main__":
    main()
