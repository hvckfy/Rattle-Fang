#!/usr/bin/env python3
"""Verify the exact prior original static ZIP before the separate Phase A build."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import stat
import zipfile

ARTIFACT_ID=17929401096
RUN="51986648671"
RESEARCH="9647c068c8e49f7dc4bca321b38e032cf7f0b1cc"
BASE="a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE_TREE="f816f5654525a1aa260813c51e697e481501ec19"
HEAD="e35a74b0440085a6a91240d91de2cca16e7fef2e"
HEAD_TREE="c619c000deb131456a6e876e5e34b7937667107e"
ZIP={"bytes":3205208,"sha256":"fa9e112f6addad7817e0eb20f81af7e762e54d3434233c4d8b1035a94a206037"}
AGG={"bytes":5192,"sha256":"92770282282edc8a28c3f46713c63fcc4823a11f4edbdb9d3ffa15d20079d346"}
STATIC={"bytes":3302,"sha256":"afc3ce649a457f1b16681249ff1c034d8a9e5e01251af1e3b282583fe5eb3d27"}
IMAGES={
    "base":{"bytes":610608,"sha256":"3c5214738bd7a2ecbffde71742a924a47e8c60ca7e7a675b8e104a97af21feb8"},
    "head":{"bytes":610608,"sha256":"2cec2d65cf18395df5a147179659a962d276a13a292471438a8fa3ff2a349798"},
    "client":{"bytes":5964635,"sha256":"4c9f6e610153aca0b9a7fb866ed712f2285176ace3eb387c911fdbbb7bb8aa93"},
}
KINDS=["original","canonical","equivalent","order","refusal","restored"]
INVENTORY="f440f1ba62f485f98846882bdb38a63689e870ed6f1a2a481fced0ca7f546c91"

def need(ok):
    if not ok: raise ValueError("exact original static artifact evidence refused")

def record(raw):
    return {"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}

def read_regular(path,upper):
    info=path.lstat()
    need(stat.S_ISREG(info.st_mode) and not path.is_symlink() and 0<info.st_size<=upper)
    return path.read_bytes()

def unique(pairs):
    result={}
    for k,v in pairs:
        need(k not in result);result[k]=v
    return result

def decode(raw):
    return json.loads(raw,object_pairs_hook=unique)

def verify_prior(aggregate,static):
    ag,st=decode(aggregate),decode(static)
    need(record(aggregate)==AGG and record(static)==STATIC)
    for row in (ag,st):
        need(row["research_commit"]==RESEARCH and row["run_id"]==RUN and row["run_attempt"]=="1"
             and row["candidate"]==HEAD and row["candidate_tree"]==HEAD_TREE)
    need(ag["schema"]=="fang-553-exclusive-drop-aggregate-v1"
         and ag["status"]=="four-positive-two-causal-native-controls-replayed"
         and [r["kind"] for r in ag["rows"]]==KINDS
         and all(r["native_inventory_sha256"]==INVENTORY for r in ag["rows"])
         and ag["rows"][0]["head"]==BASE and ag["rows"][0]["tree"]==BASE_TREE
         and ag["rows"][1]["head"]==ag["rows"][-1]["head"]==HEAD
         and ag["rows"][1]["native_publication_sha256"]==ag["rows"][-1]["native_publication_sha256"]
         and all(ag["rows"][i]["status"]=="actual-causal-native-refusal" for i in (3,4)))
    need(st["schema"]=="fang-553-exclusive-drop-static-v1" and st["native_aggregate_sha256"]==record(aggregate)["sha256"]
         and st["status"]=="static-atomic-reduction-observed" and st["timed_samples"]==0 and st["server_executed"] is False
         and st["old_reference_exact_match"] is True and st["old_observed_lock_cmpxchg"] is True
         and st["static_memory_atomic_reduction"] is True)
    for label,revision,tree,size,insns,atoms in (("base",BASE,BASE_TREE,833,141,4),("head",HEAD,HEAD_TREE,547,91,0)):
        v=st["rows"][label]
        need(v["revision"]==revision and v["tree"]==tree and v["binary"]==IMAGES[label]
             and v["symbol"]=="fang::pool::completion::impl-Drop-for-Cell::drop"
             and v["symbol_bytes"]==v["decoded_bytes"]==size and v["instructions"]==insns
             and v["locked_memory_instructions"]==atoms and v["full_contiguous_file_backed_decode"] is True)
    return {"schema":"fang-553-phase-a-prior-gate-v1","artifact_id":ARTIFACT_ID,"run_id":RUN,
            "research_commit":RESEARCH,"original_zip":ZIP,"all_32_members_crc":True,
            "aggregate":AGG,"static":STATIC,"fresh_images_required":IMAGES,
            "prior_static_only":True,"no_timing_or_merge_claim":True}

def prepare(directory,output):
    need(directory.is_absolute() and directory.name=="phase-a-prior-zip" and directory.is_dir() and not directory.is_symlink())
    files=list(directory.iterdir())
    need(len(files)==1)
    raw=read_regular(files[0],ZIP["bytes"])
    need(record(raw)==ZIP)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=z.namelist()
        need(len(names)==len(set(names))==32 and z.testzip() is None)
        aggregate=z.read("drop-aggregate.json");static=z.read("static-receipt.json")
        receipt=verify_prior(aggregate,static)
        # Bind the actual prior physical verdict/publication images, but
        # never extract arbitrary paths or execute these old binaries.
        for label in ("base","head"):
            prefix="strict/owned-"+label+"/"
            v=z.read(prefix+"verdict.elf");p=z.read(prefix+"published.elf")
            need(v==p and record(v)==IMAGES[label] and v.startswith(b"\x7fELF"))
    need(output.is_dir() and not output.is_symlink())
    for name,data in (("drop-aggregate.json",aggregate),("prior-static-receipt.json",static),
                      ("prior-gate-verified.json",(json.dumps(receipt,sort_keys=True,indent=2)+"\n").encode())):
        with (output/name).open("xb") as file:file.write(data)

def replay(output):
    aggregate=read_regular(output/"drop-aggregate.json",AGG["bytes"])
    static=read_regular(output/"prior-static-receipt.json",STATIC["bytes"])
    actual=verify_prior(aggregate,static)
    raw=read_regular(output/"prior-gate-verified.json",1024*1024)
    need(raw==(json.dumps(actual,sort_keys=True,indent=2)+"\n").encode())
    return actual

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior-zip-dir",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    prepare(args.prior_zip_dir,args.output)

if __name__=="__main__":main()
