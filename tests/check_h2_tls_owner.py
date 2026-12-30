"""Hosted exact HTTP/2 owner controls; only temporary archived source is mutated."""
import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import select
import ssl
import struct
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CURSOR = "src/http2_session/transport_cursor.rt"
TESTS = {
    "session/no-early-start": ("tls_started_header_survives_reset_and_forbids_fatal_goaway_at_offset_zero",
                               "tls_want_before_plaintext_cannot_refund_or_reselect_data"),
    "session/treat-offset0-as-unstarted": ("tls_want_before_plaintext_cannot_refund_or_reselect_data",),
    "session/expire-bypasses-commit": ("tls_data_settings_cannot_refund_at_offset_zero_and_timeout_is_terminal",),
    "session/fatal-goaway-may-splice": ("tls_want_before_plaintext_cannot_refund_or_reselect_data",),
    "session/restart-credit": ("tls_data_settings_cannot_refund_at_offset_zero_and_timeout_is_terminal",),
    "owner/write-cross-direction": ("tls_write_retry_owns_direction_range_and_offset_until_positive_result",),
    "owner/read-cross-released-on-wantread": ("tls_ordinary_wait_allows_response_but_cross_read_is_exclusive_and_bounded",),
    "owner/authenticated-closed-keeps-cross-lock": ("tls_cross_read_close_notify_releases_retry_before_shutdown",),
    "owner/RDHUP-mistaken-for-terminal": ("tls_read_half_close_is_readable_but_not_full_terminal_hup",),
    "owner/missed-buffered-probe-step-quota": ("tls_read_half_close_keeps_bounded_followup_until_authenticated_end",),
    "owner/full-HUP-false-success": ("tls_full_hup_or_error_never_calls_provider_or_rearms_retry",),
    "owner/terminal-HUP-after-fatal-tick": ("tls_full_terminal_event_wins_over_fatal_session_timeout",),
}
SCHEME = "owner/scheme-caller-must-be-https"
# The insufficient-count mutant weakens all three supported MOD-count
# variants; the actual hosted witness fails both TLS and legacy/lasting
# tests. Bind exact per-mutant failure tuples, never an allowed failure set.
PROF = {
    "profiler/TLS-MOD-extra-call-undetected": (
        "test_mod_anchors_require_exact_tls_method_and_four_calls",
        "test_mod_anchors_require_expected_legacy_and_lasting_counts",
    ),
    "profiler/mixed-prior-current-anchors": ("test_h2_session_variants_pin_context_and_positive_write_progress",),
    "profiler/MOD-branch-not-exact": ("test_mod_anchors_require_exact_tls_method_and_four_calls",),
}
# Keep the full 73-case inventory independent of discovery so that a missing
# test cannot hide in the positive run and all mutants.
PROFILER_INVENTORY = (
    "test_absent_tables_and_nonadmitted_symbols_do_not_invent_ranges",
    "test_actual_h2_source_has_all_selected_instrumentation_anchors",
    "test_anchor_rejects_missing_or_ambiguous_source",
    "test_body_socket_span_wraps_read_once",
    "test_bounded_and_unsupported_metadata_refused",
    "test_churn_and_counter_decrease",
    "test_collection_bound",
    "test_compiled_fixed_elf_readelf_table_oracle",
    "test_completion_owner_layout_keeps_exact_legacy_wait_and_dispatch_anchors",
    "test_cpu_uses_ticks_and_wall_seconds",
    "test_deferred_publication_and_disposal_scope_anchors",
    "test_deferred_wait_completion_and_pipeline_identity",
    "test_every_anchor_matches_the_current_sources",
    "test_exact_table_aliases_and_section_overlap_are_nonadditive",
    "test_fixture_readiness_leaves_following_output_for_communicate",
    "test_fixture_readiness_rechecks_deadline_and_process_before_acceptance",
    "test_fixture_readiness_refuses_invalid_or_unfinished_first_records",
    "test_generated_meter_proof_import_precedes_definitions",
    "test_grpc_bridge_and_terminal_cursor_boundary",
    "test_grpc_domain_and_exact_pre_grpc_vocabulary",
    "test_h2_session_variants_pin_context_and_positive_write_progress",
    "test_head_buffer_span_is_outside_the_head_loop",
    "test_head_loop_is_instrumented_once_and_the_scanner_never",
    "test_hpack_push_scope_is_only_the_call_and_keeps_stage_order",
    "test_http2_explicit_domains_and_queue_dispositions",
    "test_http2_queue_scope_stays_with_work_owner",
    "test_identity_validation_rejects_dead_or_unreadable_process",
    "test_incomplete_or_unmatched_tables_do_not_establish_a_match",
    "test_legacy_actual_websocket_vocabulary_and_mixed_rejection",
    "test_load_clock_stops_before_the_percentile",
    "test_logical_chunk_growth_across_input_splits",
    "test_logical_counter_anchors_observe_actual_mutation",
    "test_logical_counter_schema_loss_and_bounds",
    "test_logical_target_checks_complete_rows_even_with_other_loss",
    "test_logical_target_retains_prior_incomplete_attempt_on_fatal_failure",
    "test_mapping_summary_discards_names_addresses",
    "test_matched_websocket_zero_retained_session_pairs",
    "test_memory_fields_do_not_invent_pss",
    "test_mod_anchors_require_exact_tls_method_and_four_calls",
    "test_mod_anchors_require_expected_legacy_and_lasting_counts",
    "test_noncanonical_selection_and_refusal_do_not_expose_input",
    "test_numbered_stage_identifiers_include_protocol_digit",
    "test_optional_receipt_write_failure_does_not_change_ordinary_result",
    "test_owned_regular_fixture_and_report_privacy",
    "test_paired_statistics_not_ratio_of_unpaired_medians",
    "test_percentile_is_the_nearest_rank_of_unsorted_values",
    "test_perf_counters_and_symbols",
    "test_perf_discards_data_after_pid_reuse",
    "test_perf_discards_even_if_intermediate_identity_was_lost",
    "test_perf_refuses_reused_pid_before_attach",
    "test_perf_stat_report_requires_measured_counters",
    "test_perf_subprocess_limit_errors_fall_back",
    "test_perf_syscall_counter_vocabulary",
    "test_pipelined_response_parser_is_bounded_and_exact",
    "test_program_flags_and_overlapping_projection_are_not_section_flags",
    "test_program_interpreter_annotation_and_zero_alignment",
    "test_schedstat_and_cpu_identity",
    "test_schedstats_control_unavailable_is_not_zero_wait",
    "test_selected_table_tuples_and_independent_coverage",
    "test_shared_and_split_cpu_selection",
    "test_stat_comm_parentheses",
    "test_static_layout_aliases_overlap_and_relative_projection",
    "test_tail_handoffs_end_old_request_context",
    "test_timeline_bounds_correlation_and_distribution",
    "test_timer_delay_bounds_require_one_ordered_generation",
    "test_tls_bridge_stages_and_request_boundary",
    "test_tls_domains_and_exact_prior_h2_vocabulary",
    "test_tls_poll_covers_both_listener_waits",
    "test_trace_config_and_supported_readiness_anchors",
    "test_unterminated_fixture_startup_is_bounded_and_never_measured",
    "test_wait_vocabulary_appends_stages_without_synthesizing_history",
    "test_websocket_correlation_is_session_only",
    "test_websocket_lifetime_uses_separate_owner",
)
EXPECTED_THEOREMS = {"advance/zero-fabrication", "advance/exact-fit-rejected",
    "replaceable/offset-zero-reselect", "prefix/retry-length-substitution", "prefix/retry-exact-fit-refused"}
