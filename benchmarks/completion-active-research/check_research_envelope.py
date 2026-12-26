#!/usr/bin/env python3
"""Exercise the pinned PR shard's synthetic envelope on the exact research push.

The committed shard CLI still deliberately admits PR/dispatch only. The
canonical and witness exact rosters are 317 and 320 rather than the old 308. Do not spoof
its event or alter that gate on the research branch. Derive a separate
exact push/profile expectation and invoke the pinned synthetic fixture function;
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

sys.path.insert(0,str(Path(__file__).resolve().parent))
import dual_image as dual
BASE = dual.BASE
PIN = dual.PIN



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


def check_provenance(root, research, kind):
    p=dual.profile(kind)
    ctx=dual.context()
    require(research==dual.ROOT and os.environ["FANG_PROOF_HEAD"]==p["head"]
            and os.environ["FANG_PROOF_BASE"]==p["base"] and os.environ["RATTLE_COMMIT"]==PIN,
            "wrong exact dual-image research proof environment")
    dual.check_checkout(root,kind)
    return ctx["research_commit"]


def derive_expected(root, shard, kind):
    p=dual.profile(kind)
    expected_new=set(dual.load()["native_rosters"][kind+"_new_names"])
    # Same exact source-manifest, mutation-anchor and envelope derivation
    # as the pinned shard expected_source(), with explicit research push
    # provenance and the independently sealed exact dual-image inventory.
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
            and len(native) == len(set(native)) == p["count"]
            and len(old_native) == len(set(old_native)) == 308
            and native == tuple(sorted(native)) and old_native == tuple(sorted(old_native))
            and set(native) == set(old_native) | expected_new
            and not set(old_native).intersection(expected_new)
            and all(isinstance(name,str) and re.fullmatch(r"fang::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*",name)
                    for name in native), "wrong exact active-notified native inventory")
    inventory = digest(encode(list(native)))
    require(inventory == p["inventory"], "wrong independently pinned image inventory digest")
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
    return {"schema":1,"head_sha":p["head"],"base_sha":p["base"],"tree":p["tree"],
            "run_id":os.environ["GITHUB_RUN_ID"],"run_attempt":os.environ["GITHUB_RUN_ATTEMPT"],
            "event":"push","rattle_commit":PIN,"bazel_version":"9.3.1",
            "source_manifest_sha256":digest(encode(source_files)),"snapshot_sha256":snapshot,"roles":expected}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace",type=Path,required=True)
    parser.add_argument("--kind",choices=tuple(dual.PROFILES),required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    phase="provenance"
    try:
        root=args.workspace.resolve(strict=True)
        research=Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
        p=dual.profile(args.kind)
        research_head=check_provenance(root,research,args.kind)
        phase="pinned-shard-source"
        shard=runpy.run_path(str(root/"tests/readiness_identity/shard_gate.py"))
        phase="exact-image-source-roster-and-mutation-anchors"
        expected=derive_expected(root,shard,args.kind)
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
                "research_commit":research_head,"head":p["head"],"base":p["base"],"tree":p["tree"],"kind":args.kind,
                "event":"push","run_id":expected["run_id"],"run_attempt":expected["run_attempt"],
                "native_name_count":p["count"],"native_inventory_sha256":roles["readiness-identity"]["native_inventory_sha256"],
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
