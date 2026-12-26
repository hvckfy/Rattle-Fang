#!/usr/bin/env python3
"""Verify owner event/candidate ancestry and entire private research source roster."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[2]
BASE="a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE_TREE="f816f5654525a1aa260813c51e697e481501ec19"
CANDIDATE="e35a74b0440085a6a91240d91de2cca16e7fef2e"
CANDIDATE_TREE="c619c000deb131456a6e876e5e34b7937667107e"
REF="refs/heads/bench/553-exclusive-last-owner-drop-v1.2"
PATH="src/pool/completion.rt"
FIXED={
    ".bazelversion": "3b74042132a683b3543766b643b14c4e8ad6d698",
    "BUILD.bazel": "633c7ef3ad9679cbe6581a6ec5f1860be7526ff6",
    "MODULE.bazel": "d0bf398fec93f8ad27c0f5162b434bf5d50a9843",
    "benchmarks/.bazelversion": "3b74042132a683b3543766b643b14c4e8ad6d698",
    "benchmarks/BUILD.bazel": "f9ae65e6bcf0353ff5c42d2381e49fd4dea24fd2",
    "benchmarks/MODULE.bazel": "1d0484c8ee2a3009ac2f9aba223a2d8abb50079d",
    "benchmarks/fang_server.rt": "800f17476cc7b5805b95e18b5aad61d8d134328a",
    "tests/BUILD.bazel": "abebcc54a3b4b2a11025b477ced36ed4dd6a9e8b",
    "tests/exchange.rt": "3884daf1273ca4f2a64a7fbe8d511afbf679d19a",
    "src/pool/completion.rt": "b76ea80793d9cb3476fb928c00d3bd7a56e6535e",
    "src/pool.rt": "09db13f9ea94d34de406fe3e50d90a0cb323a808",
    "src/readiness.rt": "300d0f5d1e1da79fd14e5042ecabbee117d98ffc",
    "tests/readiness_identity/check_proofs.py": "e8449b4d80aa91946c86a4cc725cdf633ddb193d",
    "tests/readiness_identity/shard_gate.py": "9f56a6e63d6053e96c735c8314d3e87f19981aa4"
}
RESEARCH={
    "benchmarks/completion-active-research/README.md": "b1174262c9d11d55d2f7ecd773db0a9f20411b101b5640dab58fddac26f137a6",
    "benchmarks/completion-active-research/build-owned.sh": "36be0c1536b4c7459453f33dc87a9751f6f6f20b3b4a566cea63068a302703e6",
    "benchmarks/completion-active-research/check_native.py": "7f5dde1fa31bfa3701b1e39a651cf1d310ce5096be374ca614ee8d98b2d2cdd0",
    "benchmarks/completion-active-research/check_research_envelope.py": "015cf24e97317397dea015b4d6068afde02c4f8ab43267c1002881561c87cff9",
    "benchmarks/completion-active-research/drop-controls.json": "61b1f86556aa1091d2a08674081a3e6673c4d4a2b99adb326e87cd417d207f52",
    "benchmarks/completion-active-research/dual_image.py": "e802dfea45f1baec844ffbe0550aef567b7ed4fb3caca4fc6c27d93b606e2d45",
    "benchmarks/completion-active-research/exchange_proof.py": "17196db4aa3b2e11485be71dd66d1dfadbc6dd94b49f48f644ab77c06ef2bfe2",
    "benchmarks/completion-active-research/gate.py": "3e995f43dd33cca41ab55f462c05bdecf9d1be2beb995f43b6dd4f5b8f0fd653",
    "benchmarks/completion-active-research/layout.py": "122444496b2ebca1162679123cc896ba3fbc9d8ba9bf1bdaa0cff7e757050a5e",
    "benchmarks/completion-active-research/native_mutants.py": "f29e08eaf6b1ccf060d97f0b33c81a11bf8e141a16b3cbc46969786c28b6ec80",
    "benchmarks/completion-active-research/owned_server.rt": "330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568",
    "benchmarks/completion-active-research/strict_build_inputs.py": "e5166587d5ddb2c6314b713703b8802d13596d5a109a7f5f3362f681a61fb312",
    "benchmarks/completion-active-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/completion-active-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/completion-active-research/test_gate.py": "19f8ce5c6ee746cea38ecf88a2fbd9e02bbecf3e75ae253d01a5348a4cab250f",
    "benchmarks/completion-active-research/test_native.py": "b2ed33ccf571a27da43b5f4d077ca4056aad71c98f4eb060b223ffea697c2446",
    "benchmarks/completion-active-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167"
}
WORKFLOW=".github/workflows/controlled-benchmark.yml"
SELF="benchmarks/completion-active-research/verify_owner.py"


def need(ok):
    if not ok:
        raise ValueError("exact owner/research source provenance refused")


def unique(items):
    result={}
    for key,value in items:
        need(key not in result)
        result[key]=value
    return result


def git(*words):
    return subprocess.check_output(["git","-C",str(ROOT),"--no-replace-objects",*words],timeout=120)


def one(*words):
    return git(*words).decode("utf-8").strip()


def leaves(revision):
    found={}
    for row in git("ls-tree","-r","-z",revision).split(b"\0")[:-1]:
        left,path=row.split(b"\t"); mode,kind,blob=left.decode().split(" "); name=path.decode("utf-8")
        need(name not in found and mode in ("100644","100755","120000") and kind=="blob")
        found[name]=(mode,blob)
    need(found and all(re.fullmatch(r"[a-f0-9]{40}",v[1]) for v in found.values()))
    return found


def main():
    need(sys.flags.isolated and sys.dont_write_bytecode)
    head=os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None and head not in (BASE,CANDIDATE)
         and os.environ["GITHUB_ACTIONS"]=="true" and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["GITHUB_ACTOR"]==os.environ["GITHUB_TRIGGERING_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_EVENT_NAME"]=="push"
         and re.fullmatch(r"[1-9][0-9]*",os.environ["GITHUB_RUN_ID"])
         and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["BASE"]==BASE and os.environ["BASE_TREE"]==BASE_TREE
         and os.environ["CANDIDATE"]==CANDIDATE and os.environ["CANDIDATE_TREE"]==CANDIDATE_TREE)
    event=json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes(),object_pairs_hook=unique)
    repo=event["repository"]
    need(type(repo["id"]) is int and repo["id"]==1503609059 and repo["full_name"]=="hvckfy/Rattle-Fang"
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"]==174900658 and repo["private"] is False
         and type(event["sender"]["id"]) is int and event["sender"]["id"]==174900658
         and event["sender"]["login"]=="hvckfy" and event["ref"]==REF
         and event["before"]==CANDIDATE and event["after"]==head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(one("rev-parse","HEAD")==head
         and one("rev-list","--parents","-n1",head).split()==[head,CANDIDATE]
         and one("rev-list","--parents","-n1",CANDIDATE).split()==[CANDIDATE,BASE]
         and one("rev-parse",BASE+"^{tree}")==BASE_TREE
         and one("rev-parse",CANDIDATE+"^{tree}")==CANDIDATE_TREE)
    before,candidate,research=map(leaves,(BASE,CANDIDATE,head))
    need(len(before)==len(candidate)==967 and set(before)==set(candidate)
         and {name for name in before if before[name]!=candidate[name]}=={PATH}
         and before[PATH]==("100644","6528c0025a10d8d45613b8eacdc7f54fb01d35e6")
         and candidate[PATH]==("100644","b76ea80793d9cb3476fb928c00d3bd7a56e6535e"))
    changed=set(RESEARCH)|{SELF,WORKFLOW}
    need({name for name in set(candidate)|set(research) if candidate.get(name)!=research.get(name)}==changed
         and all(research[name][0]=="100644" for name in changed))
    for path,blob in FIXED.items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and candidate[path][1]==blob
             and one("hash-object","--no-filters",path)==blob)
    for path,digest in RESEARCH.items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and hashlib.sha256(file.read_bytes()).hexdigest()==digest)
    need(not git("status","--porcelain=v1","-z","--untracked-files=all","--ignored=matching"))
    print("Exact owner event, sole production factor and complete research source pins verified",flush=True)


if __name__=="__main__":
    main()