EQUIVALENTS = {"equivalent/advance-commuted", "equivalent/prefix-positive"}
DATA = "tls_want_before_plaintext_cannot_refund_or_reselect_data"
HEADER = "tls_started_header_survives_reset_and_forbids_fatal_goaway_at_offset_zero"
SETTINGS = "tls_data_settings_cannot_refund_at_offset_zero_and_timeout_is_terminal"
HUP = "tls_full_hup_or_error_never_calls_provider_or_rearms_retry"
HUP_TIMEOUT = "tls_full_terminal_event_wins_over_fatal_session_timeout"
DATA_RETRY = "assert_eq!(session.tls_output(16384, 3).unwrap().unwrap(), &pinned[..]);"
SETTINGS_RETRY = "assert_eq!(session.tls_output(16384, data.len()).unwrap().unwrap(), &data[..]);"
# Each required named refusal and every permitted related failure has an
# exact test assertion site. No global pool of unrelated TLS failures can
# satisfy a control. The RDHUP test intentionally repeats the same assertion;
# the first real epoll event, not the later rearm, must expose this defect.
WITNESSES = {
    "session/no-early-start": {
        HEADER: ("assert_eq!(session.header_lock, Some(1));", 0), DATA: (DATA_RETRY, 0),
        SETTINGS: (SETTINGS_RETRY, 0)},
    "session/treat-offset0-as-unstarted": {DATA: (DATA_RETRY, 0), SETTINGS: (SETTINGS_RETRY, 0)},
    "session/expire-bypasses-commit": {SETTINGS: ("assert!(session.expire(u64::MAX).is_err());", 0)},
    "session/fatal-goaway-may-splice": {
        DATA: ("assert!(!session.fail(INTERNAL));", 0), SETTINGS: ("assert!(!session.fail(CANCEL));", 0)},
    "session/restart-credit": {SETTINGS: (SETTINGS_RETRY, 0), DATA: (DATA_RETRY, 0)},
    "owner/write-cross-direction": {
        "tls_write_retry_owns_direction_range_and_offset_until_positive_result":
            ("assert_eq!(peer.wire.seen_writes.len(), 1);", 0)},
    "owner/read-cross-released-on-wantread": {
        "tls_ordinary_wait_allows_response_but_cross_read_is_exclusive_and_bounded":
            ("assert_eq!(peer.read_cross, Some(3));", 0)},
    "owner/authenticated-closed-keeps-cross-lock": {
        "tls_cross_read_close_notify_releases_retry_before_shutdown":
            ("assert!(peer.ended && peer.read_cross.is_none() && peer.read_retry.is_none());", 0)},
    "owner/RDHUP-mistaken-for-terminal": {
        "tls_read_half_close_is_readable_but_not_full_terminal_hup":
            ("assert_eq!(readiness.socket_event(1000).unwrap(), Some((token, true, false, false)));", 0)},
    "owner/missed-buffered-probe-step-quota": {
        "tls_read_half_close_keeps_bounded_followup_until_authenticated_end":
            ("assert!(peer.immediate && !peer.ended);", 0)},
    "owner/full-HUP-false-success": {
        HUP: ("assert!(peer.io_turn(false, false, true, &mailbox, 1).is_err());", 0),
        HUP_TIMEOUT: ("assert!(matches!(&error, PeerError::Close));", 0)},
    "owner/terminal-HUP-after-fatal-tick": {
        HUP_TIMEOUT: ("assert!(matches!(&error, PeerError::Close));", 0)},
}
OWNERS = {"//:fang", "//:fang.tests"}
PROGRESS = re.compile(r"^(?:\[\s*\d[\d,]*\s*/\s*\d[\d,]*\]\s*)+")
ACTION = re.compile(r"^ERROR: .*Checking the theorem of (//:fang(?:\.tests)?) failed: \(Exit 1\): rattle failed: "
                    r"error executing RattleTheorem command \(from _library rule target \1\)(?: .*)?$")
