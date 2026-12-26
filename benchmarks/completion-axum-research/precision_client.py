#!/usr/bin/env python3
"""Materialize only the fixed research precision wait, not a production client edit."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
OLD="\ttime.Sleep(time.Until(due))"
NEW="\t// Research-only precision pacing. The due time itself, its accounting\n\t// origin and all diagnostics remain unchanged. Sleep while farther\n\t// away, then use at most a 200 us monotonic final window.\n\tconst precisionWindow = 200 * time.Microsecond\n\tfor remaining := time.Until(due); remaining > precisionWindow; remaining = time.Until(due) {\n\t\ttime.Sleep(remaining - precisionWindow)\n\t}\n\tfor time.Until(due) > 0 {\n\t}"
ADD_TEST="\nfunc TestResearchPrecisionAwaitDoesNotSendEarlyOrMoveDue(t *testing.T) {\n\tplan := schedule{begin: time.Now().Add(2 * time.Millisecond), clients: 1, batch: 1, rate: 1000}\n\tfor request := 0; request < 4; request++ {\n\t\twant := plan.begin.Add(plan.due(0, request))\n\t\tdue, blocked, late := plan.await(0, request, want.Add(-time.Millisecond))\n\t\tif !due.Equal(want) || time.Now().Before(want) || blocked != 0 || late < 0 {\n\t\t\tt.Fatalf(\"precision await changed due/accounting: due %v want %v blocked %d late %d\", due, want, blocked, late)\n\t\t}\n\t}\n}\n"
PINS={
    "base_sha256": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "base_blob": "a0fc8c67dcab416418a1ce19943afc6daf92fc6c",
    "source_sha256": "163e4b301c704299ca6cb9088175ab509170f670ee500e7ff3c2b0c8fecdf88c",
    "source_blob": "65275ad8fd3e33aa64c08abfe50797aef6c13695",
    "test_base_sha256": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
    "test_sha256": "bc228773b045c0a9b45d3766e23fe2e4fa471fec177c6fa3e664b516e5a164be",
    "base_bytes": 17010,
    "source_bytes": 17399,
    "test_bytes": 15088
}

def need(ok):
    if not ok:
        raise ValueError("precision client source/evidence refused")

def sha(data):
    return hashlib.sha256(data).hexdigest()

def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()

def regular(path):
    need(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=1024*1024)
    return path.read_bytes()

def transform(source,test):
    need(sha(source)==PINS["base_sha256"] and blob(source)==PINS["base_blob"]
         and sha(test)==PINS["test_base_sha256"] and len(source)==PINS["base_bytes"])
    old,new=OLD.encode(),NEW.encode()
    need(source.count(old)==1)
    modified=source.replace(old,new)
    modified_test=test+ADD_TEST.encode()
    need(sha(modified)==PINS["source_sha256"] and blob(modified)==PINS["source_blob"]
         and sha(modified_test)==PINS["test_sha256"] and len(modified)==PINS["source_bytes"]
         and len(modified_test)==PINS["test_bytes"])
    return modified,modified_test

def prepare(directory):
    source=regular(HERE.parent/"client/main.go")
    test=regular(HERE.parent/"client/main_test.go")
    modified,modified_test=transform(source,test)
    directory.mkdir()
    (directory/"main.go").write_bytes(modified)
    (directory/"main_test.go").write_bytes(modified_test)

def bind(directory,binary,test_log,output):
    need(sha(regular(directory/"main.go"))==PINS["source_sha256"]
         and sha(regular(directory/"main_test.go"))==PINS["test_sha256"]
         and binary.is_file() and not binary.is_symlink() and binary.stat().st_size>0)
    with binary.open("rb") as file:
        binary_sha=hashlib.file_digest(file,"sha256").hexdigest()
    raw=regular(test_log)
    need(re.fullmatch(rb"ok[ \t]+command-line-arguments[ \t]+[0-9]+(?:\.[0-9]+)?s\n",raw) is not None)
    receipt={"schema":1,"method":"research-precision-200us","precision_window_ns":200000,
             "test_log_sha256":sha(raw),"go_test_exit":0,
             "source":PINS,"binary_sha256":binary_sha,"binary_bytes":binary.stat().st_size,
             "go_version":subprocess.check_output(["go","env","GOVERSION"],text=True).strip(),
             "due_order_and_accounting_unchanged":True}
    with output.open("x",encoding="utf-8") as file:
        json.dump(receipt,file,sort_keys=True,indent=2);file.write("\n")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    pre=sub.add_parser("prepare"); pre.add_argument("--directory",type=Path,required=True)
    post=sub.add_parser("bind");post.add_argument("--directory",type=Path,required=True)
    post.add_argument("--binary",type=Path,required=True);post.add_argument("--test-log",type=Path,required=True)
    post.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if args.command=="prepare": prepare(args.directory)
    else: bind(args.directory,args.binary,args.test_log,args.output)

if __name__=="__main__":
    main()
