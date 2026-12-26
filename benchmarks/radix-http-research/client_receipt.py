#!/usr/bin/env python3
"""Bind exact derivative of verified 200us precision client and hosted tests."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
HERE=Path(__file__).resolve().parent
PINS={
    "client.go":"8da8302734bbb8a55105b055c7750f455c5c843c4277e671b3f6bce6a8f996b0",
    "client_test.go":"e3d21ad393740b8d8fe8aa3511b24f857193119337bee73968e62e11a08c7b4a",
    "../client/main.go":"c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "../client/main_test.go":"8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
}
def need(ok):
    if not ok: raise ValueError("fixed radix HTTP client evidence refused")
def read(path,cap=1024*1024):
    need(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=cap)
    return path.read_bytes()
def sha(raw):return hashlib.sha256(raw).hexdigest()
def identity(path):
    raw=read(path,128*1024*1024)
    need(raw.startswith(b"\x7fELF"))
    return {"sha256":sha(raw),"bytes":len(raw)}
def receipt(binary,test_log):
    need(all(sha(read(HERE/name))==expected for name,expected in PINS.items()))
    raw=read(test_log)
    need(re.fullmatch(rb"ok[ \t]+command-line-arguments[ \t]+[0-9]+(?:\.[0-9]+)?s\n",raw) is not None)
    go=subprocess.check_output(["go","env","GOVERSION"],text=True,timeout=10).strip()
    need(go=="go1.26.12")
    return {"schema":"radix-http-client-v1","method":"original-200us-precision-plus-fixed-radix-wire-profiles",
            "source_sha256":PINS,"go_version":go,"precision_window_ns":200000,
            "test_log_sha256":sha(raw),"go_test_exit":0,"binary":identity(binary)}
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--test-log",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    with args.output.open("x",encoding="utf-8") as file:
        json.dump(receipt(args.binary,args.test_log),file,sort_keys=True,indent=2);file.write("\n")
if __name__=="__main__":main()
