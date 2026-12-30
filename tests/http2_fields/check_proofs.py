"""Hosted exact semantic HTTP/2 field-bound failures and native positives.

Run only from an exact reviewed CI checkout. No local or public evidence
is claimed by this source-only candidate.
"""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
_GRAPH_SPEC = importlib.util.spec_from_file_location("http2_fields_graph", Path(__file__).with_name("check_graph.py"))
graph = importlib.util.module_from_spec(_GRAPH_SPEC)
_GRAPH_SPEC.loader.exec_module(graph)
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
BOUNDS = Path("src/http2_fields/bounds.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("list_room", "if count > MAX_FIELDS { return None; }", "if count >= MAX_FIELDS { return None; }"),
    ("list_room", "Some(ceiling.min(MAX_LIST_BYTES))", "Some(ceiling)"),
    ("debit_field", "crate::hpack_context::field_cost(name, value)", "crate::hpack_context::field_cost(name, 0)"),
    ("debit_field", "if cost > left { return None; }", "if cost >= left { return None; }"),
    ("debit_field", "Some(left - cost)", "Some(left)"),
    ("body_progress", "current.checked_add(additional)", "current.checked_add(0)"),
    ("body_progress", "if total > limit { return Err(Error::Limit); }", "if total >= limit { return Err(Error::Limit); }"),
    ("body_progress", "if total > limit { return Err(Error::Limit); }", "if total > limit { return Err(Error::Malformed); }"),
    ("body_progress", "if total > size { return Err(Error::Malformed); }", "if total >= size { return Err(Error::Malformed); }"),
    ("complete_length", "Some(size) => body == size,", "Some(size) => body <= size,"),
    ("value_octet", "byte == b'\\t' || (byte >= b' ' && byte != 127)", "byte == b'\\n' || (byte >= b' ' && byte != 127)"),
    ("value_octet", "byte == b'\\t' || (byte >= b' ' && byte != 127)", "byte == b'\\t' || (byte >= b' ' && byte != 126)"),
    ("trailer_prefix_forbidden", "name.starts_with(b\"if-\")", "name.starts_with(b\"if\")"),
    ("trailer_prefix_forbidden", "name.starts_with(b\"sec-websocket-\")", "name.starts_with(b\"sec-websocketx-\")"),
)
EQUIVALENTS = (
    ("list_room", "if count > MAX_FIELDS { return None; }", "if MAX_FIELDS < count { return None; }"),
    ("body_progress", "if total > size { return Err(Error::Malformed); }", "if size < total { return Err(Error::Malformed); }"),
)

