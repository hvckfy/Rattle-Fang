"""Exact owner event, immutable JSON pair and complete source envelope."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
ROOT=Path(__file__).resolve().parents[2]
BASE="44a05d44f40c29222fc4e12f43330af151babfae"
BASE_TREE="456f037e5a56e7f24012c2ed569e35e0861daadb"
CANDIDATE="05a936a025e77bb14fdfe39027c7aa78663a1d33"
CANDIDATE_TREE="4c7089be25e4a12170a040dd0decea7f20d8e365"
REF="refs/heads/bench/564-json-validation-64k-confirmation-v1.1"
PRIOR="dfde0807740e14131665321836e8987fc9ce2f9c"
PRIOR_TREE="ff329baee07531848624c8dec4e4e61e861b0df4"
ORIGINAL_RESEARCH="9c2cb0a56c208e0b2d50f82cc09a175bcde9890d"
ORIGINAL_RESEARCH_TREE="67cd8bb783a320941a59220cbb4d56399a59189b"
CONFIRMATION_DELTA={"benchmarks/json-validation-research/README.md",
                    "benchmarks/json-validation-research/measure.py",
                    "benchmarks/json-validation-research/test_measure.py",
                    "benchmarks/json-validation-research/verify_owner.py",
                    ".github/workflows/controlled-benchmark.yml"}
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
    "benchmarks/json-validation-research/README.md": "ef3d6da3dac825152eacdb2cf79814cf2f9427c28050c7e28026d8df774ff7d6",
    "benchmarks/json-validation-research/build-strict.sh": "7e74b6e7ef13f8ac38568821f5baf9c2a7634e52e0e0e5d590502f114e7e45df",
    "benchmarks/json-validation-research/check_native.py": "5e2edc2cce453d397637686137aca998a44f1c19922aae84d3ab006cf15a2dd8",
    "benchmarks/json-validation-research/client.go": "78e5a7e3e414dd04e59e490cc76ea3bde547fbc4f7bfe11f105d70c32e70d07c",
    "benchmarks/json-validation-research/client_test.go": "bc228773b045c0a9b45d3766e23fe2e4fa471fec177c6fa3e664b516e5a164be",
    "benchmarks/json-validation-research/measure.py": "fde1b4a63856b07f3ae8401d99c2547a5660a68b20a432284b1d6f1dbc4d7290",
    "benchmarks/json-validation-research/native_gate.py": "df1854ccf74e1e3b574b11b961c0ca2ab954dc624459ac0dde8eec884dc7edfc",
    "benchmarks/json-validation-research/profile_test.go": "c1434878e8ca114c2bfd269d46cc911cd2bd53164c75fada5e60a8201f8f69d0",
    "benchmarks/json-validation-research/strict_build_inputs.py": "54136b2970b7048d2723cd043df7ec1131fd4bc6ce8ea809a2446942293593ce",
    "benchmarks/json-validation-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/json-validation-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/json-validation-research/test_measure.py": "ca3b3e18d65fdec5c3e334d3a3149f26ccc2c5351a340e7bc0af50fb3ec85ba1",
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
    require(re.fullmatch(r"[a-f0-9]{40}",head) and head not in (BASE,CANDIDATE,PRIOR,ORIGINAL_RESEARCH)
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
            and event["ref"]==REF and event["before"]==PRIOR and event["after"]==head
            and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    require(git("rev-parse","HEAD").decode().strip()==head
            and git("rev-list","--parents","-n1",head).decode().split()==[head,PRIOR]
            and git("rev-list","--parents","-n1",PRIOR).decode().split()==[PRIOR,ORIGINAL_RESEARCH]
            and git("rev-list","--parents","-n1",ORIGINAL_RESEARCH).decode().split()==[ORIGINAL_RESEARCH,CANDIDATE]
            and git("rev-parse",PRIOR+"^{tree}").decode().strip()==PRIOR_TREE
            and git("rev-parse",ORIGINAL_RESEARCH+"^{tree}").decode().strip()==ORIGINAL_RESEARCH_TREE
            and set(git("diff","--name-only",ORIGINAL_RESEARCH,PRIOR).decode().splitlines())==CONFIRMATION_DELTA
            and set(git("diff","--name-only",PRIOR,head).decode().splitlines())==CONFIRMATION_DELTA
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
    print("Exact owner push, both immutable refused research ancestries, candidate one-factor tree and sealed isolation control inputs verified",flush=True)
if __name__=="__main__": main()
