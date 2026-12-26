#!/usr/bin/env python3
"""Verify the sole exact private #565 generator source overlay."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("use python3 -I -B")

ROOT=Path(__file__).resolve().parents[2]
PARENT="0b7e15ad2c64351f994526e9a3051b9cf7bf9e91"
TREE="9cf384507ecdcaae43a2983ed850a1ba03562982"
REF="refs/heads/bench/565-timerfd-pacer-qualification-v1.2"
SELF="benchmarks/completion-axum-research/verify_pacer_owner.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
PINS={
    "benchmarks/completion-axum-research/PACER-QUALIFICATION.md": "f1ca27287a685594a29ba6715877d35cd34ac42ea410a9c577c521fa673fe282",
    "benchmarks/completion-axum-research/pacer/main.go": "c10dc0e9c69f2a28bd012ed5f53eaa892b534b57e41fe9aaeda728ebfdbd6adf",
    "benchmarks/completion-axum-research/pacer/main_test.go": "3e28031713407b2a234128f3d5302aec55d289a357e26936eeb6034e119e92c4",
    "benchmarks/completion-axum-research/pacer_client.py": "be2fd22913603d0283c0862227e076719a0e136be4417fa881d3df28ea9ca037",
    "benchmarks/completion-axum-research/pacer_measure.py": "214ac4f3d17b01e4ee82e3af71c0069d7d7b25b0d3fc1f2281c2a2a16b684b08",
    "benchmarks/completion-axum-research/test_pacer_measure.py": "8558d114e0ed80a6fe7e6a960045bdae58fd13f4b6c47bec26718cd9acc52fd3"
}

def need(ok):
    if not ok: raise ValueError("fixed generator research source refused")
def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,timeout=30)
def main():
    head=git("rev-parse","HEAD").decode("ascii").strip()
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None
         and head==os.environ["GITHUB_SHA"] and os.environ["GITHUB_REF"]==REF
         and git("rev-list","--parents","-n1","HEAD").decode("ascii").split()==[head,PARENT]
         and git("rev-parse",PARENT+"^{tree}").decode("ascii").strip()==TREE
         and git("rev-parse","83b280238c14337cd93eb4be74496e44f9e00865^{tree}").decode("ascii").strip()=="05394a16ed575c312c56698cdbafb54121a4579d"
         and git("rev-list","--parents","-n1",PARENT).decode("ascii").split()==[PARENT,"83b280238c14337cd93eb4be74496e44f9e00865"])
    actual=git("diff","--name-status","--no-renames",PARENT,head).decode("utf-8").splitlines()
    expected=sorted(["A\t"+p for p in (*PINS,SELF)]+["M\t"+WORKFLOW])
    need(sorted(actual)==expected and git("status","--porcelain=v1","--untracked-files=all","--ignored=matching","-z")==b"")
    for p,digest in PINS.items():
        path=ROOT/p
        need(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=1024*1024
             and hashlib.sha256(path.read_bytes()).hexdigest()==digest
             and git("show",head+":"+p)==path.read_bytes())
    # All preexisting proof/stock/bench source bytes are retained by
    # exact parent tree and only the approved workflow file may differ.
    print("exact owner source overlay and immutable prior tree verified")

if __name__=="__main__":main()