TERMINAL = "ERROR: Build did NOT complete successfully"
# Bazel may prefix diagnostic-like lines with ordinary numeric action progress.
# Do not let a prefixed line escape the canonical diagnostic/footer inventory.
LINE_PREFIX = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
ERROR_LINE = LINE_PREFIX + r"error\b[^\n]*"
FOOTER = LINE_PREFIX + r"found\b[^\n]*\berrors?\b[^\n]*$"
CRASH_LINE = LINE_PREFIX + (
    r"(?:INFO:[ \t]*)?(?:fatal\b|panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
    r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)"
)
# Exact reviewed root inventory including the three mapped-field tests.
# Update both this list and the readiness inventory after a base change.
EXPECTED_NATIVE = (
    "fang::a_full_send_buffer_does_not_change_the_response",
    "fang::body_budget::a_growing_reservation_doubles_up_to_the_body_limit",
    "fang::body_budget::reservations_share_one_budget_and_return_it_once",
    "fang::body_budget_is_returned_when_a_request_fails",
    "fang::body_budget_refuses_a_body_that_does_not_fit_and_recovers",
    "fang::body_reader::a_reader_reports_why_a_body_ended_early",
    "fang::body_reader::a_reader_returns_a_complete_body_in_parts",
    "fang::body_reader::a_reader_returns_the_body_and_leaves_the_next_message",
    "fang::body_reader::chunked_reads_stop_at_the_limit_and_the_first_error",
    "fang::buffered_body_respects_both_slice_boundaries",
    "fang::buffered_transport_tests::buffered_transport_does_not_invoke_streaming_callbacks",
    "fang::buffered_transport_tests::buffered_transport_preserves_router_body_and_head_semantics",
    "fang::buffered_transport_tests::buffered_transport_rejects_invalid_counts_and_upgrade",
    "fang::buffered_transport_tests::buffered_transport_reports_only_the_handler_deadline",
    "fang::buffered_transport_tests::chunked_fills_preserve_the_body_and_following_request_at_the_limit",
    "fang::buffered_transport_tests::chunked_reservation_stops_before_the_first_unfunded_byte",
    "fang::buffered_transport_tests::repeated_transport_does_not_dispatch_after_stop",
    "fang::buffered_transport_tests::repeated_transport_gives_each_exchange_empty_request_values",
    "fang::buffered_transport_tests::repeated_transport_gives_each_exchange_its_own_deadline",
    "fang::buffered_transport_tests::repeated_transport_preserves_pipeline_and_closes_at_limit",
    "fang::buffered_transport_tests::repeated_transport_rejects_unsupported_routes_and_pipeline",
    "fang::buffered_transport_tests::streaming_transport_handles_partial_io_and_a_terminal_producer",
    "fang::buffered_transport_tests::streaming_transport_rejects_bad_writes_and_never_terminates_a_failed_stream",
    "fang::closed_admission_after_write_preserves_response_with_kernel_tail",
    "fang::closed_admission_before_chunked_dispatch_leaves_next_request_unread",
    "fang::closed_admission_before_followup_body_read_leaves_body_suffix_unread",
    "fang::closed_admission_before_followup_head_refill_leaves_head_suffix_unread",
    "fang::complete_but_late_write_is_terminal_not_incomplete",
    "fang::complete_request_leaves_only_the_next_message_in_the_connection_buffer",
    "fang::context::tests::a_full_store_rejects_a_new_type_and_keeps_every_value",
    "fang::context::tests::an_empty_store_has_no_value",
    "fang::context::tests::replacement_in_a_full_store_changes_one_value",
    "fang::context::tests::replacement_leaves_room_for_the_last_type",
    "fang::cors::builder_rejects_invalid_and_conflicting_policies",
    "fang::cors::largest_accepted_preflight_fits_response_metadata",
    "fang::cors::list_values_are_bounded_including_separators",
    "fang::cors::origin_answer_needs_the_only_listed_origin",
    "fang::cors::origin_syntax_follows_browser_serialization",
    "fang::cors::requested_names_split_at_commas_and_skip_empty_members",
    "fang::deadline_includes_elapsed_time",
    "fang::held_open_peer_cannot_extend_terminal_drain",
    "fang::held_open_pipeline_stops_discard_at_exact_byte_ceiling",
    "fang::hpack::tests::appendix_c_integers_and_literals",
    "fang::hpack::tests::appendix_c_requests",
    "fang::hpack::tests::appendix_c_responses",
    "fang::hpack::tests::bounded_expansion_and_fragment_limits",
    "fang::hpack::tests::complete_and_partitioned_transitions_agree",
    "fang::hpack::tests::exact_decoded_list_limits",
    "fang::hpack::tests::exact_table_charge_order_and_fragment_boundary",
    "fang::hpack::tests::independent_encoder_all_octets_and_dynamic_reference",
    "fang::hpack::tests::literal_wire_prefix_uses_whole_case_insensitive_names",
    "fang::hpack::tests::malformed_integers_indexes_huffman_and_updates",
    "fang::hpack::tests::outbound_never_indexes_sensitive_fields",
    "fang::hpack::tests::partial_block_failure_discards_context_and_stays_poisoned",
    "fang::html::escapes_entities_and_preserves_other_utf8",
    "fang::html::every_ascii_byte_is_kept_or_spelled_as_its_entity",
    "fang::html::expansion_is_bounded_for_each_entity_width",
    "fang::html::invalid_utf8_is_rejected",
    "fang::html::output_is_bounded_by_body_limit",
    "fang::http2_fields::authority_is_genuinely_normalized_and_rejects_ambiguous_values",
    "fang::http2_fields::buffered_response_maps_status_headers_body_and_head",
    "fang::http2_fields::connect_and_options_asterisk_are_not_routed",
    "fang::http2_fields::expect_is_rejected_by_metadata_mapping_before_any_body_wait",
    "fang::http2_fields::hpack_request_maps_owned_metadata_body_and_authority",
    "fang::http2_fields::length_and_metadata_caps_are_independent",
    "fang::http2_fields::mapped_value_octets_and_trailer_prefixes_keep_the_same_policy",
    "fang::http2_fields::pseudoheaders_and_regular_fields_are_strict",
    "fang::http2_fields::response_fields_omit_length_only_when_trailers_delimit_stream",
    "fang::http2_fields::response_normally_forbidden_fields_are_filtered_defensively",
    "fang::http2_fields::scalar_body_progress_preserves_limit_precedence_and_exact_end",
    "fang::http2_fields::scalar_field_charge_and_mapped_list_limits_are_exact",
    "fang::http2_fields::trailers_are_validated_without_reopening_request_metadata",
    "fang::http2_frame::concatenated_frames_and_partial_continuations",
    "fang::http2_frame::continuation_count_and_compressed_bytes_are_bounded",
    "fang::http2_frame::control_frames_at_every_split",
    "fang::http2_frame::data_headers_priority_and_unknown_frames_at_every_split",
    "fang::http2_frame::field_block_rejects_all_interleaved_types_and_wrong_stream",
    "fang::http2_frame::fixed_headers_reject_invalid_lengths_before_payload",
    "fang::http2_frame::outbound_frames_match_independent_wire_bytes",
    "fang::http2_frame::payload_errors_scope_and_reserved_bits",
    "fang::http2_frame::preface_is_exact_at_every_split_and_preserves_tail",
    "fang::http2_frame::stream_error_preserves_exact_discard_boundary_and_data_accounting_metadata",
    "fang::http2_server::a_closing_connection_ends_at_the_deadline_at_the_byte_limit_or_with_its_peer",
    "fang::http2_server::a_new_connection_takes_a_free_slot_or_the_oldest_closing_one",
    "fang::http2_server::cancelled_waiting_work_reclaims_saturated_slots_but_not_dequeued_work",
    "fang::http2_server::http2_listener_configuration_and_generation_tokens_are_bounded",
    "fang::http2_session::absolute_stream_deadline_does_not_extend_on_data_progress",
    "fang::http2_session::cancelled_callback_retains_global_budget_until_completion_drops",
    "fang::http2_session::context_observes_cancellation_and_deadline_without_owning_socket",
    "fang::http2_session::data_during_early_rejection_restores_only_connection_credit",
    "fang::http2_session::early_response_is_included_in_goaway_before_or_after_first_write",
    "fang::http2_session::excess_stream_credit_is_fatal_only_while_receiving",
    "fang::http2_session::expect_is_answered_without_body_and_then_stream_cancelled",
    "fang::http2_session::foreign_and_replaced_session_completions_never_publish",
    "fang::http2_session::goaway_last_dispatched_and_new_headers_are_not_routed",
    "fang::http2_session::malformed_header_sequence_and_oversize_are_connection_bounded",
    "fang::http2_session::observed_clock_failure_latches_and_blocks_even_an_on_time_completion",
    "fang::http2_session::padded_data_stores_only_content_but_credits_full_wire_length",
    "fang::http2_session::pending_abort_consumes_continuation_without_second_reset",
    "fang::http2_session::preface_headers_data_router_and_partial_output_are_connected",
    "fang::http2_session::queued_work_cancelled_or_expired_before_callback_never_invokes_handler",
    "fang::http2_session::refused_stream_still_updates_hpack_context_for_later_admitted_stream",
    "fang::http2_session::remote_end_cancels_only_unwritten_stream_updates",
    "fang::http2_session::reset_after_partial_header_finishes_cursor_but_never_sends_body",
    "fang::http2_session::reset_after_trailing_header_start_finishes_selected_wire_only",
    "fang::http2_session::response_trailers_follow_body_and_are_not_flow_controlled",
    "fang::http2_session::stalled_stream_does_not_prevent_other_stream_data",
    "fang::http2_session::started_data_reset_finishes_cursor_without_refund",
    "fang::http2_session::unstarted_data_is_not_reused_after_setting_reduction",
    "fang::http2_session::unsupported_producer_is_discarded_on_worker_before_completion",
    "fang::http2_session::zero_credit_data_abuse_is_rate_bounded",
    "fang::http2_session::zero_peer_hpack_table_is_updated_at_every_response_block_start",
    "fang::http2_state::connection_and_stream_receive_credit_are_independent",
    "fang::http2_state::control_and_stream_rate_buckets_bound_abuse",
    "fang::http2_state::depleted_connection_blocks_other_streams_until_credit_arrives",
    "fang::http2_state::exhausted_stream_charges_only_the_connection_on_error",
    "fang::http2_state::first_settings_and_duplicate_settings_are_applied_in_wire_order",
    "fang::http2_state::goaway_freezes_last_processed_and_refuses_new_work",
    "fang::http2_state::headers_trailers_and_dispatch_lifecycle",
    "fang::http2_state::later_settings_in_the_same_frame_cannot_revive_a_refunded_selection",
    "fang::http2_state::padding_and_discard_credit_survive_stream_shutdown_once",
    "fang::http2_state::pending_headers_after_local_abort_discard_without_second_reset",
    "fang::http2_state::refundable_stream_bytes_count_towards_both_overflow_checks",
    "fang::http2_state::reserved_control_positions_cannot_be_consumed_by_normal_work",
    "fang::http2_state::send_window_negative_zero_terminal_and_fair_stream_progress",
    "fang::http2_state::settings_ack_requires_a_completed_local_write",
    "fang::http2_state::settings_reduction_refunds_unstarted_data_before_any_write",
    "fang::http2_state::settings_reduction_tracks_updates_and_commit_across_stream_removal",
    "fang::http2_state::skipped_ids_cannot_open_but_raced_closed_frames_can_be_discarded",
    "fang::http2_state::streams_and_global_admission_are_bounded_and_monotonic",
    "fang::http2_state::unstarted_and_partial_selected_frames_have_distinct_reset_accounting",
    "fang::http2_state::window_overflow_error_scope_and_closed_updates",
    "fang::input_error::collected_errors_are_bounded",
    "fang::input_error::first_errors_are_kept_in_order",
    "fang::input_error::only_rules_are_unprocessable",
    "fang::input_error::unusual_paths_are_escaped_or_refused",
    "fang::json::admission_arithmetic_never_wraps_or_spends_the_closer",
    "fang::json::depth_counts_empty_and_nonempty_containers",
    "fang::json::explicit_document_limits_and_quote_expansion",
    "fang::json::field_counts_root_occurrences_before_reporting_duplicates",
    "fang::json::field_matches_decoded_names_without_normalization",
    "fang::json::field_returns_only_the_requested_value",
    "fang::json::field_uses_existing_byte_and_depth_budgets",
    "fang::json::grammar_consumes_one_complete_value",
    "fang::json::integer_field_classifies_syntax_before_range",
    "fang::json::integer_field_covers_the_exact_range",
    "fang::json::integer_field_uses_unique_decoded_root_names",
    "fang::json::large_borrowed_field_retains_grammar_and_lookup_rules",
    "fang::json::maximum_document_bound_is_real_but_not_unlimited",
    "fang::json::quote_credit_matches_all_escape_widths_and_closer",
    "fang::json::string_round_trip_and_expansion_limits",
    "fang::json_record::explicit_nested_writer_checks_parent_not_child_budget",
    "fang::json_record::explicit_writer_budget_covers_keys_values_commas_and_close",
    "fang::json_record::nested_output_keeps_the_document_limits",
    "fang::json_record::nested_values_make_one_valid_document",
    "fang::json_record::numbers_are_written_without_loss",
    "fang::json_record::record_error_responses_have_exact_status_and_body",
    "fang::json_record::record_errors_separate_missing_duplicate_and_wrong_fields",
    "fang::json_record::record_fields_decode_to_owned_values",
    "fang::json_record::single_buffer_matches_legacy_and_discards_large_storage",
    "fang::json_record::single_buffer_reserves_every_closer_and_rejects_partial_output",
    "fang::json_record::writer_keeps_order_and_reads_back",
    "fang::json_record::writer_limit_covers_the_complete_document",
    "fang::json_tree::explicit_tree_budget_retains_index_and_depth_limits",
    "fang::json_tree::nested_errors_carry_the_path",
    "fang::json_tree::nested_values_are_read_by_name_and_position",
    "fang::json_tree::numbers_round_to_the_nearest_double",
    "fang::json_tree::tree_bounds_values_and_depth",
    "fang::mime::documented_extensions_ignore_ascii_case",
    "fang::mime::only_the_last_extension_is_considered",
    "fang::mime::unmatched_names_use_the_binary_fallback",
    "fang::only_a_followup_that_waits_spends_its_read_budget",
    "fang::only_a_response_that_waits_spends_its_write_budget",
    "fang::only_a_silent_client_that_announced_its_last_request_is_closed_at_once",
    "fang::pool::a_close_that_comes_with_a_request_frees_the_slot",
    "fang::pool::a_drain_waits_for_a_connection_that_returns_to_its_slot",
    "fang::pool::a_failed_wait_reaches_the_acceptor",
    "fang::pool::a_followup_that_arrives_in_time_waits_for_one_more_read_timeout",
    "fang::pool::a_new_connection_replaces_the_oldest_answered_one",
    "fang::pool::a_request_that_arrives_while_a_worker_owns_the_connection_is_reported_again",
    "fang::pool::a_reset_that_comes_with_a_request_frees_the_slot",
    "fang::pool::a_stop_ends_only_the_followups_that_have_not_arrived",
    "fang::pool::a_worker_looks_for_a_ready_report_before_it_rests",
    "fang::pool::adaptive_growth_rechecks_watcher_capacity",
    "fang::pool::adaptive_retires_only_uncalled_resting_workers",
    "fang::pool::an_incomplete_followup_ends_with_the_drain",
    "fang::pool::close_reaches_a_resting_worker",
    "fang::pool::completion::tests::actual_cancel_with_ready_payload_while_mailbox_lock_is_held",
    "fang::pool::completion::tests::actual_del_cancel_with_late_external_producer_retains_charge",
    "fang::pool::completion::tests::actual_eventfd_publication_before_registration_and_last_body_owner",
    "fang::pool::completion::tests::actual_pool_completion_failed_add_or_peer_mod_keeps_last_owner_charge",
    "fang::pool::completion::tests::actual_pool_completion_peer_reset_cancels_but_read_half_close_does_not",
    "fang::pool::completion::tests::actual_pool_completion_ready_busy_delete_failure_and_terminal_turn",
    "fang::pool::completion::tests::actual_pool_completion_stop_serializes_blocked_ready_and_claimed_publications",
    "fang::pool::completion::tests::busy_receiver_preserves_real_oneshot_wake_until_rearm",
    "fang::pool::completion::tests::owned_completion_checks_capacity_draft_and_cancellation",
    "fang::pool::completion::tests::producer_abandonment_rings_without_fake_ready_body",
    "fang::pool::deferred_source_at_last_live_turn_retires_without_invoking_callback",
    "fang::pool::exhausted_slot_is_empty_but_never_reused",
    "fang::pool::extra_budget::tests::completion_reservation_is_atomic_across_count_bytes_nonce_and_stop",
    "fang::pool::extra_budget::tests::concurrent_mixed_kind_last_allowance_has_one_owner",
    "fang::pool::extra_budget::tests::concurrent_three_kinds_share_fixed_last_count_and_byte_admission",
    "fang::pool::extra_budget::tests::exact_issuer_move_and_forget_fail_closed",
    "fang::pool::extra_budget::tests::scalar_and_mixed_admission_exact_bounds",
    "fang::pool::extra_tests::actual_legacy_wait_and_upgrade_share_one_allowance_and_adaptive_has_no_defer",
    "fang::pool::extra_tests::failed_add_and_failed_arm_refund_and_remove_the_actual_wait_registration",
    "fang::pool::extra_tests::failed_reply_start_refunds_before_any_wait_is_published",
    "fang::pool::extra_tests::ready_and_cancel_orders_refund_once_and_callback_does_not_hold_wait_permit",
    "fang::pool::fatal_release_excludes_first_requests",
    "fang::pool::finishing_a_last_turn_does_not_store_a_linger_in_reusable_room",
    "fang::pool::graceful_release_excludes_first_requests",
    "fang::pool::idle_listener_hints_wake_once_and_never_claim_a_lease",
    "fang::pool::late_report_does_not_reach_the_next_connection_of_a_slot",
    "fang::pool::lingering_ends_at_the_time_and_byte_limits",
    "fang::pool::readiness_identity_preserves_the_raw_layout_and_refuses_exhaustion",
    "fang::pool::requests_behind_a_full_buffer_are_served",
    "fang::pool::scheduled_check_covers_first_read_and_followup_wait",
    "fang::pool::suspend_refuses_before_reserving_the_terminal_turn",
    "fang::pool::workers_take_turns_only_while_more_are_busy_than_cpus",
    "fang::protocol::a_decided_head_refuses_further_bytes",
    "fang::protocol::a_refused_field_ends_the_head_at_its_line_and_an_unsupported_coding_at_the_empty_line",
    "fang::protocol::admitted_fields_keep_their_order_spelling_and_inner_whitespace",
    "fang::protocol::application_errors_have_fixed_redacted_wire_forms",
    "fang::protocol::application_statuses_have_exact_status_lines",
    "fang::protocol::attachment_filename_and_body_bounds",
    "fang::protocol::body_replacement_and_policy_invariants",
    "fang::protocol::captures_remain_ranges_in_each_requests_path",
    "fang::protocol::checked_codes_accept_only_registered_unreserved_errors",
    "fang::protocol::chunk_data_byte_updates_body_and_remaining_together",
    "fang::protocol::chunk_line_and_aggregate_limits_include_wire_delimiters_only",
    "fang::protocol::chunk_payload_delimiter_resumes_between_cr_and_lf",
    "fang::protocol::chunk_sizes_and_delimiters_are_strict",
    "fang::protocol::compiled_and_exact_method_misses_are_distinct",
    "fang::protocol::compiled_dispatch_uses_only_complete_matches_in_precedence_order",
    "fang::protocol::completion_metadata_combined_bounds_and_final_status_wire",
    "fang::protocol::configured_cap_follows_head_validation_and_precedes_body_read",
    "fang::protocol::connection_options_follow_version_and_all_field_lines",
    "fang::protocol::content_length_decode_caps_values_and_checks_every_byte",
    "fang::protocol::content_length_step_checks_syntax_even_after_the_limit",
    "fang::protocol::declared_length_reserves_no_more_than_the_default_cap",
    "fang::protocol::every_head_of_up_to_three_fields_follows_the_framing_rules",
    "fang::protocol::every_non_delimiter_byte_is_checked_in_a_target_and_a_field_value",
    "fang::protocol::every_short_run_of_line_bytes_follows_the_line_rules",
    "fang::protocol::explicit_json_request_limits_preserve_media_grammar_and_default",
    "fang::protocol::explicit_json_responses_preserve_body_status_and_head",
    "fang::protocol::field_value_bytes",
    "fang::protocol::fixed_response_bytes",
    "fang::protocol::form_body_rejects_invalid_pairs_without_partial_results",
    "fang::protocol::form_pairs_require_one_matching_media_type",
    "fang::protocol::framing_rules_follow_exact_field_names_in_any_letter_case",
    "fang::protocol::head_accepts_bounded_length_declarations",
    "fang::protocol::head_limits_count_every_byte",
    "fang::protocol::host_authority_is_bounded_and_unambiguous",
    "fang::protocol::html_and_binary_helpers_set_one_explicit_media_type",
    "fang::protocol::http1_request_cannot_attach_http2_trailers",
    "fang::protocol::invalid_request_lines",
    "fang::protocol::json_response_preserves_spelling_and_reserves_media_type",
    "fang::protocol::json_string_response_limits_and_head",
    "fang::protocol::line_errors_preserve_a_recognized_head_method",
    "fang::protocol::media_types_and_cookie_grammar",
    "fang::protocol::metadata_size_and_count_include_helper_fields",
    "fang::protocol::multipart::assembly_enforces_each_limit_at_its_boundary",
    "fang::protocol::multipart::boundary_accepts_token_and_quoted_forms",
    "fang::protocol::multipart::every_input_split_yields_the_same_parts",
    "fang::protocol::multipart::framing_rejects_ambiguous_delimiter_lines",
    "fang::protocol::multipart::part_heads_keep_untrusted_names_as_bytes",
    "fang::protocol::multipart::part_metadata_bounds_are_exact",
    "fang::protocol::nosniff_requires_one_free_field_and_its_full_wire_size",
    "fang::protocol::parser_stops_at_the_first_complete_head",
    "fang::protocol::payload_prefix_stops_before_framing_at_every_split",
    "fang::protocol::query_decoding_is_ordered_and_byte_oriented",
    "fang::protocol::query_limits_count_pairs_not_empty_segments",
    "fang::protocol::query_u64_converts_one_decoded_value",
    "fang::protocol::query_u64_distinguishes_failures_in_order",
    "fang::protocol::raw_target_is_not_decoded_or_normalized",
    "fang::protocol::redirect_validates_path_separately_from_query",
    "fang::protocol::redirects_use_the_chosen_status_and_keep_location_checks",
    "fang::protocol::rejected_fields_and_framing",
    "fang::protocol::request_id_metadata_accounts_for_decimal_width",
    "fang::protocol::response_length_boundary",
    "fang::protocol::response_metadata_rejections_are_atomic",
    "fang::protocol::reusable_responses_are_self_delimited",
    "fang::protocol::statuses_without_content_frame_get_and_head_exactly",
    "fang::protocol::vary_merges_one_name_within_metadata_limits",
    "fang::protocol::wrong_payload_delimiter_bytes_are_malformed_without_appending",
    "fang::readiness::a_full_close_keeps_the_tokens_of_other_registrations",
    "fang::readiness::a_lasting_registration_reports_every_arrival",
    "fang::readiness::a_registration_reports_once_until_it_is_armed_again",
    "fang::readiness::a_reschedule_does_not_consume_the_stop_signal",
    "fang::readiness::only_lasting_registrations_report_an_end",
    "fang::readiness::reusable_wake_remains_readable_across_drain_rearm_race",
    "fang::readiness::shutdown_wakes_multiple_listeners_and_outlives_each_wait",
    "fang::readiness::socket_calls_never_wait_or_raise_a_signal",
    "fang::readiness::writable_interest_is_one_shot_and_can_return_to_readability",
    "fang::referrer_policy::every_policy_has_its_specified_token",
    "fang::request_log::status_numbers_do_not_wrap_or_inspect_diagnostic_data",
    "fang::routing::aggregate_allow_boundary_counts_only_distinct_tokens",
    "fang::routing::completion_route_without_fixed_capability_never_runs_producer",
    "fang::routing::each_optional_policy_alone_reaches_an_ordinary_response",
    "fang::routing::pattern_grammar_and_conflicts",
    "fang::server::a_completion_route_that_never_fits_stops_startup",
    "fang::server::accept_reports_invalid_descriptor_after_poll_hint",
    "fang::server::adaptive_growth_serves_more_waiting_handlers_than_minimum",
    "fang::server::completion_route_actual_wire_precedence_and_one_worker_progress",
    "fang::server::completion_timeout_holds_real_charge_until_external_owner_drops",
    "fang::server::configuration_rejects_out_of_range_limits",
    "fang::server::constant_arrivals_do_not_postpone_deadlines",
    "fang::server::deferred_socket_releases_the_only_worker_and_cancels_pending_on_stop",
    "fang::server::expanded_workers_keep_http_available_and_bound_stream_overload",
    "fang::server::fatal_accept_joins_waiting_workers",
    "fang::server::idle_admission_rechecks_accept_and_stop",
    "fang::server::invalid_adaptive_bounds_return_before_spawning",
    "fang::server::listen_backlog_bounds_and_errors",
    "fang::server::pending_connection_wakes_listener_poll",
    "fang::server::poll_answers_are_hints_or_errors",
    "fang::server::retry_only_pending_connection_accept_errors",
    "fang::server::shortage_pauses_admission_until_it_ends",
    "fang::server::spurious_poll_wake_backs_off_before_polling_again",
    "fang::server::stop_ends_a_shortage",
    "fang::server::teardown_serializes_listener_release_and_queued_dispatch",
    "fang::server::waits_share_one_count_and_hold_one_descriptor_each",
    "fang::server::websocket_upgrade_parks_sessions_and_preserves_http_capacity",
    "fang::stopped_idle_worker_does_not_start_a_followup_head_or_body_read",
    "fang::stream::nonreading_peer_fills_socket_then_releases_only_worker",
    "fang::stream_tests::client_observes_first_chunk_while_producer_is_gated",
    "fang::stream_tests::post_middleware_finishes_or_discards_stream_before_commit",
    "fang::stream_tests::terminal_streams_frame_only_complete_admitted_units",
    "fang::stream_tests::unsupported_suppressed_and_replaced_producers_never_run",
    "fang::terminal_drain_progress_does_not_restart_total_budget",
    "fang::terminal_response_survives_kernel_buffered_pipeline_tail",
    "fang::text_input::conversions_read_the_whole_value",
    "fang::text_input::lookup_counts_exact_names_in_order",
    "fang::text_input::repeated_names_are_refused_without_their_values",
    "fang::text_input::text_conversions_name_the_field",
    "fang::trusted_proxies::a_network_matches_exactly_its_leading_bits",
    "fang::trusted_proxies::client_is_the_nearest_untrusted_hop",
    "fang::trusted_proxies::every_short_field_list_follows_the_walk",
    "fang::trusted_proxies::invalid_networks_are_rejected",
    "fang::trusted_proxies::networks_match_whole_prefixes",
    "fang::websocket::close_payloads",
    "fang::websocket::decoder_does_not_reserve_unreceived_payload",
    "fang::websocket::decoder_parks_partial_headers_and_payloads",
    "fang::websocket::decoder_rejects_invalid_utf8_before_frame_or_message_ends",
    "fang::websocket::fragmented_message_errors_and_bound",
    "fang::websocket::fragmented_utf8_and_control_frames",
    "fang::websocket::handshake_requires_single_key_version_and_explicit_origin",
    "fang::websocket::masked_hello_and_partial_header",
    "fang::websocket::minimally_encoded_lengths",
    "fang::websocket::parked_output_is_bounded_and_releases_capacity",
    "fang::websocket::readiness_session_processes_buffered_and_partial_frames",
    "fang::websocket::rejects_reserved_unmasked_and_nonminimal_frames",
    "fang::websocket::rfc_accept_key",
    "fang::websocket::utf8_state_rejects_non_scalar_and_incomplete_sequences",
    "fang::worker_policy::grows_only_under_observed_pressure_and_within_bounds",
    "fang::worker_policy::rejects_bad_limits_and_inconsistent_snapshots",
    "fang::worker_policy::retires_only_resting_workers_after_continuous_quiet",
    "fang::write_deadline_is_an_independent_total_budget",
)


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError("missing or repeated mutation anchor")
    return source.replace(old, new, 1)


