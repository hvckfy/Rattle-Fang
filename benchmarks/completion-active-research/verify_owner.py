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
V3="d5c1ddb13abfe82544e6cc8a8f81ae0ee14e57c3"
V3_TREE="beb8e6c689dc6b6952364c984cabf88bfd717794"
CANDIDATE="472d2bb4530aa234f3e7b4ebf29c7fdeee27f9a6"
CANDIDATE_TREE="090dd70fea3a3f2be55a3eb7b294ab48029421f0"
REF="refs/heads/bench/553-active-notified-dual-image-v5"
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
    "src/readiness.rt": "4d78363e527eb635e50e49fd10800f3ba55503e796dfee1a744ec8237c9adac0",
    "src/pool/completion.rt": "477c6bfcc9fde317c95dad0b4cedcb323271b8076c562bedc7f9d2f85390c631",
    "src/pool.rt": "a73ab7a47cf0a3781717605c3bc5a21b9ab79ad6fa143b55209bf4a811948296",
    "tests/readiness_identity/check_proofs.py": "a50b1b336e0a2eec264cb6aea5be01d42d92845f996c06562096c4d2380cf842",
    "tests/readiness_identity/shard_gate.py": "63d2fc35cae777beaf55a1e0c633591df87093563720e8a3edfc46a347afdac5"
}
RESEARCH={
    "benchmarks/completion-active-research/README.md": "856e1a339ad268a5bbf4c0aa97dcb16aeea7f84b4b1a877f3f54879a0aa03745",
    "benchmarks/completion-active-research/build-owned.sh": "386c72bef04cf41be67c85c1ca4cdf98f659ee6c65b430ac1c8e3a91b737b1d9",
    "benchmarks/completion-active-research/check_native.py": "e757dd3aee99332ebcf871558a2b242ee761fac94a748136a61e13b502ad4116",
    "benchmarks/completion-active-research/check_proof_receipt.py": "6c2bf04718a3a4d9729e59e691501d14fbc1a29684caf8cc5db4dc2a3327ab0c",
    "benchmarks/completion-active-research/check_research_envelope.py": "d10448fb0559f2d171f8df9be2dd3c5075c68a0f6ddca62f64902a4315ba0f3c",
    "benchmarks/completion-active-research/dual-image.json": "071e6b50753148f256c6ca3b2089424bb89158ec34b13c1c6261029acb27cea0",
    "benchmarks/completion-active-research/dual_image.py": "99da49c291b3441be3513868200ece153dd9d826689625ad21f6c5df70dcdb17",
    "benchmarks/completion-active-research/exchange_proof.py": "17196db4aa3b2e11485be71dd66d1dfadbc6dd94b49f48f644ab77c06ef2bfe2",
    "benchmarks/completion-active-research/focused-positive.sh": "653d65a056fea7d526e5fd1da0af51f6b8e11c5d6a74598b96c3e1342ceb5343",
    "benchmarks/completion-active-research/measure.py": "6fbe127a0dcac689b01384fd47d59b15bf663e21df265336be0ff1d942df33d0",
    "benchmarks/completion-active-research/native-mutants.json": "3440a7d985c402ee8e6e6a899d0528dcb70df91cb4bbc7e4db9bf98bbd1a5b22",
    "benchmarks/completion-active-research/native_mutants.py": "d8c3b7a2b0a57333bc8f542a478e88d4b079a0917e5e45de7378aea7dd9d1a8e",
    "benchmarks/completion-active-research/owned_server.rt": "330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568",
    "benchmarks/completion-active-research/precision_client.py": "fb95ca05b956903a0bbffaae5fbabce7511f07b1f80ea1e5474881d0ba958867",
    "benchmarks/completion-active-research/strict_build_inputs.py": "e5166587d5ddb2c6314b713703b8802d13596d5a109a7f5f3362f681a61fb312",
    "benchmarks/completion-active-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/completion-active-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/completion-active-research/test_dual_image.py": "44edc4a098909d89b774bd2321e59b2df52b19212bfb7df6fab646c715a4b6ac",
    "benchmarks/completion-active-research/test_measure.py": "809a36ed96d736df383b8de8c23b20e82e874a983701210ebc6e6a7c74700c42",
    "benchmarks/completion-active-research/test_native.py": "b2ed33ccf571a27da43b5f4d077ca4056aad71c98f4eb060b223ffea697c2446",
    "benchmarks/completion-active-research/test_native_mutants.py": "7eecb2ebc8184dad22f7198451c9e80f57f13531855e9f6c53b422f84ae6a35f",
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
         and head not in (BASE,V1,V2,V3,CANDIDATE)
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
         and event["sender"]["login"]=="hvckfy"
         and event["ref"]==REF and event["before"]==CANDIDATE and event["after"]==head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(git("rev-parse","HEAD")==head and git("rev-parse","HEAD^")==CANDIDATE
         and git("rev-parse","HEAD^^")==V3 and git("rev-parse","HEAD^^^")==V2
         and git("rev-parse","HEAD^^^^")==V1 and git("rev-parse","HEAD^^^^^")==BASE
         and git("rev-parse",BASE+"^{tree}")==BASE_TREE and git("rev-parse",V1+"^{tree}")==V1_TREE
         and git("rev-parse",V2+"^{tree}")==V2_TREE and git("rev-parse",V3+"^{tree}")==V3_TREE
         and git("rev-parse",CANDIDATE+"^{tree}")==CANDIDATE_TREE
         and all(len(git("rev-list","--parents","-n1",r).split())==2
                 for r in ("HEAD","HEAD^","HEAD^^","HEAD^^^","HEAD^^^^")))
    need(set(git("diff","--name-only",BASE,V1).splitlines())==V1_CHANGED
         and set(git("diff","--name-only",V1,V2).splitlines())==V2_CHANGED
         and set(git("diff","--name-only",V2,V3).splitlines())==V3_CHANGED
         and set(git("diff","--name-only",V3,CANDIDATE).splitlines())==V1_CHANGED
         and set(git("diff","--name-only",BASE,CANDIDATE).splitlines())==V1_CHANGED
         and set(git("diff","--name-only",CANDIDATE,head).splitlines())==
         set(RESEARCH)|{"benchmarks/completion-active-research/verify_owner.py",".github/workflows/controlled-benchmark.yml"})
    for path,sha in (FIXED|RESEARCH).items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and hashlib.sha256(file.read_bytes()).hexdigest()==sha)
    need(not git("status","--porcelain=v1","--untracked-files=all","--ignored=matching"))
    print("Exact owner event, immutable five-edge canonical ancestry and complete research source seals verified",flush=True)


if __name__=="__main__":
    main()
