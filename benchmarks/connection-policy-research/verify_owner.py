"""Exact owner event, immutable Connection pair and complete source envelope."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[2]
BASE="44a05d44f40c29222fc4e12f43330af151babfae"
BASE_TREE="456f037e5a56e7f24012c2ed569e35e0861daadb"
CANDIDATE="fd7354c84b7c6fcbfd02c9ab92ecafb5dc5606d3"
CANDIDATE_TREE="a148caadf872f01877e2e2402d49756d0b7d28ef"
REF="refs/heads/bench/563-connection-policy-first-slice-v1"
FIXED={
    "benchmarks/run.py": "ab8165835d0fb6728afcf841d7543f06950cfadf6416186467cfdf8ec6ee09a9",
    "benchmarks/controlled.py": "af44f09ffce49a7abf891fd73f2897261f23d238c4667e18ef617135be1567bb",
    "benchmarks/client/main.go": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "benchmarks/client/main_test.go": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
    "benchmarks/gin/go.mod": "3e873982d4e351bf164cd2fd8ddab4753b85dc47c0724921356e2a1fd3350c69",
    "benchmarks/fang_server.rt": "b3a96773dd0af065751a2273eab461f79e4142a00e54fef1b13c2da11fc12d57",
    "benchmarks/BUILD.bazel": "c67559edb7d2032e842901574bec7a0df140e776003685865baa8b0562c640b6",
    "benchmarks/MODULE.bazel": "f6b2f2d50f3923a95adde32ac73b51c59d40c6bfaeedd44d07a5a3f5eef13f75",
    "benchmarks/.bazelversion": "ea5c03ac72d50565d704d4bb619237f8cdbd0f1f72f91c49762e66521e9a6126",
    "benchmarks/test_controlled.py": "fa9f2aca2d6b6821479682d097143bcc50112123b43b13855649db3afd49dab3",
    "benchmarks/test_run.py": "d8730ec4700041f5b6f02db33bd5529b478e5ecde58903b553886498cb57214c",
    "tests/readiness_identity/check_proofs.py": "98cb8102d54def7d1e282ad390ca575f85f34839fe5fc02a1756212730a71fe1",
    "tests/readiness_identity/shard_gate.py": "0331946dc6e401520d35137a16245aa6748eabc416e9977171fa962b86b94356",
    "tests/BUILD.bazel": "0eaf624f1c938bf39fa77820c570a7d813234f7df83e1177c90bb75dfafd17a4",
    "tests/exchange.rt": "df3cb280ac7455a9f45e37d43016d4fb1e8bc515deddcbf7cf6113962c3ec3cc",
    ".bazelversion": "ea5c03ac72d50565d704d4bb619237f8cdbd0f1f72f91c49762e66521e9a6126",
    "MODULE.bazel": "0ffdd46d59e0bfbeb82b38eb0b0ec1059897947fb73e4dfb86d3fca2e46b73c2",
    "BUILD.bazel": "816c10431e184f826e9df4d922aa4a100eabf24a6228e6bb177869799989bdc3",
    "src/lib.rt": "d069e0f1310f1a6a5fd248e16b2b69f5c2ff690f27234b12708fdb32ff5ebb1d",
    "src/protocol.rt": "55c1db82caf15bc781b6ea595b32bd0c12d9be044e4676231d15c3e5405ded1e"
}
RESEARCH={
    "benchmarks/connection-policy-research/README.md": "79fe4a306c1bb0fc0f3165b523ce8e5f0e2664b887b6cf9463c6549f60d703c6",
    "benchmarks/connection-policy-research/build-strict.sh": "d532fdb2d0e07c12dc9330baa97ab4cff859f8a46d2f13a53873f25026ec1f1f",
    "benchmarks/connection-policy-research/check_native.py": "50095c266fefc13225ae7a7ae1e2baca3e927cc9f66f6984a14386b197a6017a",
    "benchmarks/connection-policy-research/client.go": "b5aa7d9c4011bf47d4fcf02dbbd901dbc1eb38fac1e7eb21603f520b30c807f2",
    "benchmarks/connection-policy-research/client_test.go": "bc228773b045c0a9b45d3766e23fe2e4fa471fec177c6fa3e664b516e5a164be",
    "benchmarks/connection-policy-research/measure.py": "01e194f3bdb176d39dc11e44987482b35344400ee6ef3ed48e7eec2cf720a5e9",
    "benchmarks/connection-policy-research/native_gate.py": "c920109a46d00ce4d0b9eb61032195ccd5383411f8f0be18fe301ffd7eb1e42e",
    "benchmarks/connection-policy-research/profile_test.go": "ec161341c270358f88545d38c444032faa3a950e28d9f1e4117ad7a57a4834b7",
    "benchmarks/connection-policy-research/strict_build_inputs.py": "40cd9ac7478b1028647c9ae2f1fc9eded9551a98debf7b28406bdcb1aea78380",
    "benchmarks/connection-policy-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/connection-policy-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/connection-policy-research/test_measure.py": "3980c072fdbfc385e92875092ae567ae867f9b5ba667aaf1441ed49b9dbdc6b4",
    "benchmarks/connection-policy-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167"
}

def require(ok):
    if not ok: raise ValueError("exact Connection research owner/source provenance refused")
def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),"--no-replace-objects",*args],stderr=subprocess.PIPE,timeout=120)
def unique(items):
    result={}
    for k,v in items:
        require(k not in result)
        result[k]=v
    return result
def main():
    head=os.environ["GITHUB_SHA"]
    require(re.fullmatch(r"[a-f0-9]{40}",head) and head not in (BASE,CANDIDATE)
            and os.environ["GITHUB_ACTIONS"]=="true" and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
            and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang" and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
            and os.environ["GITHUB_ACTOR"]==os.environ["GITHUB_TRIGGERING_ACTOR"]=="hvckfy"
            and os.environ["GITHUB_ACTOR_ID"]=="174900658" and os.environ["GITHUB_EVENT_NAME"]=="push"
            and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
            and re.fullmatch(r"[1-9][0-9]*",os.environ["GITHUB_RUN_ID"])
            and os.environ["BASE"]==BASE and os.environ["BASE_TREE"]==BASE_TREE
            and os.environ["CANDIDATE"]==CANDIDATE and os.environ["CANDIDATE_TREE"]==CANDIDATE_TREE)
    event=json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes(),object_pairs_hook=unique)
    repo=event["repository"]
    require(type(repo["id"]) is int and repo["id"]==1503609059 and repo["full_name"]=="hvckfy/Rattle-Fang"
            and type(repo["owner"]["id"]) is int and repo["owner"]["id"]==174900658 and repo["private"] is False
            and type(event["sender"]["id"]) is int and event["sender"]["id"]==174900658 and event["sender"]["login"]=="hvckfy"
            and event["ref"]==REF and event["before"]==CANDIDATE and event["after"]==head
            and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    require(git("rev-parse","HEAD").decode().strip()==head
            and git("rev-list","--parents","-n1",head).decode().split()==[head,CANDIDATE]
            and git("rev-list","--parents","-n1",CANDIDATE).decode().split()==[CANDIDATE,BASE]
            and git("rev-parse",BASE+"^{tree}").decode().strip()==BASE_TREE
            and git("rev-parse",CANDIDATE+"^{tree}").decode().strip()==CANDIDATE_TREE
            and git("diff","--name-only",BASE,CANDIDATE)==b"src/lib.rt\nsrc/protocol.rt\n"
            and git("rev-parse",BASE+":src/lib.rt").decode().strip()=="f39d19d294bfa6554c7ccf068623deb933516871"
            and git("rev-parse",CANDIDATE+":src/lib.rt").decode().strip()=="3f56933db165b9a4e271cebcf812d7bbd9dbea21"
            and git("rev-parse",BASE+":src/protocol.rt").decode().strip()=="e4f2489897a58af20b0cb8ee1adb111cb3f2a8b0"
            and git("rev-parse",CANDIDATE+":src/protocol.rt").decode().strip()=="728680ccace29bd134a4500ca9296e3515e1d18c"
            and set(git("diff","--name-only",CANDIDATE,head).decode().splitlines())==
            set(RESEARCH)|{"benchmarks/connection-policy-research/verify_owner.py",".github/workflows/controlled-benchmark.yml"})
    require(git("config","--get","remote.origin.url").decode().strip() in
            ("https://github.com/hvckfy/Rattle-Fang","https://github.com/hvckfy/Rattle-Fang.git"))
    require(not git("status","--porcelain=v1","-z","--untracked-files=all","--ignored=matching"))
    require(sys.flags.isolated and sys.dont_write_bytecode)
    expected_paths=set(RESEARCH)|{"benchmarks/connection-policy-research/verify_owner.py",".github/workflows/controlled-benchmark.yml"}
    entries=git("ls-tree","-r","-z","--full-tree",head).split(b"\0")
    require(entries[-1]==b"" and len(entries[:-1])==1034)
    seen=set()
    for entry in entries[:-1]:
        meta,name=entry.split(b"\t",1)
        mode,kind,ident=meta.decode("ascii").split()
        path=name.decode("utf-8","strict")
        require(path not in seen and kind=="blob" and mode in ("100644","100755","120000")
                and re.fullmatch(r"[a-f0-9]{40}",ident))
        seen.add(path)
        if path in expected_paths: require(mode=="100644")
    require(expected_paths.issubset(seen))
    for name,value in (FIXED|RESEARCH).items():
        path=ROOT/name
        require(path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest()==value)
    record={"schema":"fang-563-source-v1","head":head,"head_tree":git("rev-parse","HEAD^{tree}").decode().strip(),
            "base":BASE,"base_tree":BASE_TREE,"candidate":CANDIDATE,"candidate_tree":CANDIDATE_TREE,
            "run_id":os.environ["GITHUB_RUN_ID"],"attempt":os.environ["GITHUB_RUN_ATTEMPT"],
            "fixed":FIXED,"research":RESEARCH,"fully_clean_source":True}
    out=Path(os.environ["RUNNER_TEMP"])/"563"/"output"/"source-receipt.json"
    with out.open("x",encoding="ascii") as file:
        json.dump(record,file,sort_keys=True,indent=2,ensure_ascii=True);file.write("\n")
    print("Exact owner push, candidate one-factor tree and sealed research inputs verified",flush=True)
if __name__=="__main__": main()