def run(directory, command, target, negative=False):
    opts = ["--keep_going"] if negative else []
    if command == "test":
        opts += ["--nocache_test_results", "--test_output=all", graph.DOWNLOAD]
    return subprocess.run(
        ["bazel", command, *opts, "--color=no", "--curses=no",
         "--sandbox_default_allow_network=false", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         target], cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1200)


def require_native(run):
    text = run.stdout
    flags = re.MULTILINE | re.IGNORECASE
    if (run.returncode or re.search(ERROR_LINE, text, flags)
            or re.search(FOOTER, text, flags)
            or re.search(CRASH_LINE, text, flags)
            or re.search(r"\bcompiler panicked\b", text, flags)):
        raise AssertionError("native compiler/test process failed or emitted an unrelated diagnostic")
    starts = list(re.finditer(r"^=+ Test output for //:protocol_test:$", text, re.MULTILINE))
    ends = list(re.finditer(r"^=+$", text, re.MULTILINE))
    if len(starts) != 1 or len(ends) != 1 or ends[0].start() <= starts[0].end():
        raise AssertionError("missing or repeated exact native test output block")
    block = text[starts[0].end():ends[0].start()].splitlines()
    if not block or block[0] != "":
        raise AssertionError("malformed native output block boundary")
    block = block[1:]
    summary = str(len(EXPECTED_NATIVE)) + " passed, 0 failed"
    if not block or block[-1] != summary:
        raise AssertionError("incomplete or nonterminal native test summary")
    observed = []
    for line in block[:-1]:
        name = re.fullmatch(r"ok[ \t]+(fang::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*)", line)
        if name is None:
            raise AssertionError("unrecognized native test line")
        observed.append(name.group(1))
    # A self-consistent count is insufficient: each exact expected root
    # test must run once, and no unrelated test may stand in for one.
    if len(EXPECTED_NATIVE) != len(set(EXPECTED_NATIVE)) or sorted(observed) != list(EXPECTED_NATIVE):
        raise AssertionError("wrong complete exact native test inventory")
    summary_lines = list(re.finditer(LINE_PREFIX + r"\d+[ \t]+passed,[ \t]+\d+[ \t]+failed[^\n]*$",
                                    text, flags))
    statuses = list(re.finditer(LINE_PREFIX + r"(?:ok|failed|ignored|skipped)\b[^\n]*$",
                               text, flags))
    if (len(summary_lines) != 1 or summary_lines[0].group() != summary
            or not starts[0].end() < summary_lines[0].start() < ends[0].start()
            or len(statuses) != len(EXPECTED_NATIVE)
            or any(not starts[0].end() < item.start() < ends[0].start() for item in statuses)):
        raise AssertionError("native result or summary escaped exact test block")
    passed = list(re.finditer(r"^//:protocol_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", text, re.MULTILINE))
    executed = list(re.finditer(r"^Executed 1 out of 1 test: 1 test passes\.$", text, re.MULTILINE))
    build_ok = list(re.finditer(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$", text, re.MULTILINE))
    if len(passed) != 1 or len(executed) != 1 or len(build_ok) != 1:
        raise AssertionError("missing/repeated exact uncached Bazel test success")
    # Actual #518 native job 159901949792 (05:02:45 and 05:18:49 UTC)
    # prints Build completed first; pristine (04:58:14 UTC) prints it
    # last. Bazel combines two output streams. Admit exactly those two
    # terminal sequences, not arbitrary trailing or interleaved INFO.
    size_warning = ("There were tests whose specified size is too big. Use the "
                    "--test_verbose_timeout_warnings command line option to see which ones these are.")
    process_summary = re.compile(
        r"INFO: [1-9][0-9]* processes?: "
        r"[0-9]+ (?:action cache hit|disk cache hit|internal|processwrapper-sandbox|linux-sandbox|local)"
        r"(?:, [0-9]+ (?:action cache hit|disk cache hit|internal|processwrapper-sandbox|linux-sandbox|local))*\.")
    markers = sorted((passed[0], executed[0], build_ok[0]), key=lambda item: item.start())
    if not ends[0].end() < markers[0].start():
        raise AssertionError("native success markers precede completion of test block")
    tail = [line for line in text[markers[0].start():].splitlines() if line.strip()]
    p, e, b = passed[0].group(), executed[0].group(), build_ok[0].group()
    # Only the actual standard size warning is permitted, at most once.
    # In the build-last order the standard process summary may follow it.
    if text.count(size_warning) != tail.count(size_warning) or tail.count(size_warning) > 1:
        raise AssertionError("misplaced/repeated Bazel size warning")
    if len(tail) >= 3 and tail[:2] == [p, e] and tail[-1] == b:
        middle = tail[2:-1]
        if middle and middle[0] == size_warning:
            middle = middle[1:]
        valid = not middle or (len(middle) == 1 and process_summary.fullmatch(middle[0]))
    else:
        valid = tail == [b, p, e] or tail == [b, p, e, size_warning]
    if not valid:
        raise AssertionError("unexpected/nonterminal exact uncached Bazel test success")
    return len(observed)


def native_log_controls(run):
    # Corrupt copies of each actual successful native run; do not
    # manufacture a positive log. Correlated count changes still fail.
    original = run.stdout
    names = list(re.finditer(r"^ok[ \t]+fang::[^\n]+$", original, re.MULTILINE))
    if len(names) != len(EXPECTED_NATIVE):
        raise AssertionError("wrong actual native controls inventory")
    name, second_name = names[:2]
    summary = re.search(r"^" + str(len(EXPECTED_NATIVE)) + r" passed, 0 failed$", original, re.MULTILINE)
    terminal = re.search(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$", original, re.MULTILINE)
    passed = re.search(r"^//:protocol_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", original, re.MULTILINE)
    executed = re.search(r"^Executed 1 out of 1 test: 1 test passes\.$", original, re.MULTILINE)
    if None in (name, summary, terminal, passed, executed):
        raise AssertionError("missing actual native log canary loci")
    def drop(line):
        end = line.end()
        if original[end:end + 1] == "\n":
            end += 1
        return original[:line.start()] + original[end:]
    def before_summary(line):
        return original[:summary.start()] + line + "\n" + original[summary.start():]
    def before_terminal(line):
        return original[:terminal.start()] + line + "\n" + original[terminal.start():]
    # Each candidate log retains its actual terminal ordering, including
    # the standard size warning and process summary where actually present.
    def before_first_marker(line):
        start = min(passed.start(), executed.start(), terminal.start())
        return original[:start] + line + "\n" + original[start:]
    variants = [
        (drop(name).replace(summary.group(), str(len(EXPECTED_NATIVE) - 1) + " passed, 0 failed", 1), 0),
        (drop(name), 0),
        (original.replace(name.group(), "ok      fang::http2_fields::unexpected_test", 1), 0),
        (original.replace(name.group(), second_name.group(), 1), 0),
        (before_summary(name.group()).replace(summary.group(), str(len(EXPECTED_NATIVE) + 1) + " passed, 0 failed", 1), 0),
        (before_summary("[8 / 9] error: unrelated native diagnostic"), 0),
        (before_terminal("[8 / 9] error: unrelated native diagnostic"), 0),
        (before_terminal("[8 / 9] found 2 errors"), 0),
        (before_terminal("[8 / 9] 1 passed, 0 failed"), 0),
        (before_terminal("[8 / 9] ok      fang::http2_fields::unexpected_test"), 0),
        (drop(summary), 0),
        (before_summary(summary.group()), 0),
        (original.replace(summary.group(), str(len(EXPECTED_NATIVE) - 1) + " passed, 1 failed", 1), 0),
        (drop(passed), 0),
        (drop(executed), 0),
        (drop(terminal), 0),
        (before_terminal(terminal.group()), 0),
        (original + "\nINFO: trailing output", 0),
        (original + "\nThere were tests whose specified size is too big. Unknown warning.", 0),
        (original + "\nINFO: 1 process: 1 internal.", 0),
        (original + "\nThere were tests whose specified size is too big. Use the "
         "--test_verbose_timeout_warnings command line option to see which ones these are.\n"
         "There were tests whose specified size is too big. Use the "
         "--test_verbose_timeout_warnings command line option to see which ones these are.", 0),
        (original[:executed.start()] + "INFO: unrelated interleaved output\n" + original[executed.start():], 0),
        (before_first_marker("INFO: fatal: unrelated native failure"), 0),
        (before_first_marker("[8 / 9] INFO: FATAL: unrelated native failure"), 0),
        (before_first_marker("ok      unrelated::other_test"), 0),
        (before_first_marker("[8 / 9] ignored unrelated::other_test"), 0),
        (before_terminal("[8 / 9] FATAL: unrelated native failure"), 0),
        (before_terminal("thread 'main' panicked at synthetic control"), 0),
        (original, 1),
    ]
    for text, code in variants:
        if text == original and code == 0:
            raise AssertionError("non-mutating native log control")
        try:
            require_native(subprocess.CompletedProcess(run.args, code, text))
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt native success evidence")
    return len(variants)


def successful(directory, case):
    build = run(directory, "build", "//:fang")
    if build.returncode != 0:
        print(build.stdout, flush=True)
        raise AssertionError(case + ": clean production/theorem build failed")
    native = run(directory, "test", "//:protocol_test")
    print(native.stdout, flush=True)
    count = require_native(native)
    result = {"case": case, "native_count": count,
              "log_sha256": hashlib.sha256(native.stdout.encode()).hexdigest()}
    result["finite_native_log_controls"] = native_log_controls(native)
    # Bind this actual positive to the checked, materialized compiler output,
    # full generated test-list and no-fallback native publication. Run the
    # finite graph/list controls on the pristine actual graph only; every
    # subsequent equivalent/restored snapshot still receives the full check.
    result["proof_graph"] = graph.validate(directory, EXPECTED_NATIVE, controls=case == "pristine")
    print(case + ": accepted; actual complete uncached native HTTP/2 field controls passed", flush=True)
    return result


def diagnostic(module, name):
    return (r"^error: `" + re.escape("http2_fields-bounds-" + name) +
            r"` has goals that its tactic doesn't prove\n[ ]+--> src/http2_fields/bounds\.rt:([1-9]\d*):([1-9]\d*)$")


def require_rejection(run, module, name):
    pattern = diagnostic(module, name)
    text = run.stdout
    errors = list(re.finditer(r"^error: .*", text, re.MULTILINE))
    matches = list(re.finditer(pattern, text, re.MULTILINE))
    actions = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    terminals = [item for item in actions if item.group() == TERMINAL]
    canonical = list(re.finditer(ERROR_LINE, text, re.MULTILINE | re.IGNORECASE))
    recognized = {item.start() for item in (*errors, *actions)}
    crash = (re.search(CRASH_LINE, text, re.MULTILINE | re.IGNORECASE)
             or re.search(r"\bfatal\b|\bcompiler panicked\b", text, re.IGNORECASE))
    if (run.returncode != 1 or len(matches) != 2 or [m.start() for m in matches] != [m.start() for m in errors]
            or len(actions) != 3 or len(terminals) != 1 or terminals[0] is not actions[-1]
            or text[terminals[0].end():].strip() or crash
            or {m.start() for m in canonical} != recognized):
        raise AssertionError("incomplete or unrelated proof rejection")
    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$")
    owners, positions, count_positions = {}, [], []
    for index, action in enumerate(actions[:-1]):
        owner = owner_pattern.fullmatch(action.group())
        if not owner or owner.group(1) in owners:
            raise AssertionError("unattributed, repeated or non-exact theorem action")
        segment = text[action.end():actions[index + 1].start()]
        found = list(re.finditer(pattern, segment, re.MULTILINE))
        footers = list(re.finditer(FOOTER, segment, re.MULTILINE | re.IGNORECASE))
        if (len(found) != 1 or len(footers) != 1 or footers[0].group() != "found 1 error"
                or footers[0].start() < found[0].end()):
            raise AssertionError("missing or repeated attributed semantic diagnostic/footer")
        owners[owner.group(1)] = [int(found[0].group(1)), int(found[0].group(2))]
        positions.append(action.end() + found[0].start())
        count_positions.append(action.end() + footers[0].start())
    if (set(owners) != {"//:fang", "//:fang.tests"}
            or positions != [m.start() for m in matches]
            or count_positions != [m.start() for m in re.finditer(FOOTER, text, re.MULTILINE | re.IGNORECASE)]):
        raise AssertionError("incomplete exact dual-owner diagnostic attribution")
    return owners


def rejection_controls(run, module, name):
    original = run.stdout
    diag = re.search(diagnostic(module, name), original, re.MULTILINE)
    counts = list(re.finditer(FOOTER, original, re.MULTILINE | re.IGNORECASE))
    if diag is None or len(counts) != 2:
        raise AssertionError("no actual diagnostic/control fixture")
    a, b = counts
    terminal = original.rindex(TERMINAL)
    def drop(item):
        return original[:item.start()] + original[item.end():]
    def before_terminal(line):
        return original[:terminal] + line + "\n" + original[terminal:]
    variants = [
        (drop(diag), 1),
        (original[:diag.end()] + "\n" + diag.group() + original[diag.end():], 1),
        (original.replace("failed: (Exit 1): rattle failed:", "failed: (Exit 2): rattle failed:", 1), 1),
        (original.replace("//:fang.tests", "//:fang"), 1),
        (before_terminal("fatal error: planted control"), 1),
        (before_terminal("thread 'main' panicked at planted control"), 1),
        (before_terminal("error: unrelated planted control"), 1),
        (before_terminal("[8 / 9] error: unrelated planted control"), 1),
        (before_terminal("[8 / 9] found 2 errors"), 1),
        (before_terminal("[8 / 9] FATAL: unrelated planted control"), 1),
        (before_terminal("[8 / 9] thread 'main' panicked at planted control"), 1),
        (before_terminal("[ 1,008 / 1,009] ERROR: unrelated planted control"), 1),
        (before_terminal("[8 / 9] Found 1 error"), 1),
        (diag.group() + "\n" + original, 1),
        (drop(a), 1),
        (drop(b), 1),
        (original[:a.start()] + "found 0 errors" + original[a.end():], 1),
        (original[:a.end()] + "\n" + a.group() + original[a.end():], 1),
        (original[:diag.start()] + a.group() + "\n" + original[diag.start():a.start()] + original[a.end():], 1),
        (original[:a.start()] + original[a.end():b.end()] + "\n" + a.group() + original[b.end():], 1),
        (a.group() + "\n" + original, 1),
        (original[:a.end()] + "\nFound 1 error" + original[a.end():], 1),
        (original[:terminal] + original[terminal + len(TERMINAL):], 1),
        (before_terminal(TERMINAL), 1),
        (original[:terminal + len(TERMINAL)] + "\nextra output", 1),
        (original, 0),
    ]
    for text, code in variants:
        if text == original and code == 1:
            raise AssertionError("non-mutating actual-log control")
        try:
            require_rejection(subprocess.CompletedProcess(run.args, code, text), module, name)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt proof rejection envelope")
    return len(variants)



def main():
    if (os.environ.get("RATTLE_COMMIT") != PIN
            or (ROOT / ".bazelversion").read_text().strip() != "9.3.1"
            or subprocess.check_output(["bazel", "--version"], cwd=ROOT, timeout=30, text=True).strip() != "bazel 9.3.1"):
        raise AssertionError("wrong pinned compiler/Bazel")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if head != os.environ["H2_FIELDS_HEAD"] or not re.fullmatch(r"[0-9a-f]{40}", head):
        raise AssertionError("wrong exact checkout")
    base = os.environ.get("H2_FIELDS_BASE", "")
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise AssertionError("wrong base")
    archive = subprocess.check_output(["git", "archive", head, "--", *INPUTS], cwd=ROOT, timeout=60)
    report = {"head": head, "base": base, "compiler": PIN, "bazel_version": "9.3.1",
              "archive_sha256": hashlib.sha256(archive).hexdigest(), "positive": [], "negative": []}
    with tempfile.TemporaryDirectory(prefix="fang-http2-fields-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
            tar.extractall(work, filter="data")
        path = work / BOUNDS
        original = path.read_bytes()
        def rewrite(source):
            path.write_bytes(source)
            if path.read_bytes() != source:
                raise AssertionError("actual source bytes differ")
        try:
            report["positive"].append(successful(work, "pristine"))
            # Each logically equivalent guard is tested on its own snapshot,
            # then both are composed and tested once. None overwrites another.
            combined = original.decode()
            for index, (name, old, new) in enumerate(EQUIVALENTS):
                changed = replace_one(original.decode(), old, new)
                combined = replace_one(combined, old, new)
                rewrite(changed.encode())
                report["positive"].append(successful(work, "equivalent-" + str(index + 1)))
                rewrite(original)
            rewrite(combined.encode())
            if any(path.read_text().count(old) != 0 or path.read_text().count(new) != 1
                   for _, old, new in EQUIVALENTS):
                raise AssertionError("combined equivalent source anchor mismatch")
            report["equivalent_controls"] = len(EQUIVALENTS)
            report["equivalent_source_sha256"] = hashlib.sha256(combined.encode()).hexdigest()
            report["positive"].append(successful(work, "equivalent-combined"))
            rewrite(original)
            for index, (name, old, new) in enumerate(CASES):
                changed = replace_one(original.decode(), old, new).encode()
                rewrite(changed)
                failure = run(work, "build", "//:fang", negative=True)
                print(failure.stdout, flush=True)
                owners = require_rejection(failure, "http2_fields-bounds", name)
                if index == 0:
                    report["finite_actual_log_controls"] = rejection_controls(failure, "http2_fields-bounds", name)
                report["negative"].append({"case": index + 1, "theorem": "http2_fields-bounds-" + name,
                    "owners": owners, "source_sha256": hashlib.sha256(changed).hexdigest(),
                    "log_sha256": hashlib.sha256(failure.stdout.encode()).hexdigest()})
                print("Both exact theorem owners reject http2_fields-bounds-" + name, flush=True)
                rewrite(original)
            report["positive"].append(successful(work, "restored"))
            if path.read_bytes() != original:
                raise AssertionError("restored source mismatch")
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)
    report["restored_source_sha256"] = hashlib.sha256(original).hexdigest()
    evidence = Path(os.environ["H2_FIELDS_EVIDENCE_DIR"])
    evidence.mkdir(mode=0o700, parents=True, exist_ok=True)
    (evidence / "mutations.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