DIAGNOSTIC = re.compile(r"^(?:INFO:[ \t]*)?error(?::|\[|\b)", re.I)
END = "ERROR: Build did NOT complete successfully"
FATAL = re.compile(r"^(?:INFO:[ \t]*)?(?:fatal\b|panic(?:ked)?\b|internal (?:compiler )?error\b"
                   r"|segmentation fault\b|killed\b|traceback\b|exception\b"
                   r"|thread .+ panicked\b)", re.I)
FOOTER = re.compile(r"^(?:INFO:[ \t]*)?found\b[^\n]*\berrors?\b[^\n]*$", re.I)
PASS = re.compile(r"^ok\s+(fang::\S+)$")
FAIL = re.compile(r"^FAILED\s+(fang::\S+): (.*)$")
IGNORE = re.compile(r"^ignored (fang::\S+)$")
SUMMARY = re.compile(r"^(\d+) passed, (\d+) failed$")
PANIC = re.compile(r"^panicked at ([^:\s]+):(\d+):(\d+):")

def digest(data):
    return hashlib.sha256(data).hexdigest()

def run(work, arguments, timeout=1800):
    completed = subprocess.run(arguments, cwd=work, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, timeout=timeout)
    print(completed.stdout, flush=True)
    return completed

def bazel(work, command, *args):
    return run(work, ["bazel", command, "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
                      "--sandbox_default_allow_network=false", "--color=no", "--curses=no", *args])

def lines(output):
    return [PROGRESS.sub("", line.strip()) for line in output.splitlines()]

def rejection(result, goal, line_number):
    if result.returncode != 1:
        raise AssertionError("proof mutation did not return ordinary theorem failure")
    records, owner, terminal = {}, None, False
    raw_rows = result.stdout.splitlines()
    rows = lines(result.stdout)
    expected = f"error: \x60http2_session-transport_cursor-{goal}\x60 has goals that its tactic doesn't prove"
    source = re.compile(r"^--> " + re.escape(CURSOR) + r":" + str(line_number) + r":\d+$")
    for pos, row in enumerate(rows):
        if row == END:
            if terminal or set(records) != OWNERS or any(v != [1, 1] for v in records.values()):
                raise AssertionError("incomplete or duplicate terminal proof failure")
            if any(line.strip() for line in raw_rows[pos + 1:]):
                raise AssertionError("nonfinal terminal proof failure")
            terminal, owner = True, None
        elif row.startswith("ERROR:"):
            match = ACTION.fullmatch(row)
            if owner is not None and records[owner] != [1, 1]:
                raise AssertionError("unfinished theorem action")
            if terminal or not match or match[1] in records:
                raise AssertionError("unexpected theorem failure owner or unrelated Bazel error")
            owner = match[1]
            records[owner] = [0, 0]
        elif DIAGNOSTIC.match(row):
            if (owner is None or terminal or row != expected or records[owner] != [0, 0]
                    or pos + 1 == len(rows) or not source.fullmatch(rows[pos + 1])):
                raise AssertionError("unrelated or duplicate diagnostic instead of exact goal")
            records[owner][0] += 1
        elif FOOTER.fullmatch(row):
            if owner is None or terminal or row != "found 1 error" or records[owner] != [1, 0]:
                raise AssertionError("unrelated or duplicate compiler footer")
            records[owner][1] += 1
        elif (FATAL.match(row) or re.match(r"^found \d+ errors?\b", row, re.I)
              or row.lower().startswith("warning:") and "error" in row.lower()):
            raise AssertionError("unexpected failure in theorem log")
    if not terminal or set(records) != OWNERS or any(v != [1, 1] for v in records.values()):
        raise AssertionError("missing dual owner and complete proof error blocks")
    return {"owners": sorted(records), "diagnostics": 2, "footers": 2,
            "log_sha256": digest(result.stdout.encode())}

