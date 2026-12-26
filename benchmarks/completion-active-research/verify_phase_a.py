#!/usr/bin/env python3
"""Exact new Phase A direct child, owner event and immutable source admission."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
PARENT="9647c068c8e49f7dc4bca321b38e032cf7f0b1cc"
PARENT_TREE="6a6f31be1bc930c09bd53bb3f13df1334f9e5b4d"
CANDIDATE="e35a74b0440085a6a91240d91de2cca16e7fef2e"
CANDIDATE_TREE="c619c000deb131456a6e876e5e34b7937667107e"
BASE="a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE_TREE="f816f5654525a1aa260813c51e697e481501ec19"
REF="refs/heads/bench/553-exclusive-last-owner-mixed-4k-v1"
SELF="benchmarks/completion-active-research/verify_phase_a.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
CHANGED={
    "benchmarks/completion-active-research/precision_client.py":"fb95ca05b956903a0bbffaae5fbabce7511f07b1f80ea1e5474881d0ba958867",
    "benchmarks/completion-active-research/phase_a_host.py":"8a4caa6cde7b37b9e9a2eb7a67f7de44b3b8fd270eddb28325776961f18e6f0b",
    "benchmarks/completion-active-research/phase_a_prior.py":"83320b869991589f232ed733cfd720a726044f5c3069d63d7565c25143be94d4",
    "benchmarks/completion-active-research/phase_a_measure.py":"724bcb2780eaa101bc9e3af7728395dd63fc11d1f3c339ce824fc75ae5f91d07",
    "benchmarks/completion-active-research/test_phase_a.py":"37bbd6d776278bd2435d01bca894ccf789c6f3990b3602a40982edf83978e28c",
    "benchmarks/completion-active-research/README-PHASE-A.md":"b2c10b1ab77d4cddaf88f53da84a963874675f23f6e93c76f7dadd77c46575d6",
}
FIXED={
    ".bazelversion":{"mode":"100644","blob":"3b74042132a683b3543766b643b14c4e8ad6d698"},
    "BUILD.bazel":{"mode":"100644","blob":"633c7ef3ad9679cbe6581a6ec5f1860be7526ff6"},
    "MODULE.bazel":{"mode":"100644","blob":"d0bf398fec93f8ad27c0f5162b434bf5d50a9843"},
    "benchmarks/client/main.go":{"mode":"100644","blob":"a0fc8c67dcab416418a1ce19943afc6daf92fc6c"},
    "benchmarks/client/main_test.go":{"mode":"100644","blob":"7366d6b01ea8ca3e220852a42bab07fa26384c6a"},
    "benchmarks/completion-active-research/README.md":{"mode":"100644","blob":"be083249343e86e11a5f9d99c1c014960f19eff6"},
    "benchmarks/completion-active-research/build-owned.sh":{"mode":"100644","blob":"a81a1116fc7daa9590f947161b3c23306f7aebd6"},
    "benchmarks/completion-active-research/check_native.py":{"mode":"100644","blob":"a0ca7f6fbfc39cb8808a10672a06cf0f0856d0d7"},
    "benchmarks/completion-active-research/check_research_envelope.py":{"mode":"100644","blob":"302f99d2e96e25fdc8e7ff690fb3243380dff88b"},
    "benchmarks/completion-active-research/drop-controls.json":{"mode":"100644","blob":"6c5cebdbd7edbb01b3d8cd6fcbde24ec5bfe25fc"},
    "benchmarks/completion-active-research/dual_image.py":{"mode":"100644","blob":"8edfd73d500e9937cc46b53c629d489729ce9565"},
    "benchmarks/completion-active-research/exchange_proof.py":{"mode":"100644","blob":"a313a416f6212dfacba081253e568806e914ca41"},
    "benchmarks/completion-active-research/gate.py":{"mode":"100644","blob":"dea34e3028d44a7564725b47c71b57484f3df99e"},
    "benchmarks/completion-active-research/layout.py":{"mode":"100644","blob":"50064109ea683aa966fcee77740563bf846fd603"},
    "benchmarks/completion-active-research/native_mutants.py":{"mode":"100644","blob":"499f32fcd526685c4845861e0138b9a8ac154e65"},
    "benchmarks/completion-active-research/owned_server.rt":{"mode":"100644","blob":"ca0d4b14ec7834d35ff5f8ab8e6f81de08bd36c7"},
    "benchmarks/completion-active-research/strict_build_inputs.py":{"mode":"100644","blob":"315f6c499bf0487045e62e0649175e452f91452e"},
    "benchmarks/completion-active-research/strict_graph.py":{"mode":"100644","blob":"baa6ea56f40faedf0a59bbd190f473b7d281951e"},
    "benchmarks/completion-active-research/strict_logic_inventory.json":{"mode":"100644","blob":"466afe4f469483865720de56f72372828f781d4f"},
    "benchmarks/completion-active-research/test_gate.py":{"mode":"100644","blob":"4801075e03f70da98a93d52172084573f34b9a6c"},
    "benchmarks/completion-active-research/test_native.py":{"mode":"100644","blob":"18aef51d250a4bac70544bb0dbf7e3cb690747c8"},
    "benchmarks/completion-active-research/test_strict_build_inputs.py":{"mode":"100644","blob":"a62d68c38c397063e4f5c8c5d5a75af8dad427fe"},
    "benchmarks/completion-active-research/verify_owner.py":{"mode":"100644","blob":"2191a34282c257c337f9a25551747fb8177be83f"},
    "benchmarks/gin/go.mod":{"mode":"100644","blob":"5a308a048582a2d8c27452001db0b8bfbd0ccbbb"},
    "benchmarks/run.py":{"mode":"100644","blob":"939a97e3a572b490caeb4dc81443b07fd0163b36"},
    "src/pool/completion.rt":{"mode":"100644","blob":"b76ea80793d9cb3476fb928c00d3bd7a56e6535e"},
}


def need(ok):
    if not ok: raise ValueError("exact exclusive last-owner Phase A provenance refused")


def unique(pairs):
    result={}
    for key,value in pairs:
        need(key not in result)
        result[key]=value
    return result


def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args],text=True,timeout=60).strip()


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()


def main():
    head=os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None
         and head not in (BASE,CANDIDATE,PARENT) and os.environ["GITHUB_ACTIONS"]=="true"
         and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted" and os.environ["RUNNER_OS"]=="Linux"
         and os.environ["RUNNER_ARCH"]=="X64" and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["GITHUB_ACTOR"]==os.environ["GITHUB_TRIGGERING_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_EVENT_NAME"]=="push"
         and re.fullmatch(r"[1-9][0-9]*",os.environ["GITHUB_RUN_ID"])
         and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["BASE"]==BASE and os.environ["BASE_TREE"]==BASE_TREE
         and os.environ["CANDIDATE"]==CANDIDATE and os.environ["CANDIDATE_TREE"]==CANDIDATE_TREE
         and os.environ["PRIOR_RESEARCH"]==PARENT)
    with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as file:
        raw=file.read(1_000_001)
    need(0<len(raw)<=1_000_000)
    event=json.loads(raw,object_pairs_hook=unique)
    repo=event["repository"]
    need(type(repo["id"]) is int and repo["id"]==1503609059 and repo["full_name"]=="hvckfy/Rattle-Fang"
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"]==174900658 and repo["private"] is False
         and type(event["sender"]["id"]) is int and event["sender"]["id"]==174900658
         and event["sender"]["login"]=="hvckfy" and event["ref"]==REF and event["before"]==PARENT
         and event["after"]==head and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(git("rev-parse","HEAD")==head
         and git("rev-list","--parents","-n1","HEAD").split()==[head,PARENT]
         and git("rev-list","--parents","-n1",PARENT).split()==[PARENT,CANDIDATE]
         and git("rev-list","--parents","-n1",CANDIDATE).split()==[CANDIDATE,BASE]
         and git("rev-parse",PARENT+"^{tree}")==PARENT_TREE
         and git("rev-parse",CANDIDATE+"^{tree}")==CANDIDATE_TREE
         and git("rev-parse",BASE+"^{tree}")==BASE_TREE
         and git("diff","--name-only",BASE,CANDIDATE).splitlines()==["src/pool/completion.rt"])
    changed=git("diff","--name-only",PARENT,head).splitlines()
    need(len(changed)==len(set(changed)) and set(changed)==set(CHANGED)|{SELF,WORKFLOW})
    need(set(CHANGED).isdisjoint(FIXED))
    for path,expected in FIXED.items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and file.stat().st_size<=1_000_000
             and blob(file.read_bytes())==expected["blob"]
             and git("ls-tree","HEAD","--",path).split()[:3]==[expected["mode"],"blob",expected["blob"]])
    for path,sha in CHANGED.items():
        file=ROOT/path
        need(file.is_file() and not file.is_symlink() and file.stat().st_size<=1_000_000
             and hashlib.sha256(file.read_bytes()).hexdigest()==sha
             and git("ls-tree","HEAD","--",path).split()[0]=="100644")
    for path in (SELF,WORKFLOW):
        need((ROOT/path).is_file() and not (ROOT/path).is_symlink()
             and git("ls-tree","HEAD","--",path).split()[0]=="100644")
    need(not git("status","--porcelain","--untracked-files=all","--ignored=matching"))
    print("Exact owner event, immutable prior static parent and Phase A source-only child verified",flush=True)


if __name__=="__main__":main()
