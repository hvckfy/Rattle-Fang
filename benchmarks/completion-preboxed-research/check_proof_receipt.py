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
CANDIDATE = "fb1c2747c55758ffe22da078b0c3b664ea9723cd"
TREE = "9f1359606db1e8da7b7b15eea301cd4ad3452d42"
NATIVE_INVENTORY = "eb5bdbe435cbbbf950210286432c93e52d2672144b08d2b9c4363884cf1d5055"
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
FAULTS = {
    "fang::pool::completion::tests::actual_preboxed_completion_dropped_before_registration_keeps_charge",
    "fang::pool::completion::tests::actual_preboxed_completion_preserves_suffix_on_busy_and_stop",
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
            and git("rev-parse", "HEAD^") == BASE and git("rev-parse", "HEAD^{tree}") == TREE
            and git("diff", "--name-only", "HEAD", "--") == "",
            "wrong exact preboxed source")
    require(os.environ["FANG_PROOF_HEAD"] == args.head and os.environ["FANG_PROOF_BASE"] == BASE
            and os.environ["RATTLE_COMMIT"] == PIN
            and subprocess.check_output(["bazel", "--version"], cwd=root, text=True).strip() == "bazel 9.3.1",
            "wrong focused proof identity")
    checker = runpy.run_path(str(root / "tests/readiness_identity/check_proofs.py"))
    shard = runpy.run_path(str(root / "tests/readiness_identity/shard_gate.py"))
    require(len(checker["NATIVE_NAMES"]) == 310 and FAULTS <= set(checker["NATIVE_NAMES"]),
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
            and synthetic["native_name_count"] == 310 and synthetic["synthetic_rejection_controls"] == 67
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
    require(baseline["native_test_count"] == 310
            and baseline["native_inventory_sha256"] == synthetic["native_inventory_sha256"],
            "actual native roster differs from exact preboxed inventory")
    result = {"schema": 1, "status": "focused-positive-proof-native-ready-not-merge",
              "head": args.head, "base": BASE, "tree": TREE,
              "native_test_count": 310, "candidate_graph_sha256": sha(graph_raw),
              "synthetic_envelope_sha256": sha(synthetic_raw), "synthetic_rejection_controls": 67,
              "baseline_native_publication": publication, "baseline_native": baseline,
              "required_new_faults": sorted(FAULTS),
              "exchange": exchange_receipt(read(args.exchange_log)),
              "exchange_finite_corruptions_rejected": exchange_controls(),
              "full_mutations_required_before_merge": True}
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, sort_keys=True, indent=2)
        file.write("\n")
    print("FOCUSED CANDIDATE PROOF/NATIVE 310 AND FRESH EXCHANGE PASS; NOT MERGE CLEARANCE", flush=True)


if __name__ == "__main__":
    main()
