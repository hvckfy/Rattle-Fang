#!/usr/bin/env python3
"""Bind a focused hosted positive proof/native run before any benchmark.

This is not the final mutation, full ordinary baseline, or merge gate.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess


BASE = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
CANDIDATE = "d5c1ddb13abfe82544e6cc8a8f81ae0ee14e57c3"
V1 = "c51722d36006c93bfb21f270c22fe8612fdcbdb8"
V1_TREE = "a491f0ec87729f261146cc47556de03267171556"
V2 = "d2dd4c8443c7eadf559f0ba333c0347fb4b35db6"
V2_TREE = "3a6107035049034068b38307a2596a26b7ce15a0"
TREE = "beb8e6c689dc6b6952364c984cabf88bfd717794"
NATIVE_INVENTORY = "b4368ea8d91a1e7372d1e4f3eaf97808ac9f1b02e1548814e3090031c4d202ec"
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
FAULTS = {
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
}


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 16 * 1024 * 1024,
            "missing or unbounded focused proof input")
    return path.read_bytes()


def exchange_receipt(raw):
    text = raw.decode("utf-8", errors="strict")
    prefix = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
    require(not re.search(prefix + r"(?:ERROR:|fatal\b|panic(?:ked)?\b|internal compiler error\b|segmentation fault\b|killed\b)",
                          text, re.MULTILINE | re.IGNORECASE), "exchange reported fatal diagnostic")
    require(not re.search(r"^//tests:exchange_loopback_test[^\n]*\(cached\)", text, re.MULTILINE),
            "exchange reported cached result")
    require(len(re.findall(r"^INFO: Build completed successfully, [1-9]\d* total actions?$", text, re.MULTILINE)) == 1
            and len(re.findall(r"^//tests:exchange_loopback_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", text, re.MULTILINE)) == 1
            and len(re.findall(r"^Executed 1 out of 1 test: 1 test passes\.$", text, re.MULTILINE)) == 1,
            "exchange completion missing or duplicated")
    start = list(re.finditer(r"^=+ Test output for //tests:exchange_loopback_test:$", text, re.MULTILINE))
    end = list(re.finditer(r"^=+$", text, re.MULTILINE))
    require(len(start) == len(end) == 1 and start[0].end() < end[0].start()
            and text[start[0].end():end[0].start()] == "\nexited with 0\n"
            and len(re.findall(r"^exited with [0-9]+$", text, re.MULTILINE)) == 1,
            "exchange exact fresh native output missing or invalid")
    return {"target": "//tests:exchange_loopback_test", "test_exit": 0, "native_exit": 0,
            "log_bytes": len(raw), "log_sha256": sha(raw)}


def exchange_controls():
    # Synthetic envelope only; this does not attest execution.
    valid = ("==================== Test output for //tests:exchange_loopback_test:\n"
             "exited with 0\n====================\n"
             "INFO: Build completed successfully, 1 total action\n"
             "//tests:exchange_loopback_test PASSED in 1.0s\n"
             "Executed 1 out of 1 test: 1 test passes.\n")
    exchange_receipt(valid.encode())
    bad = (
        valid.replace("exited with 0", "exited with 1"),
        valid.replace("exited with 0\n", ""),
        valid.replace("exited with 0\n", "exited with 0\nexited with 0\n"),
        valid.replace("PASSED in", "(cached) PASSED in"),
        valid.replace("PASSED in", "FAILED in"),
        valid.replace("Test output for //tests:exchange_loopback_test", "Test output for //tests:wrong"),
        valid.replace("INFO: Build completed", "[8 / 9] ERROR: unrelated control\nINFO: Build completed"),
        valid + "Executed 1 out of 1 test: 1 test passes.\n",
    )
    for rejected in bad:
        try:
            exchange_receipt(rejected.encode())
        except AssertionError:
            continue
        raise AssertionError("corrupt exchange envelope accepted")
    return len(bad)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--build-log", type=Path, required=True)
    parser.add_argument("--native-log", type=Path, required=True)
    parser.add_argument("--exchange-log", type=Path, required=True)
    parser.add_argument("--graph-receipt", type=Path, required=True)
    parser.add_argument("--synthetic-envelope-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.workspace.resolve(strict=True)

    def git(*words):
        return subprocess.check_output(["git", "-C", str(root), *words], text=True).strip()

    require(re.fullmatch(r"[0-9a-f]{40}", args.head) is not None
            and args.head == CANDIDATE and git("rev-parse", "HEAD") == args.head
            and git("rev-parse", "HEAD^") == V2 and git("rev-parse", "HEAD^^") == V1
            and git("rev-parse", "HEAD^^^") == BASE
            and git("rev-parse", V2+"^{tree}") == V2_TREE
            and git("rev-parse", V1+"^{tree}") == V1_TREE and git("rev-parse", "HEAD^{tree}") == TREE
            and git("diff", "--name-only", "HEAD", "--") == "",
            "wrong exact active-notified source")
    require(os.environ["FANG_PROOF_HEAD"] == args.head and os.environ["FANG_PROOF_BASE"] == BASE
            and os.environ["RATTLE_COMMIT"] == PIN
            and subprocess.check_output(["bazel", "--version"], cwd=root, text=True).strip() == "bazel 9.3.1",
            "wrong focused proof identity")
    checker = runpy.run_path(str(root / "tests/readiness_identity/check_proofs.py"))
    shard = runpy.run_path(str(root / "tests/readiness_identity/shard_gate.py"))
    require(len(checker["NATIVE_NAMES"]) == 320 and FAULTS <= set(checker["NATIVE_NAMES"]),
            "wrong exact candidate static native inventory")
    synthetic_raw = read(args.synthetic_envelope_receipt)
    synthetic = shard["exact_json"](synthetic_raw)
    synthetic_keys = {"schema","status","research_commit","head","base","tree","event","run_id","run_attempt",
                      "native_name_count","native_inventory_sha256","source_manifest_sha256","snapshot_sha256",
                      "synthetic_rejection_controls","actual_mutations_not_run"}
    require(set(synthetic) == synthetic_keys and synthetic["schema"] == 1
            and synthetic["status"] == "synthetic-controls-only-not-actual-proof"
            and synthetic["research_commit"] == os.environ["GITHUB_SHA"]
            and synthetic["head"] == args.head and synthetic["base"] == BASE and synthetic["tree"] == TREE
            and synthetic["event"] == "push" and synthetic["run_id"] == os.environ["GITHUB_RUN_ID"]
            and synthetic["run_attempt"] == os.environ["GITHUB_RUN_ATTEMPT"] == "1"
            and synthetic["native_name_count"] == 320 and synthetic["synthetic_rejection_controls"] == 67
            and synthetic["native_inventory_sha256"] == NATIVE_INVENTORY
            and synthetic["actual_mutations_not_run"] is True
            and all(shard["hash_value"](synthetic[key]) for key in ("native_inventory_sha256","source_manifest_sha256","snapshot_sha256")),
            "missing exact scoped synthetic envelope receipt")
    graph_raw = read(args.graph_receipt)
    graph = shard["exact_json"](graph_raw)
    publication = shard["verify_graph"](graph, {"head_sha": args.head, "base_sha": BASE,
                                               "rattle_commit": PIN, "bazel_version": "9.3.1"})
    verdict, = (r for r in graph["checked_actions"] if r["step"] == "verdict")
    ledger = root / (verdict["output"] + ".axioms")
    require(not ledger.is_symlink() and (not ledger.exists() or (ledger.is_file() and ledger.stat().st_size == 0)),
            "nonempty/unexpected actual proof axioms ledger")
    native_raw = read(args.native_log)
    build_raw = read(args.build_log)
    baseline = shard["baseline_log_controls"]("readiness-identity", build_raw, native_raw)
    options = ["--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
               "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
               "--disk_cache=" + str(Path.home() / ".cache/rattle-proofs"), checker["NATIVE_DOWNLOAD"]]
    baseline["native_roster"] = checker["actual_test_roster"](
        root, native_raw.decode("utf-8", errors="strict"), verdict, options)
    shard["verify_baseline"](baseline, "readiness-identity")
    require(baseline["native_test_count"] == 320
            and baseline["native_inventory_sha256"] == synthetic["native_inventory_sha256"],
            "actual native roster differs from exact active-notified inventory")
    result = {"schema": 1, "status": "focused-positive-proof-native-ready-not-merge",
              "head": args.head, "base": BASE, "tree": TREE,
              "native_test_count": 320, "candidate_graph_sha256": sha(graph_raw),
              "synthetic_envelope_sha256": sha(synthetic_raw), "synthetic_rejection_controls": 67,
              "baseline_native_publication": publication, "baseline_native": baseline,
              "required_new_faults": sorted(FAULTS),
              "exchange": exchange_receipt(read(args.exchange_log)),
              "exchange_finite_corruptions_rejected": exchange_controls(),
              "full_mutations_required_before_merge": True}
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, sort_keys=True, indent=2)
        file.write("\n")
    print("FOCUSED CANDIDATE PROOF/NATIVE 320 AND FRESH EXCHANGE PASS; NOT MERGE CLEARANCE", flush=True)


if __name__ == "__main__":
    main()
