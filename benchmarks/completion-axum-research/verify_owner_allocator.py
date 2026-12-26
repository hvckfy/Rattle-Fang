#!/usr/bin/env python3
"""Exact owner-only #565 post-outer-scope allocator diagnostic source roster."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
PARENT="6fdb2cafae4ca52ba83e3de25f72c3e2c53da547"
PARENT_TREE="4d3de765933a2613401e6c83f9a1d9f900c9e4aa"
PREVIOUS="0b7e15ad2c64351f994526e9a3051b9cf7bf9e91"
PREVIOUS_TREE="9cf384507ecdcaae43a2983ed850a1ba03562982"
EARLIER="83b280238c14337cd93eb4be74496e44f9e00865"
EARLIER_TREE="05394a16ed575c312c56698cdbafb54121a4579d"
BASE="fc496a7f169ca639ddc6504baed5336853015b64"
BASE_TREE="8d8cdfe761bae0f9c159d08914b3f3b0d824e72c"
OWNED="a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
OWNED_TREE="f816f5654525a1aa260813c51e697e481501ec19"
REF="refs/heads/bench/565-postjoin-allocator-v1"
SELF="benchmarks/completion-axum-research/verify_owner_allocator.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
CHANGED={
    "benchmarks/completion-axum-research/allocator_measure.py": "7d8cc7180d75039cc27df8abb3a25a6e1012c7d90a5b77a571cc93185344cac0",
    "benchmarks/completion-axum-research/allocator_observe.py": "908cf3dfd87c90ee4eb35c5aca2e470f328f6de3aee387a3a58f227224bfaa18",
    "benchmarks/completion-axum-research/ALLOCATOR-POSTJOIN.md": "a964448e127eba75c4bb5dc450b0ae13ccbdf3e2ef684d6052d2996dfd976101",
    "benchmarks/completion-axum-research/check_native.py": "7ba3ed10319feec67c8c892a74a62c90a3edd5002dd9ef79e949a3f534d314e5",
    "benchmarks/completion-axum-research/owned_allocator_postjoin_server.rt": "907fbfd56ad77c51924f2c57c15d1a1863048f443cab868f30382a60e41c4403",
    "benchmarks/completion-axum-research/rss-build-owned-allocator.sh": "0eefad956b9bf20ce8188b18aa888cf5a759e3c3ef440e2e8f8a65a3a7a2c34e",
    "benchmarks/completion-axum-research/strict_build_inputs.py": "5a19269b5f3e59f4fb749cdc302c0491e64726db5c5d86559b2675a80090f200",
    "benchmarks/completion-axum-research/test_allocator_postjoin.py": "906fa23f229c58524604c060bb4e8c6255be5ededf39188cf8e4d8777f6cd79c"
}
UNCHANGED={
    "benchmarks/completion-axum-research/owned_observed_server.rt": "fd378717d92d806c2db61eb72845b01549d1a61fec1d40221ac197fccb20ccf0",
    "benchmarks/completion-axum-research/rss-build-owned-observed.sh": "70f8eec8148fcfb41aedd8ca204468f85bf873b30a2238e12151908893a5e441",
    "benchmarks/completion-axum-research/owner_observe.py": "7ef69db5bf5b6a1fc6aa76194d13cc75efcb5fbc56e1b3877c5857273808ba0a",
    "benchmarks/completion-axum-research/owner_measure.py": "22129508e167c45e484384f416ae0a2d8da8e483276fb1f7995878095422f4f3",
    "benchmarks/completion-axum-research/test_owner_observe.py": "9c0df552bf813c915c2498424609d9612dd8b2f80543e396a15af75d69433691",
    "benchmarks/completion-axum-research/OWNER-RESIDENCY.md": "5970cbaaddfe096c67972fe3787baae92b01066d9051370223bd8e48aa323fe2",
    "benchmarks/completion-axum-research/rss_measure.py": "7dd588c7bc7c3f574c9af756dd8900f498eb1c64c75c2b189a14962abb86e244",
    "benchmarks/completion-axum-research/rss_observe.py": "3c6d3a1322e2957e54ce45836b1c653454e40110c7ca9a8a052fddd0dd43cba7",
    "benchmarks/completion-axum-research/rss-build-fang.sh": "3a9a7c259980343ed2751fb14d51b029e14a4064a2011a0fd7e0bfa42a1a785f",
    "benchmarks/completion-axum-research/RSS-SCALING.md": "3203aee5bf07a053e105795b5742978b72114863e0d49e752b0fca53da513f73",
    "benchmarks/completion-axum-research/test_rss_scale.py": "bac853cc635bb7e83605ff7441cb9ef3cadb1cf41f3fccec60ffa51b2d7751f2",
    "benchmarks/completion-axum-research/verify_rss_owner.py": "0363d9a3a987d456a6ad13460d22e1c4df508735a327c43a2c10b30e2da11a0d",
    "benchmarks/completion-axum-research/owned_server.rt": "330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568",
    "benchmarks/completion-axum-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/completion-axum-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/completion-axum-research/precision_client.py": "fb95ca05b956903a0bbffaae5fbabce7511f07b1f80ea1e5474881d0ba958867",
    "benchmarks/completion-axum-research/test_native.py": "2650c708008302e6e45ef1bdf73f2d0caa045e0959db64f5c286b0f7948fb7e0",
    "benchmarks/completion-axum-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167",
    "MODULE.bazel": "0ffdd46d59e0bfbeb82b38eb0b0ec1059897947fb73e4dfb86d3fca2e46b73c2",
    "benchmarks/run.py": "01360b0a617f1973120c33d911427befd9914cf6cc0d596ff846dc29a9d62f70",
    "benchmarks/completion-axum-research/verify_owner_residency.py": "369c39369cb22875ce009ee89ecabf059dc074ec00a6e6d9e49ebc0389be5b44"
}


def need(ok):
    if not ok:
        raise ValueError("exact postjoin allocator research provenance refused")


def unique(pairs):
    result={}
    for key,value in pairs:
        need(key not in result)
        result[key]=value
    return result


def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),"--no-replace-objects",*args],text=True,timeout=60).strip()


def main():
    head=os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None
         and head not in (BASE,OWNED,EARLIER,PREVIOUS,PARENT)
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
         and os.environ["CANDIDATE"]==OWNED and os.environ["CANDIDATE_TREE"]==OWNED_TREE
         and os.environ["PRIOR_RESEARCH"]==PARENT)
    with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as file:
        raw=file.read(1_000_001)
    need(0<len(raw)<=1_000_000)
    event=json.loads(raw,object_pairs_hook=unique)
    repo=event["repository"]
    need(type(repo["id"]) is int and repo["id"]==1503609059 and repo["full_name"]=="hvckfy/Rattle-Fang"
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"]==174900658 and repo["private"] is False
         and type(event["sender"]["id"]) is int and event["sender"]["id"]==174900658
         and event["sender"]["login"]=="hvckfy"
         and event["ref"]==REF and event["before"]==PARENT and event["after"]==head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(git("rev-parse","HEAD")==head
         and git("rev-list","--parents","-n1","HEAD").split()==[head,PARENT]
         and git("rev-list","--parents","-n1",PARENT).split()==[PARENT,PREVIOUS]
         and git("rev-list","--parents","-n1",PREVIOUS).split()==[PREVIOUS,EARLIER]
         and git("rev-list","--parents","-n1",EARLIER).split()==[EARLIER,OWNED]
         and git("rev-parse",EARLIER+"^{tree}")==EARLIER_TREE
         and git("rev-parse",PARENT+"^{tree}")==PARENT_TREE
         and git("rev-parse",PREVIOUS+"^{tree}")==PREVIOUS_TREE
         and git("rev-parse",BASE+"^{tree}")==BASE_TREE
         and git("rev-parse",OWNED+"^{tree}")==OWNED_TREE)
    changed=git("diff","--name-only",PARENT,head).splitlines()
    need(len(changed)==len(set(changed)) and set(changed)==set(CHANGED)|{SELF,WORKFLOW})
    need(set(CHANGED).isdisjoint(UNCHANGED))
    for path,sha in (UNCHANGED|CHANGED).items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and file.stat().st_size<=1_000_000
             and hashlib.sha256(file.read_bytes()).hexdigest()==sha
             and git("ls-tree","HEAD","--",path).split()[0]=="100644")
    for path in (SELF,WORKFLOW):
        need((ROOT/path).is_file() and not (ROOT/path).is_symlink()
             and git("ls-tree","HEAD","--",path).split()[0]=="100644")
    need(not git("status","--porcelain","--untracked-files=all","--ignored=matching"))
    print("Exact owner event, immutable #565 passive parent and source-only postjoin diagnostic child verified",flush=True)


if __name__=="__main__":
    main()