def parser_controls(result, goal, line_number):
    clean = result.stdout
    expected = f"error: \x60http2_session-transport_cursor-{goal}\x60 has goals that its tactic doesn't prove"
    marker = expected + "\n"
    if clean.count(marker) != 2 or clean.count("found 1 error") != 2 or clean.count(END) != 1:
        raise AssertionError("unexpected actual dual-owner control format")
    cases = {
        "extra-diagnostic": clean.replace(marker, "error: unrelated\n" + marker, 1),
        "progress-prefixed-diagnostic": clean.replace(marker, "[8 / 9] error: unrelated\n" + marker, 1),
        "duplicate-goal": clean.replace(marker, marker + marker, 1),
        "wrong-footer": clean.replace("found 1 error", "found 2 errors", 1),
        "progress-prefixed-footer": clean.replace("found 1 error", "[8 / 9] found 2 errors", 1),
        "missing-terminal": clean.replace(END, "", 1),
        "extra-terminal": clean.replace(END, END + "\n" + END, 1),
        "unexpected-fatal": clean.replace(END, "fatal: compiler crashed\n" + END, 1),
        "trailing-unrelated": clean + "INFO: unrelated trailing output\n",
        "trailing-fatal": clean + "fatal: compiler crashed\n",
        "trailing-progress-error": clean + "[8 / 9] error: unrelated trailing output\n",
        "trailing-progress-only": clean + "[8 / 9] \n",
        "progress-prefixed-thread-panic": clean.replace(marker, "[8 / 9] thread 'rattle' panicked at unexpected\n" + marker, 1),
        "internal-error": clean.replace(marker, "internal error: compiler failure\n" + marker, 1),
        "killed": clean.replace(marker, "Killed\n" + marker, 1),
        "panicked": clean.replace(marker, "panicked at unrelated:1:1:\n" + marker, 1),
        "corrupt-footer": clean.replace("found 1 error", "found extra errors", 1),
        "trailing-footer-text": clean.replace("found 1 error", "found 1 error extra", 1),
        "nonnumeric-trailing-footer": clean.replace("found 1 error", "found extra errors ignored", 1),
        "progress-info-footer": clean.replace("found 1 error", "[8 / 9] INFO: found extra errors ignored", 1),
        "info-fatal": clean.replace(marker, "INFO: fatal: compiler failure\n" + marker, 1),
        "progress-info-fatal": clean.replace(marker, "[8 / 9] INFO: FATAL: compiler failure\n" + marker, 1),
        "multiple-progress-info-fatal": clean.replace(marker, "[8 / 9] [9 / 9] INFO: FATAL: compiler failure\n" + marker, 1),
        "info-error": clean.replace(marker, "INFO: error: unrelated compiler failure\n" + marker, 1),
        "detached-source": clean.replace(CURSOR + ":" + str(line_number) + ":",
                                         CURSOR + ":" + str(line_number + 1) + ":", 1),
    }
    for name, altered in cases.items():
        if altered == clean:
            raise AssertionError("unchanged parser mutation")
        try:
            rejection(subprocess.CompletedProcess(result.args, 1, altered), goal, line_number)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt proof log: " + name)
    # Equivalent progress formatting is recognized, but corruption inside
    # that formatting above still cannot stand in for the actual diagnostic.
    equivalent = clean.replace(marker, "[8 / 9] " + marker, 1)
    rejection(subprocess.CompletedProcess(result.args, 1, equivalent), goal, line_number)
    return sorted(cases) + ["equivalent-progress-prefix"]

def named_tests(work):
    out = {}
    for path in ("src/http2_session.rt", "src/http2_server.rt", "src/readiness.rt"):
        source = (work / path).read_text()
        # A witness is a top-level test function, never an arbitrary panic from its callees.
        for match in re.finditer(r"(?m)^#\[test\]\nfn (\w+)\([^)]*\) \{", source):
            end = source.index("\n}", match.end())
            out["fang::" + Path(path).stem + "::" + match[1]] = (
                path, source.count("\n", 0, match.start()) + 1,
                source.count("\n", 0, end) + 2, source[match.start():end])
    return out

# Pinned compiler/cli/rattle/src/testing.rt::list_of emits exactly a
# 16-digit lowercase hex ID, one space and the fully-qualified name,
# then either nothing, " ignored", or " panics " plus even lowercase
# hex (possibly empty for an unconstrained expected panic), then LF.
TEST_LIST_ROW = re.compile(
    r"([0-9a-f]{16}) (fang::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*)"
    r"(?:( ignored)| panics ((?:[0-9a-f]{2})*))?")

def test_inventory(raw):
    text = raw.decode("utf-8")
    if not text.endswith("\n") or "\r" in text:
        raise AssertionError("incorrect canonical native test-list LF envelope")
    listed, ids = {}, set()
    for entry in text[:-1].split("\n"):
        m = TEST_LIST_ROW.fullmatch(entry)
        if not m or m[1] in ids or m[2] in listed:
            raise AssertionError("invalid or duplicate canonical materialized test-list record")
        ids.add(m[1])
        listed[m[2]] = "ignored" if m[3] else "panics" if m[4] is not None else "normal"
    if not listed:
        raise AssertionError("empty actual test-list inventory")
    return listed

def bind_inventory(listed, names, ignored, panics):
    if (names != {name for name, state in listed.items() if state != "ignored"}
            or ignored != {name for name, state in listed.items() if state == "ignored"}
            or panics != {name for name, state in listed.items() if state == "panics"}):
        raise AssertionError("runner inventory differs from actual complete test list")

