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
REF="refs/heads/bench/565-single-writer-admission-v1.1"
SELF="benchmarks/completion-axum-research/verify_pacer_owner.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
PINS={
    "benchmarks/completion-axum-research/PACER-QUALIFICATION.md": "5a1080f2b7f3da871791dbd1164a91faf4a25ea9383c5a80c46b18476fd600e0",
    "benchmarks/completion-axum-research/pacer/main.go": "65764f8e7232e446a957d3dc269835073909ca85e010e95527aacfa99589adf0",
    "benchmarks/completion-axum-research/pacer/main_test.go": "36c8a8fe72a3fb8a94e6a3df429aa98da14fe3d8872e0b4044e67e4433776b26",
    "benchmarks/completion-axum-research/pacer_client.py": "b25d24c28cce3c7031c6590861c9dc6da258f235986932fd816b748e9d68ebb6",
    "benchmarks/completion-axum-research/pacer_measure.py": "e46596d5e3588d9610bd3af3908ed97446d714960f2b189d62b9ff4767da1d99",
    "benchmarks/completion-axum-research/test_pacer_measure.py": "5f34c9ba340dbafd1f75061f463e37752a28a035f53b441003e0115b9efeed0f"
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
