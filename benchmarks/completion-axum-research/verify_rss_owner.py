#!/usr/bin/env python3
"""Verify the exact #565 owner event, immutable comparison ancestry and RSS source roster."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
BASE="fc496a7f169ca639ddc6504baed5336853015b64"
BASE_TREE="8d8cdfe761bae0f9c159d08914b3f3b0d824e72c"
CANDIDATE="a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
CANDIDATE_TREE="f816f5654525a1aa260813c51e697e481501ec19"
CANDIDATE_FIRST_PARENT="14c820e3206cb9e540116cc9311a23e92b488ef9"
REF="refs/heads/bench/565-rss-load-scaling-v1.1"
PRIOR="83b280238c14337cd93eb4be74496e44f9e00865"
PRIOR_TREE="05394a16ed575c312c56698cdbafb54121a4579d"
FIXED={
    "benchmarks/run.py": "01360b0a617f1973120c33d911427befd9914cf6cc0d596ff846dc29a9d62f70",
    "benchmarks/client/main.go": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "benchmarks/axum/src/main.rs": "28f371aa3b1624510635c630baf39ba1b1ec9d280065ee658d0d68d1c01de471",
    "benchmarks/axum/Cargo.toml": "126ffa9a7148446acc438880f68b0c0225e8a2cf5ec2cf9049387a4f457b8922",
    "benchmarks/axum/Cargo.lock": "4e84f2865e5e26f524682cecca0959d15d5723d9a34be23b4cb3d5f992d6f1ee",
    "benchmarks/axum/rust-toolchain.toml": "0084bb90b4b1442aa0a926f0d3e422602cdc6e1a877a161fd4ab9a0b25d6e66b",
    "benchmarks/gin/go.mod": "3e873982d4e351bf164cd2fd8ddab4753b85dc47c0724921356e2a1fd3350c69",
    "benchmarks/test_run.py": "eec0d658b1e858347e6843d96989dd5d6206f617a04cc767840fbb38065f4701",
    "benchmarks/fang_server.rt": "b3a96773dd0af065751a2273eab461f79e4142a00e54fef1b13c2da11fc12d57",
    ".bazelversion": "ea5c03ac72d50565d704d4bb619237f8cdbd0f1f72f91c49762e66521e9a6126",
    "benchmarks/client/main_test.go": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
    "benchmarks/BUILD.bazel": "c67559edb7d2032e842901574bec7a0df140e776003685865baa8b0562c640b6",
    "benchmarks/MODULE.bazel": "f6b2f2d50f3923a95adde32ac73b51c59d40c6bfaeedd44d07a5a3f5eef13f75",
    "benchmarks/.bazelversion": "ea5c03ac72d50565d704d4bb619237f8cdbd0f1f72f91c49762e66521e9a6126",
    "BUILD.bazel": "816c10431e184f826e9df4d922aa4a100eabf24a6228e6bb177869799989bdc3",
    "MODULE.bazel": "0ffdd46d59e0bfbeb82b38eb0b0ec1059897947fb73e4dfb86d3fca2e46b73c2",
    "benchmarks/axum/.gitignore": "b53ee26e6ff1da219b0563333a76d2c9ec19eec713d6ee54e11a1edacb0e9f3d"
}
RESEARCH={
    "benchmarks/completion-axum-research/strict_build_inputs.py": "e5166587d5ddb2c6314b713703b8802d13596d5a109a7f5f3362f681a61fb312",
    "benchmarks/completion-axum-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/completion-axum-research/check_native.py": "4d8aa48de974d305a0753d2f652c833c214999b1e1e60b3e062a9a1622886f77",
    "benchmarks/completion-axum-research/owned_server.rt": "330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568",
    "benchmarks/completion-axum-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/completion-axum-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167",
    "benchmarks/completion-axum-research/test_native.py": "2650c708008302e6e45ef1bdf73f2d0caa045e0959db64f5c286b0f7948fb7e0",
    "benchmarks/completion-axum-research/precision_client.py": "fb95ca05b956903a0bbffaae5fbabce7511f07b1f80ea1e5474881d0ba958867",
    "benchmarks/completion-axum-research/test_precision_client.py": "2db7485c522d3c4175f7facc3018758a2f33acd2d985303d77e7797186256e54",
    "benchmarks/completion-axum-research/build-fang.sh": "10fbcde51a079df58a0b7ce8da4d450338833ed4689ecb13026dd8b4b89f078b",
    "benchmarks/completion-axum-research/axum_receipt.py": "d6a853e289b69faa41b1882dda6587daa49e904dbfdff17f0fda64547afc51c3",
    "benchmarks/completion-axum-research/measure.py": "fa0e1157ecee1425ceb8bf92e4d81c7589d423a4dfe0fe4ecddc2fdc46052391",
    "benchmarks/completion-axum-research/test_measure.py": "6d07d2cb2d37753aa53ce6e440beff99c9f97e18a37debd8abd1f56f4204edb3",
    "benchmarks/completion-axum-research/test_axum_receipt.py": "aafeec3d7359835e0d8a3aa2e4e827f3c108a170745d8ecf7e2e212b4b045174",
    "benchmarks/completion-axum-research/README.md": "f2353d75b5e3d784c7ec3f93a03b2acd487e7d28ea5425da5cf9adbdb39833ab"
}

NEW={
    "benchmarks/completion-axum-research/rss_measure.py": "7dd588c7bc7c3f574c9af756dd8900f498eb1c64c75c2b189a14962abb86e244",
    "benchmarks/completion-axum-research/rss_observe.py": "3c6d3a1322e2957e54ce45836b1c653454e40110c7ca9a8a052fddd0dd43cba7",
    "benchmarks/completion-axum-research/rss-build-fang.sh": "3a9a7c259980343ed2751fb14d51b029e14a4064a2011a0fd7e0bfa42a1a785f",
    "benchmarks/completion-axum-research/test_rss_scale.py": "bac853cc635bb7e83605ff7441cb9ef3cadb1cf41f3fccec60ffa51b2d7751f2",
    "benchmarks/completion-axum-research/RSS-SCALING.md": "3203aee5bf07a053e105795b5742978b72114863e0d49e752b0fca53da513f73",
}
ORIGINAL_OWNER_VERIFY="2c5ba640ff0461d9017d0c225e2f4a9ef58dec0983d953d9c7ff056830bf1c35"

def need(ok):
    if not ok:
        raise ValueError("exact owner/RSS research source provenance refused")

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
         and head not in (BASE,CANDIDATE,PRIOR)
         and os.environ["GITHUB_ACTIONS"]=="true"
         and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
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
         and event["ref"]==REF and event["before"]==PRIOR and event["after"]==head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(git("rev-parse","HEAD")==head
         and git("rev-list","--parents","-n1","HEAD").split()==[head,PRIOR]
         and git("rev-list","--parents","-n1",PRIOR).split()==[PRIOR,CANDIDATE]
         and git("rev-parse",PRIOR+"^{tree}")==PRIOR_TREE
         and git("rev-list","--parents","-n1",CANDIDATE).split()==[CANDIDATE,CANDIDATE_FIRST_PARENT,BASE]
         and git("rev-parse",BASE+"^{tree}")==BASE_TREE
         and git("rev-parse",CANDIDATE+"^{tree}")==CANDIDATE_TREE)
    need(set(git("diff","--name-only",PRIOR,head).splitlines())==
         set(NEW)|{"benchmarks/completion-axum-research/verify_rss_owner.py",".github/workflows/controlled-benchmark.yml"})
    # The previously reviewed source, original workload and proof helpers
    # remain unchanged; only the separate bounded study and workflow differ.
    for path,sha in (FIXED|RESEARCH|NEW|{"benchmarks/completion-axum-research/verify_owner.py":ORIGINAL_OWNER_VERIFY}).items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and hashlib.sha256(file.read_bytes()).hexdigest()==sha
             and git("ls-tree","HEAD","--",path).split()[0]=="100644")
    need(not git("status","--porcelain","--untracked-files=all","--ignored=matching"))
    print("Exact owner event, immutable original #531 comparison ancestry and complete RSS source seals verified",flush=True)


if __name__=="__main__":
    main()