def list_controls(raw, baseline):
    rows = raw.decode("utf-8").splitlines()
    names, ignored, panics = set(baseline["executed"]), set(baseline["ignored"]), set(baseline["expected_panics"])
    # Change one actual list cell, then compare to the independently observed
    # runner inventory. A list that omits/duplicates/invents a case cannot pass.
    used = {int(row.split()[0], 16) for row in rows}
    extra = next(i for i in range(len(used) + 1) if i not in used)
    first, name, *_ = rows[0].split()
    wrong_state = first + " " + name + ("" if name in ignored else " ignored")
    normal_index = next(i for i, row in enumerate(rows) if row.split()[1] not in ignored | panics)
    normal_id, normal_name, *_ = rows[normal_index].split()
    wrong_panic = rows[:normal_index] + [normal_id + " " + normal_name + " panics "] + rows[normal_index + 1:]
    mutations = {
        "missing-test-list-record": rows[1:],
        "duplicate-test-list-record": rows + rows[:1],
        "duplicate-test-list-id": rows + [first + " fang::mutant_phantom"],
        "extra-test-list-record": rows + [f"{extra:016x} fang::mutant_phantom"],
        "wrong-test-list-state": [wrong_state] + rows[1:],
        "wrong-test-list-panic-expectation": wrong_panic,
    }
    format_mutations = {
        "short-id": [first[1:] + " " + name] + rows[1:],
        "uppercase-id": ["A" + first[1:] + " " + name] + rows[1:],
        "noncanonical-name": [first + " fang::invalid-name"] + rows[1:],
        "root-only-name": [first + " fang::"] + rows[1:],
        "normal-extra-field": [first + " " + name + " extra"] + rows[1:],
        "ignored-extra-field": [first + " " + name + " ignored extra"] + rows[1:],
        "ignored-trailing-space": [first + " " + name + " ignored "] + rows[1:],
        "panics-missing-space": [first + " " + name + " panics"] + rows[1:],
        "panics-odd-hex": [first + " " + name + " panics 0"] + rows[1:],
        "panics-uppercase-hex": [first + " " + name + " panics AB"] + rows[1:],
        "panics-extra-payload-field": [first + " " + name + " panics 00 extra"] + rows[1:],
        "noncanonical-separator": [first + "  " + name] + rows[1:],
    }
    for label, changed in mutations.items():
        try:
            bind_inventory(test_inventory(("\n".join(changed) + "\n").encode()), names, ignored, panics)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt actual test-list inventory: " + label)
    for label, changed in format_mutations.items():
        try:
            test_inventory(("\n".join(changed) + "\n").encode())
        except AssertionError:
            continue
        raise AssertionError("accepted noncanonical actual test-list row: " + label)
    for label, changed in (("missing-final-lf", raw[:-1]), ("crlf-test-list", raw.replace(b"\n", b"\r\n"))):
        try:
            test_inventory(changed)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt actual test-list envelope: " + label)
    bind_inventory(test_inventory(("\n".join(reversed(rows)) + "\n").encode()), names, ignored, panics)
    # Pinned compiler emits an empty hex string with the final separator
    # when the requested panic message is unconstrained. Parse only these
    # exact canonical shapes. They cannot establish actual test execution.
    canonical_controls = (
        (b"0011223344556677 fang::fixture\n", "normal"),
        (b"0011223344556677 fang::fixture ignored\n", "ignored"),
        (b"0011223344556677 fang::fixture panics 00ab\n", "panics"),
        (b"0011223344556677 fang::fixture panics \n", "panics"),
    )
    for fixture, state in canonical_controls:
        if test_inventory(fixture) != {"fang::fixture": state}:
            raise AssertionError("refused exact pinned canonical test-list shape")
    return sorted(mutations) + sorted(format_mutations) + ["missing-final-lf", "crlf-test-list",
                                "equivalent-test-list-record-order", "four-canonical-test-list-shapes"]

def native(result, work, inventory=None, required=(), case=None):
    seen, passed, failed, ignored, summaries = {}, set(), {}, set(), []
    pending, expected_panics = [], set()
    definitions = named_tests(work)
    # Read the materialized list already bound to the exact generated
    # producer by the native graph gate, and bind panic expectations too.
    manifest = regular(work / "bazel-bin/fang.tests.test-list")
    listed = test_inventory(manifest)
    for row in lines(result.stdout):
        if m := PANIC.match(row):
            pending.append((m[1], int(m[2])))
            continue
        if row.startswith("panicked:"):
            pending.append((None, None))
            continue
        if DIAGNOSTIC.match(row) or row.startswith("ERROR:") or FATAL.match(row) or FOOTER.fullmatch(row):
            raise AssertionError("native control did not reach independent runner cleanly")
        if m := PASS.fullmatch(row):
            state, name = "ok", m[1]
            # The runner can accept a panic only for a test listed as
            # expected to panic, never silently consume a foreign panic.
            if len(pending) != int(listed.get(name) == "panics"):
                raise AssertionError("unexpected or absent panic before successful native case")
            if pending:
                expected_panics.add(name)
            pending = []
            passed.add(name)
        elif m := FAIL.fullmatch(row):
            state, name = "failed", m[1]
            if m[2] != "panicked" or name not in definitions or listed.get(name) != "normal":
                raise AssertionError("unexpected runner failure, not named witness panic")
            path, start, end, _ = definitions[name]
            exact = [(p, no) for p, no in pending if p == path and start <= no <= end]
            if len(exact) != 1 or len(pending) != 1:
                raise AssertionError("missing exact panic site in named witness")
            failed[name] = exact[0]
            pending = []
        elif m := IGNORE.fullmatch(row):
            state, name = "ignored", m[1]
            if pending:
                raise AssertionError("panic before ignored test")
            ignored.add(name)
        else:
            if m := SUMMARY.fullmatch(row):
                summaries.append(tuple(map(int, m.groups())))
            continue
        if name in seen:
            raise AssertionError("duplicate native runner case")
        seen[name] = state
    if pending or summaries != [(len(passed), len(failed))] or not passed:
        raise AssertionError("incomplete native runner inventory or terminal summary")
    names = {name for name, state in seen.items() if state != "ignored"}
    # Bind the actual list supplied to the pinned runner: a baseline that
    # accidentally skipped a test cannot become a smaller accepted inventory.
    bind_inventory(listed, names, ignored, expected_panics)
    if inventory is not None and (names != set(inventory["executed"]) or ignored != set(inventory["ignored"])
                                  or expected_panics != set(inventory["expected_panics"])):
        raise AssertionError("changed native runner inventory")
    wanted = {name for name in definitions if name.split("::")[-1] in required}
    if required:
        if set(WITNESSES) != set(TESTS) or case not in WITNESSES or not set(required) <= WITNESSES[case].keys():
            raise AssertionError("incomplete exact per-case witness inventory")
        allowed = {name for name in definitions if name.split("::")[-1] in WITNESSES[case]}
        if result.returncode != 3 or len(wanted) != len(required) or not wanted <= failed.keys() or not failed.keys() <= allowed:
            raise AssertionError("expected exact per-case targeted runtime refusal only")
        for name, (path, line) in failed.items():
            statement, occurrence = WITNESSES[case][name.split("::")[-1]]
            source_path, start, end, _ = definitions[name]
            exact = [i for i, row in enumerate((work / path).read_text().splitlines(), 1)
                     if start <= i <= end and row.strip() == statement]
            if path != source_path or occurrence >= len(exact) or line != exact[occurrence]:
                raise AssertionError("control hit a different assertion instead of the exact case witness")
    elif result.returncode != 0 or failed:
        raise AssertionError("baseline/equivalent/restored controls must pass")
    return {"executed": sorted(names), "ignored": sorted(ignored), "expected_panics": sorted(expected_panics), "failed": failed,
            "passed_count": len(passed), "failed_count": len(failed),
            "test_list_sha256": digest(manifest), "log_sha256": digest(result.stdout.encode())}

