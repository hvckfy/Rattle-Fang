"""Prepare one exact private crossover diagnostic overlay commit inside hosted scratch only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("use python3 -I -B")
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import check

PREFIX="benchmarks/radix-research/"
REF="refs/heads/bench/189-winner-radix-crossover-v1.1"
BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
ORIGINAL_INDEXED="6c6e34dba1377d3ef3d4a42c5180b7da6284ffa1"
CANDIDATE="974daeb1ef7d3ab68ea3c85b6af1b844d3971cbe"
PARENT_TREES={BASE:"a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d",
              CANDIDATE:"d72dd47f7e6f7bf4cd2ccfb1d63e90fc1bc79121"}
ORIGINAL_INDEXED_TREE="099e584afe890884c1beea701fdf8fadaf1fe7a4"
OVERLAY_COPIES={
    "src/routing/dispatch_bench.rt":"dispatch_bench.rt",
    "tests/route_dispatch/primary.bzl":"primary.bzl",
    "tests/route_dispatch/check.py":"check.py",
    "tests/route_dispatch/test_check.py":"test_check.py",
}
FILES={".github/workflows/controlled-benchmark.yml",*(PREFIX+name for name in (
    "README.md","manifest.json","prepare.py","driver.py","test_driver.py","crossover.py","test_crossover.py","dispatch_bench.rt","primary.bzl","check.py","test_check.py"))}
HEX=re.compile(r"[0-9a-f]{40}\Z")


def require(ok, message):
    if not ok: raise ValueError(message)


def git(root,*args,env=None):
    return subprocess.check_output(["git","-C",str(root),"--no-replace-objects",*args],
                                   stderr=subprocess.PIPE,timeout=180,env=env)


def one(root,*args,env=None):
    return git(root,*args,env=env).decode("ascii").strip()


def clean(root):
    require(not git(root,"status","--porcelain=v1","--untracked-files=all","--ignored=matching","-z"),
            "private source checkout not completely pristine")


def blob(raw):
    return hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()


def write_new(path,raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    require(not path.exists() and not path.is_symlink(),"unexpected private overlay source path")
    with path.open("xb") as file:file.write(raw)


def prepare(root,temp):
    require(os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
            and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted" and os.environ["GITHUB_RUN_ATTEMPT"]=="1",
            "wrong exact owner-research branch/host")
    head=os.environ["GITHUB_SHA"]
    require(HEX.fullmatch(head) and one(root,"rev-parse","HEAD")==head
            and one(root,"rev-list","--parents","-n1","HEAD").split()==[head,CANDIDATE]
            and one(root,"rev-list","--parents","-n1",CANDIDATE).split()==[CANDIDATE,ORIGINAL_INDEXED]
            and one(root,"rev-list","--parents","-n1",ORIGINAL_INDEXED).split()==[ORIGINAL_INDEXED,BASE]
            and one(root,"rev-parse",ORIGINAL_INDEXED+"^{tree}")==ORIGINAL_INDEXED_TREE
            and all(one(root,"rev-parse",sha+"^{tree}")==tree for sha,tree in PARENT_TREES.items()),
            "detached original pair or owner research parent")
    require(one(root,"config","--get","remote.origin.url") in (
                "https://github.com/hvckfy/Rattle-Fang","https://github.com/hvckfy/Rattle-Fang.git"),"wrong research origin")
    clean(root)
    require(set(git(root,"diff","--name-only","-z",CANDIDATE,head).decode().split("\0")[:-1])==FILES
            and git(root,"diff","--name-only","-z",BASE,CANDIDATE)==b"src/routing.rt\0",
            "wrong exact research scope or original production factor")
    require(git(root,"diff","--name-only","-z",ORIGINAL_INDEXED,CANDIDATE)==b"src/routing.rt\0",
            "corrected candidate does not retain the exact test-only scope")
    before=git(root,"show",ORIGINAL_INDEXED+":src/routing.rt")
    after=git(root,"show",CANDIDATE+":src/routing.rt")
    old_line=b'    builder.enable_cors(Cors::new().allow_any_origin().unwrap().allow_method(b"GET").unwrap());'
    new_line=b'    builder.enable_cors(Cors::new().allow_any_origin().unwrap());'
    require(blob(before)=="eabf4027a47e6a53cc99ad6c3377f7fbf2291ab0" and blob(after)=="abc0d1e5d55cd8fc5aae655efdab7773d4622455"
            and before.count(old_line)==1 and after==before.replace(old_line,new_line,1),
            "corrected candidate changes more than duplicate default CORS test setup")
    require(temp==Path(os.environ["RUNNER_TEMP"])/"189-radix-crossover" and temp.is_absolute() and temp.is_dir()
            and not temp.is_symlink() and {p.name for p in temp.iterdir()}=={"output","arms","raw"}
            and all(p.is_dir() and not p.is_symlink() for p in temp.iterdir())
            and not any((temp/"arms").iterdir()) and not any((temp/"raw").iterdir()),
            "wrong exact fresh private research scratch")
    manifest=json.loads(check.read_limited(HERE/"manifest.json",1024*1024))
    require(manifest["protocol"]=="fang-189-radix-crossover-v1" and manifest["parents"]==PARENT_TREES
            and set(manifest["overlay_trees"])=={"indexed"} and set(manifest["overlay_files"])=={"indexed"}
            and set(manifest["copied_sha256"])==set(OVERLAY_COPIES.values()),"detached exact private manifest")
    for name,digest in manifest["copied_sha256"].items():
        require(check.sha(check.read_limited(HERE/name,1024*1024))==digest,"overlay fixture/checker source changed")
    result={"schema":"fang-189-radix-crossover-source-v1","research_commit":head,
            "research_tree":one(root,"rev-parse","HEAD^{tree}"),"run_id":os.environ["GITHUB_RUN_ID"],
            "attempt":os.environ["GITHUB_RUN_ATTEMPT"],"arms":{}}
    for label,parent in (("indexed",CANDIDATE),):
        arm=temp/"arms"/label/"revision"
        arm.parent.mkdir(mode=0o700)
        subprocess.run(["git","-C",str(root),"worktree","add","--detach",str(arm),parent],check=True,timeout=180)
        clean(arm)
        router=arm/"src/routing.rt"
        build=arm/"BUILD.bazel"
        old=check.read_limited(router,1024*1024)
        want="abc0d1e5d55cd8fc5aae655efdab7773d4622455"
        require(blob(old)==want and one(arm,"rev-parse",parent+":src/routing.rt")==want,
                "wrong original arm routing source")
        router.write_bytes(check.crossover_router(old))
        oldbuild=check.read_limited(build,1024*1024)
        require(blob(oldbuild)=="633c7ef3ad9679cbe6581a6ec5f1860be7526ff6","wrong unchanged root BUILD")
        first=oldbuild.index(b"\n")+1
        build.write_bytes(oldbuild[:first]+check.BUILD_LOAD.encode()+oldbuild[first:]+check.BUILD_APPEND.encode())
        for relative,name in OVERLAY_COPIES.items():
            write_new(arm/relative,check.read_limited(HERE/name,1024*1024))
        changed=sorted({"src/routing.rt","BUILD.bazel",*OVERLAY_COPIES})
        actual=[]
        for relative in changed:
            raw=check.read_limited(arm/relative,1024*1024)
            actual.append({"path":relative,"mode":"100644","bytes":len(raw),"blob":blob(raw),"sha256":check.sha(raw)})
        require(actual==manifest["overlay_files"][label],"private crossover overlay source bytes differ")
        subprocess.run(["git","-C",str(arm),"add","--",*changed],check=True,timeout=120)
        require(set(git(arm,"diff","--cached","--name-only","-z").decode().split("\0")[:-1])==set(changed),
                "wrong exact private staged overlay change")
        tree=one(arm,"write-tree")
        require(tree==manifest["overlay_trees"][label],"private overlay tree differs from presealed projection")
        # A detached commit exists only in this ephemeral job's Git
        # object database. No ref is created or pushed and neither
        # production commit is changed. The checker can bind all actual
        # tracked bytes to this exact private test-only commit.
        env={**os.environ,"GIT_AUTHOR_NAME":"Fang CI","GIT_AUTHOR_EMAIL":"ci@invalid",
             "GIT_COMMITTER_NAME":"Fang CI","GIT_COMMITTER_EMAIL":"ci@invalid",
             "GIT_AUTHOR_DATE":"2000-01-01T00:00:00+00:00","GIT_COMMITTER_DATE":"2000-01-01T00:00:00+00:00"}
        private_head=one(arm,"commit-tree",tree,"-p",parent,"-m","Private exact #189 crossover diagnostic overlay",env=env)
        require(HEX.fullmatch(private_head),"wrong local overlay object")
        subprocess.run(["git","-C",str(arm),"checkout","--detach",private_head],check=True,timeout=180)
        clean(arm)
        require(one(arm,"rev-list","--parents","-n1","HEAD").split()==[private_head,parent]
                and one(arm,"rev-parse","HEAD^{tree}")==tree,"detached local overlay identity")
        result["arms"][label]={"head":private_head,"tree":tree,"parent":parent,"parent_tree":PARENT_TREES[parent],
                               "original_routing_blob":want,"overlay_paths":changed}
    clean(root)
    write_new(temp/"output"/"prepared.json",check.json_bytes(result))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--temp",type=Path,required=True)
    args=parser.parse_args()
    prepare(args.root,args.temp)


if __name__=="__main__":
    main()
