#!/usr/bin/env python3
"""Materialize and bind the exact common private #565 generator source."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

HERE=Path(__file__).resolve().parent
MODES=("spin200","timerfd-release-paced-single-writer")
SOURCE_PINS={
    "main.go": {
        "bytes": 46957,
        "sha256": "65764f8e7232e446a957d3dc269835073909ca85e010e95527aacfa99589adf0",
        "blob": "faf53bb2b35f6a5c9a3de1038401cb8839a4e610"
    },
    "main_test.go": {
        "bytes": 40620,
        "sha256": "36c8a8fe72a3fb8a94e6a3df429aa98da14fe3d8872e0b4044e67e4433776b26",
        "blob": "4cbe59c2a7cc3e9f646f9f09e4392a1f5f0b7501"
    }
}
BASE_PINS={
    "main.go": {
        "bytes": 17010,
        "sha256": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
        "blob": "a0fc8c67dcab416418a1ce19943afc6daf92fc6c"
    },
    "main_test.go": {
        "bytes": 14547,
        "sha256": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
        "blob": "7366d6b01ea8ca3e220852a42bab07fa26384c6a"
    }
}
OLD_PRECISION_BINARY={"bytes":5964635,"sha256":"4c9f6e610153aca0b9a7fb866ed712f2285176ace3eb387c911fdbbb7bb8aa93"}
BUILD_ENV={"GOOS":"linux","GOARCH":"amd64","GOAMD64":"v1","CGO_ENABLED":"0","GOTOOLCHAIN":"local"}
def need(ok):
    if not ok: raise ValueError("fixed pacer source/image receipt refused")

def regular(path, cap=32*1024*1024, empty=False):
    need(path.is_file() and not path.is_symlink())
    size=path.stat().st_size
    need(type(size) is int and (size>0 or empty) and size<=cap)
    raw=path.read_bytes()
    need(len(raw)==size)
    return raw

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def source_id(raw):
    return {"bytes":len(raw),"sha256":digest(raw),
            "blob":hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()}

def binary_id(path):
    raw=regular(path)
    need(raw.startswith(b"\x7fELF"))
    return {"bytes":len(raw),"sha256":digest(raw)}

def source_bytes():
    old={n:regular(HERE.parent/"client"/n,1024*1024) for n in BASE_PINS}
    private={n:regular(HERE/"pacer"/n,1024*1024) for n in SOURCE_PINS}
    need({n:source_id(v) for n,v in old.items()}==BASE_PINS
         and {n:source_id(v) for n,v in private.items()}==SOURCE_PINS
         and private["main_test.go"].startswith(old["main_test.go"]))
    return private

def prepare(directory):
    source=source_bytes()
    directory.mkdir()
    for name,raw in source.items():
        with (directory/name).open("xb") as out: out.write(raw)

def exact_json(raw):
    def pairs(items):
        result={}
        for k,v in items:
            need(k not in result)
            result[k]=v
        return result
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite JSON")))

def test_log(path):
    raw=regular(path,1024*1024)
    need(re.fullmatch(rb"ok[ \t]+command-line-arguments[ \t]+[0-9]+(?:\.[0-9]+)?s\n",raw) is not None)
    return digest(raw)

def mode_binary_name(method):
    need(method in MODES)
    return "pacer-"+method

def check_actual_mode(binary,method):
    command=[str(binary.resolve()),"--research-pacing-identity"]
    result=subprocess.run(command,env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","TZ":"UTC"},
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=5,check=True)
    need(result.stderr==b"" and len(result.stdout)<=4096
         and exact_json(result.stdout)=={"method":method,"scope":"565-generator-research-only"})
    return digest(result.stdout)

def bind(directory,bin_dir,output):
    need(all(os.environ.get(k)==v for k,v in BUILD_ENV.items())
         and subprocess.check_output(["go","env","GOVERSION"],text=True,timeout=5).strip()=="go1.26.12")
    private=source_bytes()
    need(all(regular(directory/n,1024*1024)==raw for n,raw in private.items())
         and binary_id(bin_dir/"client")==OLD_PRECISION_BINARY)
    modes={}
    for method in MODES:
        binary=bin_dir/mode_binary_name(method)
        modes[method]={"binary":binary_id(binary),"identity_stdout_sha256":check_actual_mode(binary,method),
                       "test_log_sha256":test_log(output/(method+"-tests.log")),"test_exit":0,
                       "ldflags":"-X main.researchPacer="+method}
    need(len({x["binary"]["sha256"] for x in modes.values()})==2
         and all(not (bin_dir/mode_binary_name(m)).samefile(bin_dir/"client") for m in MODES)
         and not (bin_dir/mode_binary_name(MODES[0])).samefile(bin_dir/mode_binary_name(MODES[1])))
    retained=output/"pacer-materialized"
    retained.mkdir()
    for name,value in private.items():
        with (retained/name).open("xb") as f:f.write(value)
    for method in MODES:
        path=bin_dir/mode_binary_name(method)
        with (retained/mode_binary_name(method)).open("xb") as f:f.write(regular(path))
        (retained/mode_binary_name(method)).chmod(0o755)
        need(binary_id(retained/mode_binary_name(method))==modes[method]["binary"])
    obj={"schema":"565-pacing-source-v1","source":SOURCE_PINS,"base":BASE_PINS,
         "go_version":"go1.26.12","build_env":BUILD_ENV,"original_precision_binary":OLD_PRECISION_BINARY,
         "modes":modes,"scope":"common instrumented bridge source; no original-binary equivalence claim"}
    with (output/"pacer-source.json").open("x",encoding="utf-8") as out:
        json.dump(obj,out,sort_keys=True,indent=2);out.write("\n")

def verify(receipt,bin_dir,output):
    obj=exact_json(regular(receipt,1024*1024))
    need(set(obj)=={"schema","source","base","go_version","build_env","original_precision_binary","modes","scope"}
         and obj["schema"]=="565-pacing-source-v1" and obj["source"]==SOURCE_PINS and obj["base"]==BASE_PINS
         and obj["go_version"]=="go1.26.12" and obj["build_env"]==BUILD_ENV
         and obj["original_precision_binary"]==OLD_PRECISION_BINARY
         and binary_id(bin_dir/"client")==OLD_PRECISION_BINARY and set(obj["modes"])==set(MODES)
         and obj["scope"]=="common instrumented bridge source; no original-binary equivalence claim")
    source=source_bytes()
    retained=output/"pacer-materialized"
    need(retained.is_dir() and not retained.is_symlink()
         and set(x.name for x in retained.iterdir())==set(SOURCE_PINS)|{mode_binary_name(m) for m in MODES}
         and all(regular(retained/name,1024*1024)==value for name,value in source.items()))
    for method in MODES:
        row=obj["modes"][method]
        need(set(row)=={"binary","identity_stdout_sha256","test_log_sha256","test_exit","ldflags"}
             and row["binary"]==binary_id(bin_dir/mode_binary_name(method))==binary_id(retained/mode_binary_name(method))
             and not (bin_dir/mode_binary_name(method)).samefile(retained/mode_binary_name(method))
             and row["test_log_sha256"]==test_log(output/(method+"-tests.log"))
             and type(row["test_exit"]) is int and row["test_exit"]==0 and row["ldflags"]=="-X main.researchPacer="+method
             and row["identity_stdout_sha256"]==check_actual_mode(bin_dir/mode_binary_name(method),method))
    need(len({x["binary"]["sha256"] for x in obj["modes"].values()})==2)
    return obj

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    pre=sub.add_parser("prepare");pre.add_argument("--directory",type=Path,required=True)
    post=sub.add_parser("bind");post.add_argument("--directory",type=Path,required=True)
    post.add_argument("--bin-dir",type=Path,required=True);post.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if args.command=="prepare":prepare(args.directory)
    else:bind(args.directory,args.bin_dir,args.output)

if __name__=="__main__":main()