def native_log_controls(result, work, inventory, required, case, evidence):
    raw = result.stdout
    name, (path, line) = next(iter(evidence["failed"].items()))
    marker = re.search(r"(?m)^panicked at " + re.escape(path) + ":" + str(line) + r":\d+:.*$", raw)
    passing = re.search(r"(?m)^ok\s+fang::\S+$", raw)
    failure = re.search(r"(?m)^FAILED\s+" + re.escape(name) + r": panicked$", raw)
    if not marker or not passing or not failure:
        raise AssertionError("missing actual native parser control anchors")
    wrong_panic = marker[0].replace(path + ":" + str(line) + ":", path + ":" + str(line + 1) + ":", 1)
    variants = {
        "wrong-actual-panic-site": raw.replace(marker[0], wrong_panic, 1),
        "wrong-actual-failure-name": raw.replace(failure[0], "FAILED  fang::mutant_phantom: panicked", 1),
        "missing-native-pass": raw.replace(passing[0] + "\n", "", 1),
        "duplicate-native-pass": raw.replace(passing[0], passing[0] + "\n" + passing[0], 1),
        "extra-native-pass": raw.replace(passing[0], passing[0] + "\nok      fang::mutant_phantom", 1),
        "trailing-native-fatal": raw + "fatal: compiler crashed\n",
        "trailing-native-progress-error": raw + "[8 / 9] error: unrelated\n",
        "trailing-native-progress-info-fatal": raw + "[8 / 9] INFO: FATAL: unrelated\n",
        "trailing-native-invalid-footer": raw + "found extra errors ignored\n",
        "native-extra-panic": raw.replace(marker[0], marker[0] + "\n" + marker[0], 1),
    }
    for label, changed in variants.items():
        if changed == raw:
            raise AssertionError("unchanged native log mutation")
        try:
            native(subprocess.CompletedProcess(result.args, 3, changed), work, inventory, required, case)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt actual native witness log: " + label)
    native(result, work, inventory, required, case)
    return sorted(variants) + ["actual-native-log-accepted"]

def core_build(work, negative=False):
    return bazel(work, "build", *(["--keep_going"] if negative else []), "//:fang")

def native_run(work):
    return bazel(work, "test", "--nocache_test_results", "--test_output=all",
                 "--remote_download_regex=^bazel-out/[^/]+/bin/fang[.]tests[.]test-list$", "//:protocol_test")

def positive(work, inventory=None):
    result = core_build(work)
    if result.returncode != 0 or any(DIAGNOSTIC.match(row) or row.startswith("ERROR:") or FATAL.match(row)
                                    for row in lines(result.stdout)):
        raise AssertionError("positive proof build failed")
    return native(native_run(work), work, inventory) | {"proof_log_sha256": digest(result.stdout.encode())}

