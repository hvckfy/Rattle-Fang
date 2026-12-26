#!/usr/bin/env python3
"""Exercise the pinned PR shard's synthetic envelope on the exact research push.

The committed shard CLI still deliberately admits PR/dispatch only. The
new candidate's exact roster is 320 rather than the old 308. Do not spoof
its event or alter that gate on the research branch. Derive a separate
exact push/320 expectation and invoke the pinned synthetic fixture function;
actual proof/native gates remain mandatory.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys

BASE = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
CANDIDATE = "d5c1ddb13abfe82544e6cc8a8f81ae0ee14e57c3"
V1 = "c51722d36006c93bfb21f270c22fe8612fdcbdb8"
V1_TREE = "a491f0ec87729f261146cc47556de03267171556"
V2 = "d2dd4c8443c7eadf559f0ba333c0347fb4b35db6"
V2_TREE = "3a6107035049034068b38307a2596a26b7ce15a0"
TREE = "beb8e6c689dc6b6952364c984cabf88bfd717794"
BASE_TREE = "f816f5654525a1aa260813c51e697e481501ec19"
REF = "refs/heads/bench/553-active-notified-completion-research-v4"
NATIVE_INVENTORY = "b4368ea8d91a1e7372d1e4f3eaf97808ac9f1b02e1548814e3090031c4d202ec"
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
NEW_NATIVE = {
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


def git(work, *words):
    return subprocess.check_output(["git", "-C", str(work), *words],
                                   stderr=subprocess.PIPE, timeout=90)


def unique_object(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate owner event key")
        result[key] = value
    return result


def check_provenance(root, research):
    head = os.environ["GITHUB_SHA"]
    require(re.fullmatch(r"[0-9a-f]{40}", head) and head not in (BASE,V1,V2,CANDIDATE)
            and os.environ["GITHUB_REPOSITORY"] == "hvckfy/Rattle-Fang"
            and os.environ["GITHUB_REPOSITORY_ID"] == "1503609059"
            and os.environ["GITHUB_ACTOR"] == os.environ["GITHUB_TRIGGERING_ACTOR"] == "hvckfy"
            and os.environ["GITHUB_ACTOR_ID"] == "174900658"
            and os.environ["GITHUB_REF"] == REF and os.environ["GITHUB_EVENT_NAME"] == "push"
            and os.environ["GITHUB_ACTIONS"] == "true" and os.environ["GITHUB_RUN_ATTEMPT"] == "1"
            and re.fullmatch(r"[1-9][0-9]*", os.environ["GITHUB_RUN_ID"])
            and os.environ["FANG_PROOF_HEAD"] == CANDIDATE and os.environ["FANG_PROOF_BASE"] == BASE
            and os.environ["RATTLE_COMMIT"] == PIN, "wrong exact research owner environment")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes(), object_pairs_hook=unique_object)
    repo = event["repository"]
    require(type(repo["id"]) is int and repo["id"] == 1503609059
            and repo["full_name"] == "hvckfy/Rattle-Fang"
            and type(repo["owner"]["id"]) is int and repo["owner"]["id"] == 174900658
            and repo["private"] is False
            and type(event["sender"]["id"]) is int and event["sender"]["id"] == 174900658
            and event["sender"]["login"] == "hvckfy" and event["ref"] == REF
            and event["before"] == CANDIDATE and event["after"] == head
            and event["created"] is False and event["deleted"] is False and event["forced"] is False,
            "wrong exact research owner event")
    def rev(work, word):
        return git(work,"rev-parse",word).decode("ascii").strip()
    require(rev(research,"HEAD") == head and rev(research,"HEAD^") == CANDIDATE
            and rev(research,"HEAD^^") == V2 and rev(research,"HEAD^^^") == V1 and rev(research,"HEAD^^^^") == BASE
            and rev(research,V1+"^{tree}") == V1_TREE and rev(research,BASE+"^{tree}") == BASE_TREE
            and rev(research,V2+"^{tree}") == V2_TREE and rev(research,CANDIDATE+"^{tree}") == TREE
            and all(len(git(research,"rev-list","--parents","-n1",revname).split())==2
                    for revname in ("HEAD","HEAD^","HEAD^^","HEAD^^^"))
            and rev(root,"HEAD") == CANDIDATE and rev(root,"HEAD^") == V2
            and rev(root,"HEAD^^") == V1 and rev(root,"HEAD^^^") == BASE
            and rev(root,"HEAD^{tree}") == TREE
            and not git(root,"diff","--name-only","HEAD","--"),
            "wrong exact active-notified candidate ancestry")
    return head


def derive_expected(root, shard):
    # Same exact source-manifest, mutation-anchor and envelope derivation
    # as the pinned shard expected_source(), with explicit research push
    # provenance and the independently sealed 320-name active-notified inventory.
    # This never calls or patches the production PR-only expected_source().
    require(shard["ROOT"] == root and shard["PIN"] == PIN
            and shard["pinned_regular"](".bazelversion") == b"9.3.1\n",
            "wrong pinned shard source and toolchain")
    pinned = shard["pinned_regular"]
    digest, encode = shard["sha"], shard["encoded"]
    constants, variant = shard["exact_constants"], shard["variant"]
    roles = shard["ROLES"]
    source_paths = {shard["WORKFLOW"],shard["SELF"],".bazelversion"}
    for script, policy, _ in roles.values():
        source_paths.update((script,policy))
    source_files = {path:digest(pinned(path)) for path in sorted(source_paths)}
    snapshot = digest(shard["git"]("archive","HEAD","--",*shard["INPUTS"]))
    native_script = roles["readiness-identity"][0]
    native = constants(pinned(native_script),"readiness-identity")["NATIVE_NAMES"]
    old_native = constants(git(root,"show",BASE+":"+native_script),"readiness-identity")["NATIVE_NAMES"]
    require(type(native) is type(old_native) is tuple
            and len(native) == len(set(native)) == 320
            and len(old_native) == len(set(old_native)) == 308
            and native == tuple(sorted(native)) and old_native == tuple(sorted(old_native))
            and set(native) == set(old_native) | NEW_NATIVE
            and not set(old_native).intersection(NEW_NATIVE)
            and all(isinstance(name,str) and re.fullmatch(r"fang::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*",name)
                    for name in native), "wrong exact active-notified native inventory")
    inventory = digest(encode(list(native)))
    require(inventory == NATIVE_INVENTORY, "wrong independently pinned native inventory digest")
    expected = {}
    for role, (script,policy,names) in roles.items():
        spec = constants(pinned(script),role)
        cases = spec["CASES"]
        require(type(cases) is tuple and tuple(row[0] for row in cases)==names
                and all(type(row) is tuple and len(row)==3 for row in cases)
                and len(set(cases))==len(cases), "wrong exact synthetic mutation roster")
        original = pinned(policy).decode("utf-8",errors="strict")
        original_sha = digest(original.encode())
        equivalent = spec["EQUIVALENT"]
        require(type(equivalent) is tuple and len(equivalent)==2,
                "wrong exact equivalence anchor")
        positives = {"equivalent_policy_sha256":variant(original,*equivalent)}
        if role=="extra-budget":
            completion=spec["COMPLETION_EQUIVALENT"]
            require(type(completion) is tuple and len(completion)==2,
                    "wrong exact completion equivalence anchor")
            positives["completion_equivalent_policy_sha256"]=variant(original,*completion)
        mutations=[{"index":index,"name":name,"policy_sha256":variant(original,old,new)}
                   for index,(name,old,new) in enumerate(cases)]
        all_policies=[original_sha,*positives.values(),*(case["policy_sha256"] for case in mutations)]
        require(len(set(all_policies))==len(all_policies), "non-distinct exact synthetic mutation source")
        expected[role]={"policy":policy,"original_policy_sha256":original_sha,**positives,
                        "mutations":mutations,"native_test_count":len(native),
                        "native_inventory_sha256":inventory}
    return {"schema":1,"head_sha":CANDIDATE,"base_sha":BASE,"tree":TREE,
            "run_id":os.environ["GITHUB_RUN_ID"],"run_attempt":os.environ["GITHUB_RUN_ATTEMPT"],
            "event":"push","rattle_commit":PIN,"bazel_version":"9.3.1",
            "source_manifest_sha256":digest(encode(source_files)),"snapshot_sha256":snapshot,"roles":expected}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    phase="provenance"
    try:
        root=args.workspace.resolve(strict=True)
        research=Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
        research_head=check_provenance(root,research)
        phase="pinned-shard-source"
        shard=runpy.run_path(str(root/"tests/readiness_identity/shard_gate.py"))
        phase="exact-320-source-roster-and-mutation-anchors"
        expected=derive_expected(root,shard)
        phase="synthetic-envelope-controls"
        message=io.StringIO()
        with contextlib.redirect_stdout(message):
            shard["fixture_signal"](expected)
        exact=("Finite synthetic shard-envelope controls accepted exact counted positives and rejected "
               "67 corruptions; no actual proof run\n")
        require(message.getvalue()==exact,"wrong exact synthetic envelope controls")
        print(exact,end="",flush=True)
        phase="bounded-synthetic-receipt"
        roles=expected["roles"]
        require(len(roles["readiness-identity"]["mutations"])==8
                and len(roles["extra-budget"]["mutations"])==22
                and roles["readiness-identity"]["native_inventory_sha256"]==roles["extra-budget"]["native_inventory_sha256"],
                "wrong exact research synthetic scope")
        result={"schema":1,"status":"synthetic-controls-only-not-actual-proof",
                "research_commit":research_head,"head":CANDIDATE,"base":BASE,"tree":TREE,
                "event":"push","run_id":expected["run_id"],"run_attempt":expected["run_attempt"],
                "native_name_count":320,"native_inventory_sha256":roles["readiness-identity"]["native_inventory_sha256"],
                "source_manifest_sha256":expected["source_manifest_sha256"],"snapshot_sha256":expected["snapshot_sha256"],
                "synthetic_rejection_controls":67,"actual_mutations_not_run":True}
        with args.output.open("xb") as file:
            file.write(shard["encoded"](result))
    except (AssertionError,ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as error:
        # Fixed stage and exception class only; never raw path/argv/env.
        print("RESEARCH_SYNTHETIC_ENVELOPE_REFUSED phase="+phase+" kind="+type(error).__name__,file=sys.stderr)
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
