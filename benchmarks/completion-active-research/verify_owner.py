#!/usr/bin/env python3
"""Verify the exact owner event, immutable ancestry and research source roster."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
BASE="a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE_TREE="f816f5654525a1aa260813c51e697e481501ec19"
V1="c51722d36006c93bfb21f270c22fe8612fdcbdb8"
V1_TREE="a491f0ec87729f261146cc47556de03267171556"
V2="d2dd4c8443c7eadf559f0ba333c0347fb4b35db6"
V2_TREE="3a6107035049034068b38307a2596a26b7ce15a0"
CANDIDATE="d5c1ddb13abfe82544e6cc8a8f81ae0ee14e57c3"
CANDIDATE_TREE="beb8e6c689dc6b6952364c984cabf88bfd717794"
REF="refs/heads/bench/553-active-notified-completion-research-v4"
FIXED={
    "benchmarks/run.py": "01360b0a617f1973120c33d911427befd9914cf6cc0d596ff846dc29a9d62f70",
    "benchmarks/client/main.go": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "benchmarks/client/main_test.go": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
    "benchmarks/gin/go.mod": "3e873982d4e351bf164cd2fd8ddab4753b85dc47c0724921356e2a1fd3350c69",
    "benchmarks/test_run.py": "eec0d658b1e858347e6843d96989dd5d6206f617a04cc767840fbb38065f4701",
    "benchmarks/MODULE.bazel": "f6b2f2d50f3923a95adde32ac73b51c59d40c6bfaeedd44d07a5a3f5eef13f75",
    "benchmarks/fang_server.rt": "b3a96773dd0af065751a2273eab461f79e4142a00e54fef1b13c2da11fc12d57",
    "tests/BUILD.bazel": "0eaf624f1c938bf39fa77820c570a7d813234f7df83e1177c90bb75dfafd17a4",
    ".bazelversion": "ea5c03ac72d50565d704d4bb619237f8cdbd0f1f72f91c49762e66521e9a6126",
    "BUILD.bazel": "816c10431e184f826e9df4d922aa4a100eabf24a6228e6bb177869799989bdc3",
    "src/readiness.rt": "88311b91704f31aa1096aced8ae88a3985e5ba3928f54b931eb326cf8d60eedf",
    "src/pool/completion.rt": "b19666a722c455c3680d1430fd87687c1a45757d7579d79ad9f3799807a3fe75",
    "src/pool.rt": "ab2d5f4a09dd228aeff73cc0f78e5edf8e30eabbb6e60e1a2dba1c6f30ec9ab7",
    "tests/readiness_identity/check_proofs.py": "de877896a28b449118f5f522d41a15f6937d535ce1c5e360dca96080c77c7a68",
    "tests/readiness_identity/shard_gate.py": "471ae4da8e90e9c362b4f56c8983b60fe936de3632e9763cf146d535bf1b60bf"
}
RESEARCH={
    "benchmarks/completion-active-research/build-owned.sh": "23a003b75362f87375d101bb9012a891adae608b7035804a0f04a8102516006d",
    "benchmarks/completion-active-research/check_native.py": "6f78913ca550f28961ca54e47a970a9b1a55ca8c92be61ded7fee621566e2df7",
    "benchmarks/completion-active-research/check_proof_receipt.py": "d304fbdedf89ef4c2f3c52524dee2a5843541c7d2f751de0ae24e98080411ed9",
    "benchmarks/completion-active-research/check_research_envelope.py": "410bbcb2491540fb94f2cea39ec9bf57740061093ad6fb451298a2dd4302b575",
    "benchmarks/completion-active-research/focused-positive.sh": "c5f6a9678a0ed423ad203b2519ebe84776a7e443229039c67b9da22abee42ede",
    "benchmarks/completion-active-research/measure.py": "7117b8adac63ea4bbc61c5d85e00494596c742af1e00b451a61064f560571084",
    "benchmarks/completion-active-research/native_mutants.py": "b18cd73d302eadbc055e60fa58424df2f41b4159f75a87e00f93cdeeb1f2ce68",
    "benchmarks/completion-active-research/native-mutants.json": "117ebb750c00b992ffdc18256babbf44a7c296a9bd0795ad4b0dab0755054638",
    "benchmarks/completion-active-research/owned_server.rt": "330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568",
    "benchmarks/completion-active-research/precision_client.py": "fb95ca05b956903a0bbffaae5fbabce7511f07b1f80ea1e5474881d0ba958867",
    "benchmarks/completion-active-research/README.md": "189f383141a35c3ae5ee38b04d834787c60e391303411ce0d7818424c7d60e35",
    "benchmarks/completion-active-research/strict_build_inputs.py": "e5166587d5ddb2c6314b713703b8802d13596d5a109a7f5f3362f681a61fb312",
    "benchmarks/completion-active-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/completion-active-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/completion-active-research/test_measure.py": "809a36ed96d736df383b8de8c23b20e82e874a983701210ebc6e6a7c74700c42",
    "benchmarks/completion-active-research/test_native_mutants.py": "7eecb2ebc8184dad22f7198451c9e80f57f13531855e9f6c53b422f84ae6a35f",
    "benchmarks/completion-active-research/test_native.py": "b2ed33ccf571a27da43b5f4d077ca4056aad71c98f4eb060b223ffea697c2446",
    "benchmarks/completion-active-research/test_precision_client.py": "2db7485c522d3c4175f7facc3018758a2f33acd2d985303d77e7797186256e54",
    "benchmarks/completion-active-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167"
}
V1_CHANGED={"src/pool.rt","src/pool/completion.rt","src/readiness.rt",
            "tests/readiness_identity/check_proofs.py","tests/readiness_identity/shard_gate.py"}
V2_CHANGED=V1_CHANGED-{"src/readiness.rt"}
V3_CHANGED={"src/pool.rt","src/pool/completion.rt","src/readiness.rt"}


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
    return subprocess.check_output(["git","-C",str(ROOT),*words],text=True).strip()

def main():
    head=os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None
         and head not in (BASE,V1,V2,CANDIDATE)
         and os.environ["GITHUB_ACTIONS"]=="true"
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
         and event["sender"]["login"]=="hvckfy"
         and event["ref"]==REF and event["before"]==CANDIDATE and event["after"]==head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(git("rev-parse","HEAD")==head and git("rev-parse","HEAD^")==CANDIDATE
         and git("rev-parse","HEAD^^")==V2 and git("rev-parse","HEAD^^^")==V1
         and git("rev-parse","HEAD^^^^")==BASE
         and git("rev-parse",BASE+"^{tree}")==BASE_TREE and git("rev-parse",V1+"^{tree}")==V1_TREE
         and git("rev-parse",V2+"^{tree}")==V2_TREE and git("rev-parse",CANDIDATE+"^{tree}")==CANDIDATE_TREE
         and all(len(git("rev-list","--parents","-n1",r).split())==2
                 for r in ("HEAD","HEAD^","HEAD^^","HEAD^^^")))
    need(set(git("diff","--name-only",BASE,V1).splitlines())==V1_CHANGED
         and set(git("diff","--name-only",V1,V2).splitlines())==V2_CHANGED
         and set(git("diff","--name-only",V2,CANDIDATE).splitlines())==V3_CHANGED
         and set(git("diff","--name-only",BASE,CANDIDATE).splitlines())==V1_CHANGED
         and set(git("diff","--name-only",CANDIDATE,head).splitlines())==
         set(RESEARCH)|{"benchmarks/completion-active-research/verify_owner.py",".github/workflows/controlled-benchmark.yml"})
    for path,sha in (FIXED|RESEARCH).items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and hashlib.sha256(file.read_bytes()).hexdigest()==sha)
    need(not git("status","--porcelain","--untracked-files=all"))
    print("Exact owner event, immutable four-edge ancestry and complete source seals verified",flush=True)


if __name__=="__main__":
    main()
