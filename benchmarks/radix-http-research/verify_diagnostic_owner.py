#!/usr/bin/env python3
"""Exact owner-only baseline diagnostic research child and bounded source roster."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
PARENT="2191961da654834b7029d6d13a9cc2101ec66d7e"
PREFLIGHT_V2="045be8691c50b6cf3e218ebef3ff6e785d96da33"
ORIGINAL_DIAGNOSTIC="479c407be10ac3d9c33e7a9b50d31e5155e3f49a"
ORIGINAL_PRIMARY="2686f00d45d976c6af1837465bb5f6d710bf8910"
INDEXED="974daeb1ef7d3ab68ea3c85b6af1b844d3971cbe"
PARENT_TREE="1ddb20c538df4e1ec493cf93c4da663400e146cf"
PREFLIGHT_V2_TREE="dc9348bfef5ba7b7e2e4f98d8ed188bcf2bc7564"
ORIGINAL_DIAGNOSTIC_TREE="253deb97d134293be74fc0f31b4eec3c0bf2c23e"
ORIGINAL_PRIMARY_TREE="88295eafa48fb69f02676a14466593ea5688f024"
BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
BASE_TREE="a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d"
REF="refs/heads/bench/189-generator-late-cluster-diagnostic-prepared-v2"
SELF="benchmarks/radix-http-research/verify_diagnostic_owner.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
CHANGED={
    "benchmarks/radix-http-research/decoder_preflight.py": "c4d8c3945681678b831c6ff897518b8c31ab160322629ed3e23c87a7491e8b80",
    "benchmarks/radix-http-research/diagnostic_decoder.py": "560f2aaffc80212840d7238df85d7d81681a41c3f4db4fecdc98443a1934a077",
    "benchmarks/radix-http-research/diagnostic_study.py": "7f05fbea8234a910d1e3e28c3a2a639515ba29289d5d24cdf860bb0771e95c09",
    "benchmarks/radix-http-research/diagnostic_trace.py": "97ed865a54d639fe7e2fbf89552b255434ef232fa4a06416848b7cea49b9d9c9",
    "benchmarks/radix-http-research/README-DIAGNOSTIC.md": "dacbf4435f048d142b85f1af3f77ded25f2372cd0ce295bdc4c3035e2b05ee77",
    "benchmarks/radix-http-research/test_diagnostic.py": "d19d250ad54d7419fb7edd782cd97333c2499ee976076aabe0e0d974e1fe08c8",
}
UNCHANGED={
    "benchmarks/axum/Cargo.lock": "4e84f2865e5e26f524682cecca0959d15d5723d9a34be23b4cb3d5f992d6f1ee",
    "benchmarks/axum/Cargo.toml": "126ffa9a7148446acc438880f68b0c0225e8a2cf5ec2cf9049387a4f457b8922",
    "benchmarks/axum/rust-toolchain.toml": "0084bb90b4b1442aa0a926f0d3e422602cdc6e1a877a161fd4ab9a0b25d6e66b",
    "benchmarks/axum/src/main.rs": "28f371aa3b1624510635c630baf39ba1b1ec9d280065ee658d0d68d1c01de471",
    "benchmarks/BUILD.bazel": "c67559edb7d2032e842901574bec7a0df140e776003685865baa8b0562c640b6",
    "benchmarks/client/main_test.go": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
    "benchmarks/client/main.go": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "benchmarks/MODULE.bazel": "f6b2f2d50f3923a95adde32ac73b51c59d40c6bfaeedd44d07a5a3f5eef13f75",
    "benchmarks/radix-http-research/axum_receipt.py": "1c5db63f6bd279b9fd5097ccbaa03ff013032cc11233d808e4cd8f9a141da4e7",
    "benchmarks/radix-http-research/axum_server.rs": "cb0db98513ce055a5f9b2a676d4a73817a91931e904d83d361e1667eed4b6824",
    "benchmarks/radix-http-research/build-diagnostic-base.sh": "9485179d55757260ea48624a15e5e2646d59b9dae82c9790a488640676711325",
    "benchmarks/radix-http-research/build-strict.sh": "c33c20825d6e55b06fce078e135d5edd212a97f98543638eb3fccfc5ccf39ce5",
    "benchmarks/radix-http-research/check_native.py": "6cff573847bde5c15772e999c1414aee4689ca44eb569ed80610f8358d8419c1",
    "benchmarks/radix-http-research/client_receipt.py": "e269cd6cf027a0efd67f954d2dbfd2343a77434df66a6292b7de4b795ad2a4c7",
    "benchmarks/radix-http-research/client_test.go": "e3d21ad393740b8d8fe8aa3511b24f857193119337bee73968e62e11a08c7b4a",
    "benchmarks/radix-http-research/client.go": "8da8302734bbb8a55105b055c7750f455c5c843c4277e671b3f6bce6a8f996b0",
    "benchmarks/radix-http-research/decoder_preflight_main.go": "945d571d09e54347e6cef78c877711eda66568351b1f5f1b474d036d6214fc85",
    "benchmarks/radix-http-research/decoder_tool.py": "0dd62221b717ffad070ed0e0f55812d2715c1e48dae58922c91cb8e81902fc36",
    "benchmarks/radix-http-research/diagnostic_client.go": "49f3728df781c58b89ce250ee20b51182343826d0485bbfc82efb8e75ad1c30a",
    "benchmarks/radix-http-research/diagnostic_host.py": "72634ae2e0ca4de7029bd62bed35258b6688ac3e2278e4950dff064be037f6d3",
    "benchmarks/radix-http-research/diagnostic_support.go": "a61f430c8412a2cbd04babc723a6befe755477f5478e9322a2f224ec326302ab",
    "benchmarks/radix-http-research/host_guard.py": "029d6bf9769f964f56073ff51c71eaf6128494563b88f881c524378e55fb87f4",
    "benchmarks/radix-http-research/measure.py": "1431035504ae3a58def5d69bd14aa4d8a4d2e01396be767e8b614c6c8394b6d0",
    "benchmarks/radix-http-research/radix_server.rt": "f130a19296f74ed9fec8be1e50b2e5d16d42512423abe4c03a1f55e251354f0e",
    "benchmarks/radix-http-research/README-DECODER-PREFLIGHT.md": "2edd51ca4214844201c0c7dd3f1ea37cca6326acd4841346e3d42ce1c0e05a46",
    "benchmarks/radix-http-research/README.md": "69198854822915f27a44e804c582b322bd6633d5c09fed4e92407b3411d04032",
    "benchmarks/radix-http-research/strict_build_inputs.py": "0d140efa0640d9d36aec8d9766c342f2638b2c0653b85f69fc92639493b7e949",
    "benchmarks/radix-http-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/radix-http-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/radix-http-research/test_decoder_preflight.py": "9944f4516a34194179610419ce9cb810942efd8618f1444dd8fa0f6cf54168cd",
    "benchmarks/radix-http-research/test_measure.py": "a21c5c1f4abaf92ef155d2e915d2b8c66fa55ec616dd99d23a8921e170f6e4e2",
    "benchmarks/radix-http-research/test_native.py": "8a2894870552f09e4cb2cc027ba59ff751d4afa6704ff659e6fb086e05481f9d",
    "benchmarks/radix-http-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167",
    "benchmarks/radix-http-research/verify_decoder_preflight_owner.py": "265ad8504e20afa035e2727b91b8ec28d1af6ed9accfe690685feec4361b2ea9",
    "benchmarks/radix-http-research/verify_owner.py": "240ca9df12d36e648f1d60941fa75d7400b21fdc68c724f8d51526375ff4eefd",
    "benchmarks/run.py": "ab8165835d0fb6728afcf841d7543f06950cfadf6416186467cfdf8ec6ee09a9",
    "src/routing.rt": "d6eed51e2d60b35ac48d8a00592906e8e367dd6bd8ae71182adba8105cef09b2",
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
    return subprocess.check_output(["git","--no-replace-objects","-C",str(ROOT),*args],text=True,timeout=60).strip()

def tree(ref):
    raw=subprocess.check_output(["git","--no-replace-objects","-C",str(ROOT),"ls-tree","-r","-z",ref],timeout=60)
    need(0<len(raw)<=4<<20 and raw.endswith(b"\0"))
    rows={}
    for line in raw[:-1].split(b"\0"):
        left,path=line.decode("utf-8","strict").split("\t",1)
        mode,kind,blob=left.split(" ")
        need(path not in rows and kind=="blob" and mode in ("100644","100755","120000")
             and re.fullmatch(r"[a-f0-9]{40}",blob) is not None)
        rows[path]=(mode,blob)
    return rows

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
         and git("rev-list","--parents","-n1",PARENT).split()==[PARENT,PREFLIGHT_V2]
         and git("rev-parse",PREFLIGHT_V2+"^{tree}")==PREFLIGHT_V2_TREE
         and git("rev-list","--parents","-n1",PREFLIGHT_V2).split()==[PREFLIGHT_V2,ORIGINAL_DIAGNOSTIC]
         and git("rev-parse",ORIGINAL_DIAGNOSTIC+"^{tree}")==ORIGINAL_DIAGNOSTIC_TREE
         and git("rev-list","--parents","-n1",ORIGINAL_DIAGNOSTIC).split()==[ORIGINAL_DIAGNOSTIC,ORIGINAL_PRIMARY]
         and git("rev-parse",ORIGINAL_PRIMARY+"^{tree}")==ORIGINAL_PRIMARY_TREE
         and git("rev-list","--parents","-n1",ORIGINAL_PRIMARY).split()==[ORIGINAL_PRIMARY,INDEXED]
         and git("rev-list","--count",BASE+".."+ORIGINAL_PRIMARY)=="3"
         and git("diff","--name-only",BASE,INDEXED).splitlines()==["src/routing.rt"]
         and os.environ["RUNNER_OS"]=="Linux" and os.environ["RUNNER_ARCH"]=="X64")
    before,after=tree(PARENT),tree(head)
    changed={p for p in set(before)|set(after) if before.get(p)!=after.get(p)}
    need(len(before)==1074 and len(after)==1075 and changed==set(CHANGED)|{SELF,WORKFLOW}
         and set(before)<=set(after) and set(after)-set(before)=={"benchmarks/radix-http-research/diagnostic_decoder.py"}
         and all(p in after and after[p][0]=="100644" for p in changed)
         and set(CHANGED).isdisjoint(UNCHANGED))
    for path,sha in (UNCHANGED|CHANGED).items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and 0<file.stat().st_size<=1_000_000
             and after[path][0]=="100644")
        raw=file.read_bytes()
        need(len(raw)==file.stat().st_size and hashlib.sha256(raw).hexdigest()==sha
             and hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()==after[path][1])
    for path in (SELF,WORKFLOW):
        need((ROOT/path).is_file() and not (ROOT/path).is_symlink()
             and git("ls-tree","HEAD","--",path).split()[0]=="100644")
    need(not git("status","--porcelain","--untracked-files=all","--ignored=matching"))
    print("Exact owner event, immutable #189 history and prepared-decoder baseline diagnostic child verified",flush=True)


if __name__=="__main__":
    main()