def profiler(work, witness=None):
    # The compiled ELF oracle writes its receipt to stdout. Keep that stream
    # separate so buffering cannot put the receipt after unittest's footer.
    result = subprocess.run(["python3", "-I", "-m", "unittest", "discover",
                             "-s", "tools/fang-prof", "-p", "test_fang_prof.py", "-v"],
                            cwd=work, capture_output=True, text=True, timeout=180)
    print(result.stdout, result.stderr, sep="", flush=True)
    prefix = "Owned compiled ELF oracle: "
    rows = result.stdout.splitlines()
    if len(rows) != 1 or not rows[0].startswith(prefix):
        raise AssertionError("missing or unexpected profiler oracle output")
    receipts = json.loads(rows[0][len(prefix):])
    if [row["type"] for row in receipts] != ["ET_EXEC", "ET_DYN"]:
        raise AssertionError("wrong profiler ELF variants")
    s = result.stderr
    total = re.findall(r"(?m)^Ran (\d+) tests? in [0-9.]+s$", s)
    names = re.findall(r"(?m)^(\w+) \(test_fang_prof\.\w+\.\w+\) \.\.\. (ok|FAIL|ERROR)$", s)
    if (total != [str(len(PROFILER_INVENTORY))]
            or tuple(sorted(n for n, _ in names)) != PROFILER_INVENTORY):
        raise AssertionError("profiler control inventory missing, duplicate or unexpected")
    failed = tuple(n for n, status in names if status != "ok")
    footers = re.findall(r"(?m)^(?:OK|FAILED[^\n]*)$", s)
    errors = re.findall(r"(?m)^ERROR: (\w+) ", s)
    failure_headers = tuple(re.findall(r"(?m)^FAIL: (\w+) ", s))
    if witness:
        if (result.returncode != 1 or failed != witness or failure_headers != witness
                or footers != [f"FAILED (failures={len(witness)})"]
                or errors or any(status == "ERROR" for _, status in names)):
            raise AssertionError("profiler mutation not rejected by exact assertions")
    elif result.returncode != 0 or failed or footers != ["OK"] or failure_headers or errors:
        raise AssertionError("profiler positive control failed")
    if s.rstrip().splitlines()[-1] != footers[0]:
        raise AssertionError("unexpected trailing profiler output")
    return {"inventory": sorted(n for n, _ in names), "failed": list(failed)}

def regular(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
        raise AssertionError("missing materialized regular proof artifact")
    return path.read_bytes()

def probe_scheme(work, expected):
    package = work / "packages/fang-https-openssl"
    flags = ("--@fang_openssl_backend//:mode=system", "--strip=never",
             "--remote_download_regex=^bazel-out/[^/]+/bin/h2/h2_tls_fixture([.]verdict([.]axioms)?)?$")
    build = bazel(package, "build", *flags, "//h2:h2_tls_fixture")
    if build.returncode != 0:
        raise AssertionError("scheme control did not build the actual authenticated TLS listener")
    target = package / "bazel-bin/h2/h2_tls_fixture"
    verdict = regular(Path(str(target) + ".verdict"))
    if verdict != regular(target):
        raise AssertionError("authenticated scheme witness not the materialized verdict")
    ledger = regular(Path(str(target) + ".verdict.axioms"))
    # Reuse the provider's exact import gate; no unproved fixture substitute.
    subprocess.run(["python3", "-I", "h2/check_ledger.py", "h2", str(target) + ".verdict.axioms"],
                   cwd=package, timeout=30, check=True)
    f = package / "h2/https_h2_integration.py"
    spec = importlib.util.spec_from_file_location("independent_tls_h2_scheme", f)
    wire = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wire)
    results = {}
    with tempfile.TemporaryDirectory(prefix="fang-tls-scheme-") as temp:
        root, _, chains, keys, expired, _, _ = wire.old.credentials(Path(temp))
        args = [str(x) for x in (target, chains[0], keys[0], chains[1], keys[1], expired)]
        with subprocess.Popen(args, stdout=subprocess.PIPE, text=True, restore_signals=True) as server:
            try:
                if not select.select([server.stdout], [], [], 10)[0]:
                    raise AssertionError("authenticated listener did not become ready")
                line = server.stdout.readline()
                if not re.fullmatch(r"READY \d+\n", line):
                    raise AssertionError("unexpected authenticated listener readiness")
                port = int(line.split()[1])
                h2 = wire.h2
                for scheme, code in (("https", 0x87), ("http", 0x86)):
                    with wire.open_tls(port, root, ["h2"], ssl.TLSVersion.TLSv1_3) as sock:
                        wire.begin(sock)
                        block = (bytes((0x82, code)) + h2.literal(4, b"/health")
                                 + h2.literal(1, b"localhost:443") + h2.literal(0, b"localhost:443", b"host"))
                        h2.send(sock, h2.HEADERS, h2.END_HEADERS | h2.END, 1, block)
                        response, body, fields = None, bytearray(), bytearray()
                        for _ in range(32):
                            kind, flags, stream, payload = h2.receive(sock)
                            if kind == h2.WINDOW:
                                continue
                            if stream != 1:
                                raise AssertionError("wrong stream in real authenticated scheme probe")
                            if kind == h2.RST:
                                if response or body or fields or payload != struct.pack("!I", 1):
                                    raise AssertionError("not exact H2 PROTOCOL_ERROR on wrong scheme")
                                results[scheme] = "rst-protocol-error"
                                break
                            if kind in (h2.HEADERS, h2.CONT):
                                fields.extend(payload)
                                if flags & h2.END_HEADERS:
                                    response = h2.response_status(fields)
                            elif kind == h2.DATA:
                                body.extend(payload)
                            else:
                                raise AssertionError("unexpected protocol reply")
                            if flags & h2.END:
                                if response != b"200" or body != b"healthy":
                                    raise AssertionError("not exact healthy authenticated HTTP/2 response")
                                results[scheme] = "200-healthy"
                                break
                        if scheme not in results:
                            raise AssertionError("unterminated scheme response")
                if server.poll() is not None:
                    raise AssertionError("fixture crashed during real scheme controls")
            finally:
                if server.poll() is None:
                    server.kill()
                    server.wait(timeout=10)
    if results != expected:
        raise AssertionError("incorrect real wire scheme acceptance/refusal")
    return {"wire": results, "verdict_sha256": digest(verdict), "ledger_sha256": digest(ledger)}

