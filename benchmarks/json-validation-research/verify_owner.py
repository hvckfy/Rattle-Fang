"""Exact owner event, immutable JSON pair and complete source envelope."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
ROOT=Path(__file__).resolve().parents[2]
BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
BASE_TREE="a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d"
CANDIDATE="000e7ba94eb8f34b2d202693c402201e05a1d8fb"
CANDIDATE_TREE="d94210ebb39613a18c1a442a36a0ed077145cc18"
REF="refs/heads/bench/564-json-validation-current-base-controls-v1"
FIXED={
    "benchmarks/run.py": "ab8165835d0fb6728afcf841d7543f06950cfadf6416186467cfdf8ec6ee09a9",
    "benchmarks/client/main.go": "c9b34617feb8f416fbfed987595b88cfc85864250fb003a9602f8f80485236f9",
    "benchmarks/client/main_test.go": "8cc42e37dcaec8cf041d6feae6ee230d337e19adbda07ccc86942e84a7623f5d",
    "benchmarks/fang_server.rt": "b3a96773dd0af065751a2273eab461f79e4142a00e54fef1b13c2da11fc12d57",
    "benchmarks/json-codec/prepare_client.py": "16c19ea98f4b2eb0f3bc90c3491ce177c3075fe091fe1df245ab6f207fba9218",
    "benchmarks/json-codec/default.rt": "b10fe0f7c7b963d11c4620bf40b1ff2ca90eb76531a740723ef6bd4cb8e857fc",
    "tests/readiness_identity/check_proofs.py": "98cb8102d54def7d1e282ad390ca575f85f34839fe5fc02a1756212730a71fe1",
    "tests/readiness_identity/shard_gate.py": "0331946dc6e401520d35137a16245aa6748eabc416e9977171fa962b86b94356",
    "BUILD.bazel": "816c10431e184f826e9df4d922aa4a100eabf24a6228e6bb177869799989bdc3"
}
RESEARCH={
    "benchmarks/json-validation-research/README.md": "5beaaaaec7ac130f492d2db93b7814566f0183784af9fadca7a832dd50921b19",
    "benchmarks/json-validation-research/build-strict.sh": "7e74b6e7ef13f8ac38568821f5baf9c2a7634e52e0e0e5d590502f114e7e45df",
    "benchmarks/json-validation-research/check_native.py": "ee65cf248578cab6db91ac9208dfcb4369af9754e339e510ec513b22d2c876c4",
    "benchmarks/json-validation-research/client.go": "78e5a7e3e414dd04e59e490cc76ea3bde547fbc4f7bfe11f105d70c32e70d07c",
    "benchmarks/json-validation-research/client_test.go": "bc228773b045c0a9b45d3766e23fe2e4fa471fec177c6fa3e664b516e5a164be",
    "benchmarks/json-validation-research/exchange_proof.py": "8e35f65768763cccdf1eddb335f3bd2011357129d97507bfdaa3edc3bbc63bd0",
    "benchmarks/json-validation-research/measure.py": "25673adc843952f86e5c7700caf69654ba4fdf1c3daedf17e8d3623b9de5394b",
    "benchmarks/json-validation-research/native_gate.py": "26550903b700cfdeaa191b1534168b085e73c7fa661fe1e15a044a8c82d1deb3",
    "benchmarks/json-validation-research/profile_test.go": "c1434878e8ca114c2bfd269d46cc911cd2bd53164c75fada5e60a8201f8f69d0",
    "benchmarks/json-validation-research/strict_build_inputs.py": "54136b2970b7048d2723cd043df7ec1131fd4bc6ce8ea809a2446942293593ce",
    "benchmarks/json-validation-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/json-validation-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/json-validation-research/test_measure.py": "eedfaae66506122e992b828bf2d23f6cf9d59cc4b4cfe6a89332cb30f57611e9",
    "benchmarks/json-validation-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167",
    "benchmarks/json-validation-research/validation_server.rt": "d523899ed6580eff2f3d7befa5fe586e43b95dc6666ae97a0b58a571900d5ace"
}
def require(ok):
    if not ok: raise ValueError("exact JSON research owner/source provenance refused")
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
            and os.environ.get("FANG_CONTROL_GROUP") in ("short","ordinary")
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
            and git("diff","--name-only",BASE,CANDIDATE)==b"src/json.rt\n"
            and git("rev-parse",BASE+":src/json.rt").decode().strip()=="4ead536f5b4b574c98e5d0ed2ae9ad4535c5bf16"
            and git("rev-parse",CANDIDATE+":src/json.rt").decode().strip()=="7d226060dffb75775ca61c4a1629155c748e0d58"
            and set(git("diff","--name-only",CANDIDATE,head).decode().splitlines())==
            set(RESEARCH)|{"benchmarks/json-validation-research/verify_owner.py",".github/workflows/controlled-benchmark.yml"})
    require(not git("status","--porcelain=v1","-z","--untracked-files=all","--ignored=matching"))
    for name,value in (FIXED|RESEARCH).items():
        path=ROOT/name
        require(path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest()==value)
    print("Exact owner push, direct candidate ancestry, one-factor current-base tree and sealed isolated control inputs verified",flush=True)
if __name__=="__main__": main()
