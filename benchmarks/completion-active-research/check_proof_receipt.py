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


import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import dual_image as dual
import native_mutants as nm
import exchange_proof as ep
PIN=dual.PIN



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


def positive_test_log(raw, testlog):
    # Same exact Bazel 9.3.1 TestLogHelper header boundary as mutant
    # native failures; bind fresh actual local test.log to console body.
    text=raw.decode("utf-8",errors="strict")
    start=list(re.finditer(r"^=+ Test output for //:protocol_test:$",text,re.MULTILINE))
    end=list(re.finditer(r"^=+$",text,re.MULTILINE))
    marker=b"-----------------------------------------------------------------------------\n"
    require(len(start)==len(end)==1 and start[0].end()<end[0].start()
            and testlog.count(marker)==1
            and testlog.split(marker,1)[1]==text[start[0].end()+1:end[0].start()].encode(),
            "actual positive local test.log differs from console native body")
    return {"bytes":len(testlog),"sha256":sha(testlog),"exact_console_body":True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--kind", choices=tuple(dual.PROFILES), required=True)
    parser.add_argument("--image-projection", type=Path, required=True)
    parser.add_argument("--build-log", type=Path, required=True)
    parser.add_argument("--native-log", type=Path, required=True)
    parser.add_argument("--exchange-log", type=Path, required=True)
    parser.add_argument("--exchange-graph", type=Path, required=True)
    parser.add_argument("--graph-receipt", type=Path, required=True)
    parser.add_argument("--synthetic-envelope-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.workspace.resolve(strict=True)

    def git(*words):
        return subprocess.check_output(["git", "-C", str(root), *words], text=True).strip()

    p=dual.profile(args.kind)
    ctx=dual.context()
    options = ["--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
               "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
               "--disk_cache=" + str(Path.home() / ".cache/rattle-proofs"), nm.DOWNLOAD]
    dual.check_checkout(root,args.kind,options)
    require(args.head==p["head"] and os.environ["FANG_PROOF_HEAD"]==p["head"]
            and os.environ["FANG_PROOF_BASE"]==p["base"] and os.environ["RATTLE_COMMIT"]==PIN
            and subprocess.check_output(["bazel","--version"],cwd=root,text=True).strip()=="bazel 9.3.1",
            "wrong exact dual-image focused proof identity")
    image_raw=read(args.image_projection)
    image=dual.decode(image_raw)
    require(image["kind"]==args.kind and image["head"]==p["head"] and image["base"]==p["base"]
            and image["tree"]==p["tree"] and image["canonical"]==dual.P and image["canonical_tree"]==dual.P_TREE
            and image["witness"]==dual.I and image["witness_tree"]==dual.I_TREE
            and image["projection_sha256"]==dual.PROJECTION and image["projection_groups"]==47
            and image["native_count"]==p["count"] and image["native_inventory_sha256"]==p["inventory"]
            and all(image[k]==v for k,v in ctx.items()) and image["five_exact_reversible_source_paths"] is True
            and image["witness_local_only"] is True and image["no_binary_equivalence_claim"] is True,
            "wrong exact isolated materialized image projection receipt")
    checker = runpy.run_path(str(root / "tests/readiness_identity/check_proofs.py"))
    shard = runpy.run_path(str(root / "tests/readiness_identity/shard_gate.py"))
    names=dual.roster(args.kind)
    faults=set(dual.load()["native_rosters"][args.kind+"_new_names"])
    require(tuple(checker["NATIVE_NAMES"])==names and faults<=set(names),
            "wrong exact image static native inventory")
    synthetic_raw = read(args.synthetic_envelope_receipt)
    synthetic = shard["exact_json"](synthetic_raw)
    synthetic_keys = {"schema","status","research_commit","head","base","tree","event","run_id","run_attempt",
                      "kind","native_name_count","native_inventory_sha256","source_manifest_sha256","snapshot_sha256",
                      "synthetic_rejection_controls","actual_mutations_not_run"}
    require(set(synthetic) == synthetic_keys and synthetic["schema"] == 1
            and synthetic["status"] == "synthetic-controls-only-not-actual-proof"
            and synthetic["research_commit"] == os.environ["GITHUB_SHA"]
            and synthetic["head"] == args.head and synthetic["base"] == p["base"] and synthetic["tree"] == p["tree"]
            and synthetic["kind"]==args.kind
            and synthetic["event"] == "push" and synthetic["run_id"] == os.environ["GITHUB_RUN_ID"]
            and synthetic["run_attempt"] == os.environ["GITHUB_RUN_ATTEMPT"] == "1"
            and synthetic["native_name_count"] == p["count"] and synthetic["synthetic_rejection_controls"] == 67
            and synthetic["native_inventory_sha256"] == p["inventory"]
            and synthetic["actual_mutations_not_run"] is True
            and all(shard["hash_value"](synthetic[key]) for key in ("native_inventory_sha256","source_manifest_sha256","snapshot_sha256")),
            "missing exact scoped synthetic envelope receipt")
    graph_raw = read(args.graph_receipt)
    graph = shard["exact_json"](graph_raw)
    publication = shard["verify_graph"](graph, {"head_sha": args.head, "base_sha": p["base"],
                                               "rattle_commit": PIN, "bazel_version": "9.3.1"})
    verdict, = (r for r in graph["checked_actions"] if r["step"] == "verdict")
    ledger = root / (verdict["output"] + ".axioms")
    require(not ledger.is_symlink() and (not ledger.exists() or (ledger.is_file() and ledger.stat().st_size == 0)),
            "nonempty/unexpected actual proof axioms ledger")
    native_raw = read(args.native_log)
    build_raw = read(args.build_log)
    baseline = shard["baseline_log_controls"]("readiness-identity", build_raw, native_raw)
    native_options=[*options[:-1],checker["NATIVE_DOWNLOAD"]]
    baseline["native_roster"] = checker["actual_test_roster"](
        root, native_raw.decode("utf-8", errors="strict"), verdict, native_options)
    shard["verify_baseline"](baseline, "readiness-identity")
    require(baseline["native_test_count"] == p["count"]
            and baseline["native_inventory_sha256"] == synthetic["native_inventory_sha256"],
            "actual native roster differs from exact image inventory")
    out=args.output.parent
    require(checker["require_published_bytes"](root,verdict)==publication,
            "actual native proof publication changed")
    native_list=read(root/baseline["native_roster"]["output"])
    ordered=nm.parse_list(native_list,names)
    reported=re.findall(r"^ok[ \t]+(fang::[A-Za-z0-9_:]+)$",native_raw.decode("utf-8"),re.MULTILINE)
    require(ordered==reported and sha(native_list)==baseline["native_roster"]["list_sha256"],
            "actual configured test list differs from executed native order")
    native_verdict=nm.bounded(root/verdict["output"],32*1024*1024)
    native_published=nm.bounded(root/verdict["exact_native_publication"]["output"],32*1024*1024)
    require(native_verdict==native_published and publication=={"byte_equal":True,"bytes":len(native_verdict),"sha256":sha(native_verdict)},
            "detached exact actual native verdict and publication")
    wrapper=nm.wrapper_receipt(root,verdict,out)
    require(wrapper["runfiles"]["protocol_test_harness"]["sha256"]==sha(native_verdict)
            and wrapper["runfiles"]["fang.tests.test-list"]["sha256"]==sha(native_list),
            "actual positive wrapper uses detached proof or list")
    testlog=read(root/"bazel-testlogs"/"protocol_test"/"test.log")
    materialized=positive_test_log(native_raw,testlog)
    exchange_raw=read(args.exchange_log)
    exchange=exchange_receipt(exchange_raw)
    exec_root=Path(subprocess.check_output(["bazel","info",*options,"execution_root"],cwd=root,text=True,
                                          stderr=subprocess.PIPE,timeout=120).strip())
    exchange_graph=ep.exchange_graph(root,exec_root,args.exchange_graph,out,exchange_raw,ctx,args.kind)
    generated=dual.check_checkout(root,args.kind,options)
    for name,data in (("candidate-test-list.txt",native_list),("candidate-verdict.elf",native_verdict),
                      ("candidate-published.elf",native_published),("candidate-test-log.txt",testlog),
                      ("candidate-build.log",build_raw),("candidate-native.log",native_raw),
                      ("candidate-exchange.log",read(args.exchange_log))):
        with (out/name).open("xb") as file:
            file.write(data)
    result = {"schema": 1, "status": "focused-positive-proof-native-ready-not-merge",
              "head": args.head, "base": p["base"], "tree": p["tree"], "kind":args.kind,
              "native_test_count": p["count"], "candidate_graph_sha256": sha(graph_raw),
              "image_projection_sha256":sha(image_raw),
              "synthetic_envelope_sha256": sha(synthetic_raw), "synthetic_rejection_controls": 67,
              "baseline_native_publication": publication, "baseline_native": baseline,
              "required_new_faults": sorted(faults), "native_wrapper":wrapper,
              "materialized_test_log":materialized,
              "generated":generated, "exchange": exchange, "exchange_graph":exchange_graph,
              "exchange_finite_corruptions_rejected": exchange_controls(),
              "full_mutations_required_before_merge": True}
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, sort_keys=True, indent=2)
        file.write("\n")
    require(dual.check_checkout(root,args.kind,options)==generated,"generated output identity changed after receipt")
    print("FOCUSED "+args.kind+" PROOF/NATIVE "+str(p["count"])+" AND FRESH EXCHANGE PASS; NOT MERGE CLEARANCE",flush=True)


if __name__ == "__main__":
    main()