def mutate(original, case):
    old, new = case["old"], case["new"]
    if old == new or original.count(old) != 1:
        raise AssertionError("nonunique mutation source anchor")
    return original.replace(old, new, 1)

def classify(case):
    name = case["name"]
    if name in EXPECTED_THEOREMS or name in EQUIVALENTS:
        return "proof"
    if name in TESTS:
        return "native"
    if name == SCHEME:
        return "scheme"
    if name in PROF:
        return "profiler"
    raise AssertionError("unknown control case")

def current_goal_line(source, goal):
    # Named goal declaration in the contract source, not a string found in
    # a diagnostic from an unrelated theorem. A source change moves its line.
    matches = [i for i, line in enumerate(source.splitlines(), 1)
               if re.match(r"\s*(?:pub(?:\(super\))? )?(?:safe )?fn " + goal + r"\(", line)]
    if len(matches) != 1:
        raise AssertionError("missing exact source goal declaration")
    return matches[0]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("category", choices=("proof", "native", "scheme", "profiler"))
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--head", required=True)
    parser.add_argument("--base", required=True)
    args = parser.parse_args()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", args.base) or head != args.head:
        raise AssertionError("wrong exact checkout/base")
    cases = json.loads((ROOT / "tests/h2_tls_owner_controls.json").read_text())
    all_names = [c["name"] for c in cases]
    if len(all_names) != 23 or set(all_names) != EXPECTED_THEOREMS | EQUIVALENTS | set(TESTS) | {SCHEME} | set(PROF):
        raise AssertionError("missing or duplicate exact control inventory")
    cases = [c for c in cases if classify(c) == args.category]
    snapshot = subprocess.check_output(["git", "archive", head], cwd=ROOT, timeout=90)
    receipt = {"head": head, "base": args.base, "archive_sha256": digest(snapshot),
               "category": args.category, "cases": []}
    normal = {"https": "200-healthy", "http": "rst-protocol-error"}
    inverse = {"https": "rst-protocol-error", "http": "200-healthy"}
    with tempfile.TemporaryDirectory(prefix="fang-h2-owner-") as temp:
        work = Path(temp)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {c["path"]: (work / c["path"]).read_bytes().decode("utf-8") for c in cases}
        def restore():
            for path, data in originals.items():
                (work / path).write_bytes(data.encode("utf-8"))
        def source_hashes():
            return {path: digest((work / path).read_bytes()) for path in sorted(originals)}
        def baseline(inventory=None):
            if args.category == "scheme":
                return probe_scheme(work, normal)
            if args.category == "profiler":
                return profiler(work)
            return positive(work, inventory)
        try:
            receipt["originals"] = source_hashes()
            receipt["baseline"] = initial = baseline()
            if args.category in ("proof", "native"):
                receipt["test_list_controls"] = list_controls(regular(work / "bazel-bin/fang.tests.test-list"), initial)

                wanted = {name for name in named_tests(work) if name.split("::")[-1] in
                          {w for witnesses in TESTS.values() for w in witnesses}}
                if len(wanted) != len({w for witnesses in TESTS.values() for w in witnesses}) or not wanted <= set(initial["executed"]):
                    raise AssertionError("named TLS owner/session controls absent from baseline inventory")
            for case in cases:
                path, name = case["path"], case["name"]
                change = mutate(originals[path], case)
                (work / path).write_bytes(change.encode("utf-8"))
                entry = {"name": name, "path": path, "source": source_hashes()}
                if name in EXPECTED_THEOREMS:
                    goal = name.split("/")[0]
                    log = core_build(work, negative=True)
                    goal_line = current_goal_line(change, goal)
                    entry["result"] = rejection(log, goal, goal_line)
                    if name == "advance/zero-fabrication":
                        entry["parser_controls"] = parser_controls(log, goal, goal_line)
                elif name in EQUIVALENTS:
                    entry["result"] = positive(work, initial)
                elif name in TESTS:
                    log = native_run(work)
                    entry["result"] = native(log, work, initial, TESTS[name], name)
                    if name == "owner/write-cross-direction":
                        entry["parser_controls"] = native_log_controls(log, work, initial, TESTS[name], name, entry["result"])
                elif name == SCHEME:
                    entry["result"] = probe_scheme(work, inverse)
                else:
                    entry["result"] = profiler(work, PROF[name])
                    if entry["result"]["inventory"] != initial["inventory"]:
                        raise AssertionError("mutated profiler control inventory")
                receipt["cases"].append(entry)
                print("Verified", name, flush=True)
                restore()
                if source_hashes() != receipt["originals"]:
                    raise AssertionError("original source not restored after variant")
            receipt["restored"] = baseline(initial)
            receipt["restored_hashes"] = source_hashes()
            if receipt["restored_hashes"] != receipt["originals"]:
                raise AssertionError("restored archive source changed")
            if args.category == "profiler" and receipt["restored"] != initial:
                raise AssertionError("restored profiler inventory drift")
            if len(receipt["cases"]) != len(cases):
                raise AssertionError("incomplete exact variant evidence")
        finally:
            restore()
            if args.category != "profiler":
                directory = work / "packages/fang-https-openssl" if args.category == "scheme" else work
                subprocess.run(["bazel", "shutdown"], cwd=directory, timeout=120, check=False)
    args.receipt.write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"Completed {len(cases)} exact {args.category} controls with baseline and restoration", flush=True)

if __name__ == "__main__":
    main()
