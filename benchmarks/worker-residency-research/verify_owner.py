#!/usr/bin/env python3
"""Verify the exact direct child and owner push before any hosted research."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
TREE="a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d"
REF="refs/heads/bench/231-worker-fixed-rate-v2"
SELF="benchmarks/worker-residency-research/verify_owner.py"
WORKFLOW=".github/workflows/controlled-benchmark.yml"
FIXED={
    ".bazelversion": "3b74042132a683b3543766b643b14c4e8ad6d698",
    "BUILD.bazel": "633c7ef3ad9679cbe6581a6ec5f1860be7526ff6",
    "MODULE.bazel": "d0bf398fec93f8ad27c0f5162b434bf5d50a9843",
    "benchmarks/.bazelversion": "3b74042132a683b3543766b643b14c4e8ad6d698",
    "benchmarks/BUILD.bazel": "f9ae65e6bcf0353ff5c42d2381e49fd4dea24fd2",
    "benchmarks/MODULE.bazel": "1d0484c8ee2a3009ac2f9aba223a2d8abb50079d",
    "benchmarks/fang_server.rt": "800f17476cc7b5805b95e18b5aad61d8d134328a",
    "benchmarks/client/main.go": "a0fc8c67dcab416418a1ce19943afc6daf92fc6c",
    "benchmarks/client/main_test.go": "7366d6b01ea8ca3e220852a42bab07fa26384c6a",
    "benchmarks/gin/go.mod": "5a308a048582a2d8c27452001db0b8bfbd0ccbbb",
    "benchmarks/run.py": "156c5a362936317ed1978cd1b2038c8854197ded",
    "benchmarks/rss_diagnostic.py": "b7328e9c055fb937104137760ca7c00bb7c79c7b",
    "src/pool.rt": "34146d54ebeffa32bc2b846a1a913490eb0e7327",
    "src/server.rt": "dde619ce7d9f873cf16f6241926d6698ca6f42c6",
    "src/lib.rt": "f39d19d294bfa6554c7ccf068623deb933516871",
    "src/readiness.rt": "93c00ab2fe9419a1ff935a991f1cbfeb0e601aed",
    "src/pool/extra_budget.rt": "f6c4561b5cb63f2a5ace9df099894e6b6ac587b5",
    "tests/readiness_identity/check_proofs.py": "debda369a314cd0e1e587ef4cc16c22392c4c09e",
    "tests/readiness_identity/shard_gate.py": "0acdfb3d87193b50b98941440ccdf9f9245b5b9a",
    "tests/exchange.rt": "3884daf1273ca4f2a64a7fbe8d511afbf679d19a"
}
ADDED={
    "benchmarks/worker-residency-research/residency_server.rt": "81031903cb239edaad091d25879fbd2ea51c63c6e1f83f81e6a2398e6759ab43",
    "benchmarks/worker-residency-research/strict_build_inputs.py": "3ba0ed2993cbc8331f84aea7d3fcde427e0d0f443aeb99f02555bdb91a7ef526",
    "benchmarks/worker-residency-research/native_gate.py": "8c9d41e2904652ff10b02153f87c89ba9f2ab253eead2bbf342c36db0e67db17",
    "benchmarks/worker-residency-research/check_native.py": "4e7173f84dd97827ce5aac2999fd52ec8a5799a59aa2f2b05b28b72dde7fc1dd",
    "benchmarks/worker-residency-research/strict_graph.py": "e360dc34b1c7e6325d984ff74d6d525136718ee53accc8431d54d792c00d7576",
    "benchmarks/worker-residency-research/strict_logic_inventory.json": "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020",
    "benchmarks/worker-residency-research/test_strict_build_inputs.py": "c4632846c0e06f72d7d3c1ebc2ce1b6bd14860d79d64e663d9deeb9485e3e167",
    "benchmarks/worker-residency-research/exchange_proof.py": "9e35aaee1492c12ee32857087f18b9baa870f3f28b4e2bef9b280afeddf1fe8a",
    "benchmarks/worker-residency-research/build-strict.sh": "0f6bce71c15265956f079339d6177f72b5f3cf10c464c6a8134162ce777a87ea",
    "benchmarks/worker-residency-research/observe.py": "57462de91d9b7fe0269d1d1f47842af28c1415599480422fcd51ebd75cadd41d",
    "benchmarks/worker-residency-research/host.py": "a1522670ec1213fe132355014b9e567fb2207344137956db04f175bfe904784c",
    "benchmarks/worker-residency-research/measure.py": "71d82adf7f45a1158e04077e8edb608c47c45976d4583a401b31ceabfddaae06",
    "benchmarks/worker-residency-research/test_residency.py": "7d723c9afca186fd9274cdbb23c9d12d6de05dd65dc5586ae441d2fa566de469",
    "benchmarks/worker-residency-research/README.md": "7f622fc775adc43a65b02a4d1d627273a1b45b6c88ffe97626eeb984281b2adb",
    "benchmarks/worker-residency-research/idle_measure.py": "65d9a5f7e3bd2d767f5511a4a7e6d32c242962e88a1efa57c03cb9be6e441480",
    "benchmarks/worker-residency-research/test_idle_measure.py": "0372d5aa60fd0789e7ece567d96cf7464744ffc7ddf428683cfced88e0d0bc4d",
    "benchmarks/worker-residency-research/idle-row.sh": "47f4b372146d4152bfaa00813b34ddfa5206acebee2f3382baafae373d737b26",
    "benchmarks/worker-residency-research/active_measure.py": "21093cf1e7bac11b1acf498a4141f98bbb1ca673e901f12418774faa6f113b1f",
    "benchmarks/worker-residency-research/test_active_measure.py": "301c4d7d067562773254ab4e0daffb9416d3d17362cddef0ab086d60c9033614",
    "benchmarks/worker-residency-research/active-row.sh": "2eeb6e025d534de7afaa1b6426c7fa49cfd78e4e23f01961004f5558c3984299",
    "benchmarks/worker-residency-research/fixed_client.go": "a27c2ff88c6653bf30731a79953ff13fdfdfebe29174f167b1e5953d1de1c243",
    "benchmarks/worker-residency-research/fixed_client_test.go": "3de4408085fa2f4bf871033f69abe4b1896b13bcb4719e7144e9dde8770af33b",
    "benchmarks/worker-residency-research/fixed_client_phase.py": "099d73462a5c809f3bb61d133dcf6d49ebb6c08991221bbd5024d90c8d6e9069",
    "benchmarks/worker-residency-research/fixed_measure.py": "2b5904b8c4de03b849bccafb4f28e939fb3d9eba9a9c33b2a1ea3325763a6d2a",
    "benchmarks/worker-residency-research/test_fixed_measure.py": "bfd6c540bf8052571b0fdc7bc4c0d303beb543fe018bbafd34d23b4f8d358b85",
    "benchmarks/worker-residency-research/fixed-row.sh": "62a98a34cd851a3d2f1518bdef0389d64a3f286bef0174bc3d2a993a9a13e72d",
    "benchmarks/worker-residency-research/FIXED-RATE.md": "a038bb228b79890e9264da6c3d9d1b6807c51704d3cb67701d7d7022206516cd"
}

def need(ok):
    if not ok:raise ValueError("exact worker residency owner/source preflight refused")

def unique(pairs):
    result={}
    for key,value in pairs:
        need(key not in result)
        result[key]=value
    return result

def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),"--no-replace-objects",*args],
                                   stderr=subprocess.PIPE,timeout=60).decode("utf-8","strict").strip()

def blob(raw):
    return hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()

def main():
    head=os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None and head!=BASE
         and os.environ["GITHUB_ACTIONS"]=="true" and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and os.environ["RUNNER_OS"]=="Linux" and os.environ["RUNNER_ARCH"]=="X64"
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang" and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["GITHUB_ACTOR"]==os.environ["GITHUB_TRIGGERING_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658" and os.environ["GITHUB_EVENT_NAME"]=="push"
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and re.fullmatch(r"[1-9][0-9]*",os.environ["GITHUB_RUN_ID"])
         and os.environ["BASE"]==BASE and os.environ["BASE_TREE"]==TREE)
    with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as file:
        raw=file.read(1_000_001)
    need(0<len(raw)<=1_000_000)
    event=json.loads(raw,object_pairs_hook=unique)
    repo=event["repository"]
    need(type(repo["id"]) is int and repo["id"]==1503609059 and repo["full_name"]=="hvckfy/Rattle-Fang"
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"]==174900658 and repo["private"] is False
         and type(event["sender"]["id"]) is int and event["sender"]["id"]==174900658
         and event["sender"]["login"]=="hvckfy" and event["ref"]==REF and event["before"]==BASE
         and event["after"]==head and event["created"] is False and event["deleted"] is False and event["forced"] is False)
    need(git("rev-parse","HEAD")==head and git("rev-list","--parents","-n1","HEAD").split()==[head,BASE]
         and git("rev-parse",BASE+"^{tree}")==TREE)
    changes=git("diff","--name-status","--no-renames",BASE,head).splitlines()
    expected={f"A\t{path}" for path in set(ADDED)|{SELF}}|{f"M\t{WORKFLOW}"}
    need(len(changes)==len(expected) and set(changes)==expected)
    need(set(ADDED).isdisjoint(FIXED))
    for path,expected_blob in FIXED.items():
        p=ROOT/path
        need(p.is_file() and not p.is_symlink() and 0<p.stat().st_size<=1_000_000
             and blob(p.read_bytes())==expected_blob
             and git("ls-tree","HEAD","--",path).split()[:3]==["100644","blob",expected_blob])
    for path,expected_sha in ADDED.items():
        p=ROOT/path
        need(p.is_file() and not p.is_symlink() and 0<p.stat().st_size<=1_000_000
             and hashlib.sha256(p.read_bytes()).hexdigest()==expected_sha
             and git("ls-tree","HEAD","--",path).split()[:2]==["100644","blob"])
    for path in (SELF,WORKFLOW):
        p=ROOT/path
        need(p.is_file() and not p.is_symlink() and git("ls-tree","HEAD","--",path).split()[:2]==["100644","blob"])
    need(not git("status","--porcelain","--untracked-files=all","--ignored=matching"))
    print("Exact owner push, immutable original runtime and fixed research source verified",flush=True)

if __name__=="__main__":main()
