#!/usr/bin/env python3
"""Exact owner-only baseline diagnostic research child and bounded source roster."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
PARENT="2686f00d45d976c6af1837465bb5f6d710bf8910"
INDEXED="974daeb1ef7d3ab68ea3c85b6af1b844d3971cbe"
PARENT_TREE="88295eafa48fb69f02676a14466593ea5688f024"
BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
BASE_TREE="a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d"
REF="refs/heads/bench/189-generator-late-cluster-diagnostic-v1"
SELF="benchmarks/radix-http-research/verify_diagnostic_owner.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
CHANGED={
    "benchmarks/radix-http-research/diagnostic_client.go": "49f3728df781c58b89ce250ee20b51182343826d0485bbfc82efb8e75ad1c30a",
    "benchmarks/radix-http-research/diagnostic_support.go": "a61f430c8412a2cbd04babc723a6befe755477f5478e9322a2f224ec326302ab",
    "benchmarks/radix-http-research/diagnostic_trace.py": "316b80cf4516cd020988e1ceaca5faa71a407bb67cc0e883f60217c3e017589b",
    "benchmarks/radix-http-research/diagnostic_host.py": "72634ae2e0ca4de7029bd62bed35258b6688ac3e2278e4950dff064be037f6d3",
    "benchmarks/radix-http-research/build-diagnostic-base.sh": "9485179d55757260ea48624a15e5e2646d59b9dae82c9790a488640676711325",
    "benchmarks/radix-http-research/diagnostic_study.py": "181b9df4a85ab349bf876a3218429cd48bbfe9803eb8769bc9f9f4b63e26a244",
    "benchmarks/radix-http-research/test_diagnostic.py": "305389903403e152090969ff0ee41170152bfc286d99bce7f8f5604677a672ff",
    "benchmarks/radix-http-research/README-DIAGNOSTIC.md": "d344eb458b3bef09e0eeb1338c117c0b1e9b723290587c24caa2286d05493210"
}
UNCHANGED={
    "benchmarks/radix-http-research/radix_server.rt": "f130a19296f74ed9fec8be1e50b2e5d16d42512423abe4c03a1f55e251354f0e",
    "benchmarks/radix-http-research/axum_server.rs": "cb0db98513ce055a5f9b2a676d4a73817a91931e904d83d361e1667eed4b6824",
    "benchmarks/radix-http-research/client.go": "8da8302734bbb8a55105b055c7750f455c5c843c4277e671b3f6bce6a8f996b0",
    "benchmarks/radix-http-research/client_test.go": "e3d21ad393740b8d8fe8aa3511b24f857193119337bee73968e62e11a08c7b4a",
    "benchmarks/radix-http-research/strict_build_inputs.py": "0d140efa0640d9d36aec8d9766c342f2638b2c0653b85f69fc92639493b7e949",
    "benchmarks/radix-http-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/radix-http-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/radix-http-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167",
    "benchmarks/radix-http-research/check_native.py": "6cff573847bde5c15772e999c1414aee4689ca44eb569ed80610f8358d8419c1",
    "benchmarks/radix-http-research/test_native.py": "8a2894870552f09e4cb2cc027ba59ff751d4afa6704ff659e6fb086e05481f9d",
    "benchmarks/radix-http-research/build-strict.sh": "c33c20825d6e55b06fce078e135d5edd212a97f98543638eb3fccfc5ccf39ce5",
    "benchmarks/radix-http-research/axum_receipt.py": "1c5db63f6bd279b9fd5097ccbaa03ff013032cc11233d808e4cd8f9a141da4e7",
    "benchmarks/radix-http-research/client_receipt.py": "e269cd6cf027a0efd67f954d2dbfd2343a77434df66a6292b7de4b795ad2a4c7",
    "benchmarks/radix-http-research/host_guard.py": "029d6bf9769f964f56073ff51c71eaf6128494563b88f881c524378e55fb87f4",
    "benchmarks/radix-http-research/measure.py": "1431035504ae3a58def5d69bd14aa4d8a4d2e01396be767e8b614c6c8394b6d0",
    "benchmarks/radix-http-research/test_measure.py": "a21c5c1f4abaf92ef155d2e915d2b8c66fa55ec616dd99d23a8921e170f6e4e2",
    "benchmarks/radix-http-research/README.md": "69198854822915f27a44e804c582b322bd6633d5c09fed4e92407b3411d04032",
    "src/routing.rt": "d6eed51e2d60b35ac48d8a00592906e8e367dd6bd8ae71182adba8105cef09b2",
    "benchmarks/run.py": "ab8165835d0fb6728afcf841d7543f06950cfadf6416186467cfdf8ec6ee09a9",
    "benchmarks/client/main.go": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "benchmarks/client/main_test.go": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
    "benchmarks/BUILD.bazel": "c67559edb7d2032e842901574bec7a0df140e776003685865baa8b0562c640b6",
    "benchmarks/MODULE.bazel": "f6b2f2d50f3923a95adde32ac73b51c59d40c6bfaeedd44d07a5a3f5eef13f75",
    "benchmarks/axum/Cargo.lock": "4e84f2865e5e26f524682cecca0959d15d5723d9a34be23b4cb3d5f992d6f1ee",
    "benchmarks/axum/Cargo.toml": "126ffa9a7148446acc438880f68b0c0225e8a2cf5ec2cf9049387a4f457b8922",
    "benchmarks/axum/rust-toolchain.toml": "0084bb90b4b1442aa0a926f0d3e422602cdc6e1a877a161fd4ab9a0b25d6e66b",
    "benchmarks/axum/src/main.rs": "28f371aa3b1624510635c630baf39ba1b1ec9d280065ee658d0d68d1c01de471",
    "benchmarks/radix-http-research/verify_owner.py": "240ca9df12d36e648f1d60941fa75d7400b21fdc68c724f8d51526375ff4eefd"
}


def need(ok):
    if not ok:
        raise ValueError("exact radix HTTP research provenance refused")


def unique(pairs):
    result={}
    for key,value in pairs:
        need(key not in result)
        result[key]=value
    return result


def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args],text=True,timeout=60).strip()


def main():
    head=os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None
         and head not in (BASE,PARENT)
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
         and git("rev-parse",PARENT+"^{tree}")==PARENT_TREE
         and git("rev-parse",BASE+"^{tree}")==BASE_TREE
         and git("rev-list","--parents","-n1",PARENT).split()==[PARENT,INDEXED]
         and git("rev-list","--count",BASE+".."+PARENT)=="3"
         and git("diff","--name-only",BASE,INDEXED).splitlines()==["src/routing.rt"]
         and os.environ["RUNNER_OS"]=="Linux" and os.environ["RUNNER_ARCH"]=="X64")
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
    print("Exact owner event, immutable #189 prior research and baseline diagnostic child verified",flush=True)


if __name__=="__main__":
    main()
