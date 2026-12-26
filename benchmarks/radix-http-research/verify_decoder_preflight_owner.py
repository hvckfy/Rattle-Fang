#!/usr/bin/env python3
"""Exact immutable owner-only decoder preflight source roster."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

ROOT=Path(__file__).resolve().parents[2]
PARENT="045be8691c50b6cf3e218ebef3ff6e785d96da33"
PARENT_TREE="dc9348bfef5ba7b7e2e4f98d8ed188bcf2bc7564"
REF="refs/heads/bench/189-generator-trace-decoder-preflight-v4"
SELF="benchmarks/radix-http-research/verify_decoder_preflight_owner.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
PINS={
    "benchmarks/radix-http-research/decoder_tool.py": "0dd62221b717ffad070ed0e0f55812d2715c1e48dae58922c91cb8e81902fc36",
    "benchmarks/radix-http-research/decoder_preflight.py": "77b0c9970adc452b5f27027ba8ee71dde24abfc56e08d21548731ce117e400e5",
    "benchmarks/radix-http-research/test_decoder_preflight.py": "9944f4516a34194179610419ce9cb810942efd8618f1444dd8fa0f6cf54168cd",
    "benchmarks/radix-http-research/README-DECODER-PREFLIGHT.md": "2edd51ca4214844201c0c7dd3f1ea37cca6326acd4841346e3d42ce1c0e05a46",
}
UNCHANGED={
    "benchmarks/radix-http-research/decoder_preflight_main.go":"945d571d09e54347e6cef78c877711eda66568351b1f5f1b474d036d6214fc85",
    "benchmarks/radix-http-research/diagnostic_trace.py":"316b80cf4516cd020988e1ceaca5faa71a407bb67cc0e883f60217c3e017589b",
    "benchmarks/radix-http-research/diagnostic_study.py":"181b9df4a85ab349bf876a3218429cd48bbfe9803eb8769bc9f9f4b63e26a244",
    "benchmarks/radix-http-research/host_guard.py":"029d6bf9769f964f56073ff51c71eaf6128494563b88f881c524378e55fb87f4",
    "benchmarks/radix-http-research/client.go":"8da8302734bbb8a55105b055c7750f455c5c843c4277e671b3f6bce6a8f996b0",
    "benchmarks/radix-http-research/measure.py":"1431035504ae3a58def5d69bd14aa4d8a4d2e01396be767e8b614c6c8394b6d0",
    "benchmarks/run.py":"ab8165835d0fb6728afcf841d7543f06950cfadf6416186467cfdf8ec6ee09a9",
}
def need(ok):
    if not ok:raise ValueError("fixed decoder preflight source identity refused")

def unique(pairs):
    out={}
    for key,value in pairs:
        need(key not in out);out[key]=value
    return out

def git(*args):
    return subprocess.check_output(["git","--no-replace-objects","-C",str(ROOT),*args],timeout=60)

def tree(ref):
    raw=git("ls-tree","-r","-z",ref)
    need(0<len(raw)<=4<<20 and raw.endswith(b"\0"))
    result={}
    for row in raw[:-1].split(b"\0"):
        left,path=row.decode("utf-8","strict").split("\t",1)
        mode,kind,blob=left.split(" ")
        need(path not in result and kind=="blob" and mode in ("100644","100755","120000")
             and re.fullmatch(r"[a-f0-9]{40}",blob) is not None)
        result[path]=(mode,blob)
    return result

def main():
    head=os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None and head!=PARENT
         and os.environ["GITHUB_ACTIONS"]=="true"
         and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and os.environ["RUNNER_OS"]=="Linux" and os.environ["RUNNER_ARCH"]=="X64"
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["GITHUB_ACTOR"]==os.environ["GITHUB_TRIGGERING_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_EVENT_NAME"]=="push"
         and re.fullmatch(r"[1-9][0-9]*",os.environ["GITHUB_RUN_ID"]) is not None
         and os.environ["GITHUB_RUN_ATTEMPT"]=="1")
    with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as stream:
        raw=stream.read(1_000_001)
    need(0<len(raw)<=1_000_000)
    event=json.loads(raw,object_pairs_hook=unique)
    repo=event["repository"]
    need(type(repo["id"]) is int and repo["id"]==1503609059 and repo["full_name"]=="hvckfy/Rattle-Fang"
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"]==174900658
         and repo["private"] is False and type(event["sender"]["id"]) is int
         and event["sender"]["id"]==174900658 and event["sender"]["login"]=="hvckfy"
         and event["ref"]==REF and event["before"]==PARENT and event["after"]==head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(git("rev-parse","HEAD").decode().strip()==head
         and git("rev-list","--parents","-n1","HEAD").decode().split()==[head,PARENT]
         and git("rev-parse",PARENT+"^{tree}").decode().strip()==PARENT_TREE
         and not git("status","--porcelain","--untracked-files=all","--ignored=matching"))
    before,after=tree(PARENT),tree(head)
    changed=set(PINS)|{SELF,WORKFLOW}
    added={"benchmarks/radix-http-research/decoder_tool.py"}
    need(len(before)==1073 and len(after)==1074
         and changed=={p for p in set(before)|set(after) if before.get(p)!=after.get(p)}
         and added==set(after)-set(before) and set(before)<=set(after)
         and all(p in after and after[p][0]=="100644" for p in changed))
    for path,sha in (UNCHANGED|PINS).items():
        file=ROOT/path
        st=file.lstat()
        need(stat.S_ISREG(st.st_mode) and not file.is_symlink() and 0<st.st_size<=1_000_000
             and after[path][0]=="100644")
        raw=file.read_bytes()
        need(len(raw)==st.st_size and hashlib.sha256(raw).hexdigest()==sha)
        need(hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()==after[path][1])
    print("Exact owner event and immutable decoder-only source roster verified",flush=True)

if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError):
        raise SystemExit("fixed decoder preflight source identity refused")
