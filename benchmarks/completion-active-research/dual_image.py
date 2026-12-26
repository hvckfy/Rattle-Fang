#!/usr/bin/env python3
"""Materialize exact local-only witness source from canonical hook-free P."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
BASE = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE_TREE = "f816f5654525a1aa260813c51e697e481501ec19"
V1 = "c51722d36006c93bfb21f270c22fe8612fdcbdb8"
V1_TREE = "a491f0ec87729f261146cc47556de03267171556"
V2 = "d2dd4c8443c7eadf559f0ba333c0347fb4b35db6"
V2_TREE = "3a6107035049034068b38307a2596a26b7ce15a0"
V3 = "d5c1ddb13abfe82544e6cc8a8f81ae0ee14e57c3"
V3_TREE = "beb8e6c689dc6b6952364c984cabf88bfd717794"
OLD_P = "472d2bb4530aa234f3e7b4ebf29c7fdeee27f9a6"
OLD_P_TREE = "090dd70fea3a3f2be55a3eb7b294ab48029421f0"
P = "12e7f83b621eaa5bccd5e30c5bde82bd745347e0"
P_TREE = "b0f4f41027ce110b49c0ca6efbc6021d044500be"
I = "e8d83a39faf1dd9c803469c272e6a539f1b047f9"
I_TREE = "3a32f125abf136a0aeb16406257643ce135688c8"
REF = "refs/heads/bench/553-active-notified-dual-image-v5.3"
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
PROJECTION = "c310b856855fb44e64a9da5f8a5b8187ff4303cc5ff3d1e5dc644524bd9dc1bb"
MUTANTS = "a69672c9c7a805a27a938637827816f566cf135c795614e0bf63445c8e3f09b8"
IDENT = {"GIT_AUTHOR_NAME": "Fang research", "GIT_AUTHOR_EMAIL": "research@example.invalid",
         "GIT_COMMITTER_NAME": "Fang research", "GIT_COMMITTER_EMAIL": "research@example.invalid",
         "GIT_AUTHOR_DATE": "2026-12-26T00:00:00+00:00", "GIT_COMMITTER_DATE": "2026-12-26T00:00:00+00:00"}
PROFILES = {
    "canonical": {"head": P, "base": BASE, "tree": P_TREE, "count": 317,
                  "inventory": "fd4ff51d8637e65c5f294893a0a480015e9bdc1786d7a9e3034028df54a0b0a9"},
    "witness": {"head": I, "base": P, "tree": I_TREE, "count": 320,
                "inventory": "b4368ea8d91a1e7372d1e4f3eaf97808ac9f1b02e1548814e3090031c4d202ec"},
}
PATHS = ("src/readiness.rt", "src/pool/completion.rt", "src/pool.rt",
         "tests/readiness_identity/check_proofs.py", "tests/readiness_identity/shard_gate.py")


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def blob(raw):
    return hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()


def unique(items):
    result = {}
    for key, value in items:
        need(key not in result, "duplicate exact dual-image JSON member")
        result[key] = value
    return result


def decode(raw):
    return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=unique)


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False, ensure_ascii=True) + "\n").encode()


def git(work, *words, env=None, data=None):
    return subprocess.check_output(["git", "-C", str(work), "--no-replace-objects", *words],
                                   input=data, stderr=subprocess.PIPE, env=env, timeout=120)


def rev(work, word):
    return git(work, "rev-parse", word).decode("ascii").strip()


def regular(path):
    need(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 1024*1024,
         "unexpected exact dual-image source file")
    return path.read_bytes()


def load():
    raw = regular(HERE / "dual-image.json")
    need(sha(raw) == PROJECTION, "wrong exact dual-image source projection manifest")
    value = decode(raw)
    need(value["schema"] == 1 and value["canonical"] == P and value["canonical_tree"] == P_TREE
         and value["canonical_parent"] == OLD_P and value["canonical_parent_tree"] == OLD_P_TREE
         and value["witness"] == I and value["witness_tree"] == I_TREE and value["leaf_count"] == 967
         and [row["path"] for row in value["changed_file_roster"]] == list(PATHS)
         and len(value["projection_groups"]) == 47 and all(row["path"] in PATHS for row in value["projection_groups"])
         and len(value["canonical_mutants"]) == len({row["id"] for row in value["canonical_mutants"]}) == 22,
         "wrong exact dual-image source projection envelope")
    return value


def profile(kind):
    need(kind in PROFILES, "unknown exact dual-image kind")
    return PROFILES[kind]


def context():
    head = os.environ["GITHUB_SHA"]
    run = os.environ["GITHUB_RUN_ID"]
    need(re.fullmatch(r"[a-f0-9]{40}", head) and head not in (BASE,V1,V2,V3,OLD_P,P,I)
         and re.fullmatch(r"[1-9][0-9]*", run) and os.environ["GITHUB_RUN_ATTEMPT"] == "1"
         and os.environ["GITHUB_ACTIONS"] == "true" and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
         and os.environ["GITHUB_REPOSITORY"] == "hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"] == "1503609059"
         and os.environ["GITHUB_ACTOR"] == os.environ["GITHUB_TRIGGERING_ACTOR"] == "hvckfy"
         and os.environ["GITHUB_ACTOR_ID"] == "174900658"
         and os.environ["GITHUB_REF"] == REF and os.environ["GITHUB_EVENT_NAME"] == "push",
         "wrong exact dual-image hosted context")
    event = decode(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    repo = event["repository"]
    need(type(repo["id"]) is int and repo["id"] == 1503609059
         and repo["full_name"] == "hvckfy/Rattle-Fang"
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"] == 174900658
         and repo["private"] is False
         and type(event["sender"]["id"]) is int and event["sender"]["id"] == 174900658
         and event["sender"]["login"] == "hvckfy"
         and event["ref"] == REF and event["before"] == P and event["after"] == head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False,
         "wrong exact dual-image owner event")
    chain = (head,P,OLD_P,V3,V2,V1,BASE)
    need(rev(ROOT,"HEAD") == head and all(git(ROOT,"rev-list","--parents","-n1",child).decode().split() == [child,parent]
         for child,parent in zip(chain,chain[1:]))
         and all(rev(ROOT,commit+"^{tree}") == tree for commit,tree in
                 ((P,P_TREE),(OLD_P,OLD_P_TREE),(V3,V3_TREE),(V2,V2_TREE),(V1,V1_TREE),(BASE,BASE_TREE))),
         "wrong exact six-edge research ancestry")
    return {"research_commit": head, "run_id": run, "run_attempt": "1"}


def groups(value, path):
    return [step for step in value["projection_groups"] if step["path"] == path]


def forward(raw, steps, clean):
    current = raw
    for step in steps:
        old, new = step["old"].encode(), step["new"].encode()
        offsets = step["offsets_bytes"]
        count = step["count"]
        need(old and old != new and type(count) is int and count > 0
             and type(offsets) is list and len(offsets) == count
             and all(type(o) is int and o >= 0 for o in offsets)
             and offsets == sorted(set(offsets)) and current.count(old) == count,
             "wrong exact projection groups or occurrence count")
        if clean:
            found, start = [], 0
            while (at := current.find(old,start)) >= 0:
                found.append(at)
                start=at+len(old)
            need(found == offsets, "wrong exact clean projection occurrence offsets")
        current = current.replace(old,new)
    return current


def inverse(raw, steps):
    current = raw
    for step in reversed(steps):
        old, new = step["old"].encode(), step["new"].encode()
        offsets = step["offsets_bytes"]
        count = step["count"]
        need(old and old != new and type(count) is int and count > 0
             and type(offsets) is list and len(offsets) == count
             and all(type(o) is int and o >= 0 for o in offsets)
             and offsets == sorted(set(offsets)), "invalid inverse projection shape")
        for index in reversed(range(count)):
            pos = offsets[index] + index * (len(new)-len(old))
            need(0 <= pos <= len(current) and pos+len(new) <= len(current)
                 and current[pos:pos+len(new)] == new, "wrong exact inverse projection offset/bytes")
            current = current[:pos] + old + current[pos+len(new):]
    need(forward(current,steps,True) == raw, "clean inverse not exactly reversible")
    return current


def check_bytes(raw, row, kind):
    need(len(raw) == row[kind+"_bytes"] and blob(raw) == row[kind+"_blob"]
         and sha(raw) == row[kind+"_sha256"], "wrong exact sealed image source bytes")


def source_bytes(kind, path, value=None):
    profile(kind)
    value = load() if value is None else value
    original = git(ROOT,"show",P+":"+path)
    selected = [r for r in value["changed_file_roster"] if r["path"] == path]
    if not selected:
        need(path not in PATHS, "missing sealed changed image source path")
        return original
    row, = selected
    check_bytes(original,row,"canonical")
    if kind == "canonical":
        return original
    witness = inverse(original,groups(value,path))
    check_bytes(witness,row,"witness")
    return witness


def roster(kind):
    p = profile(kind)
    raw = source_bytes(kind,"tests/readiness_identity/check_proofs.py")
    tree = ast.parse(raw.decode("utf-8"))
    nodes = [node for node in tree.body if isinstance(node,ast.Assign) and len(node.targets)==1
             and isinstance(node.targets[0],ast.Name) and node.targets[0].id=="NATIVE_NAMES"]
    need(len(nodes)==1,"wrong exact dual-image native roster declaration")
    names = ast.literal_eval(nodes[0].value)
    oldsrc = git(ROOT,"show",BASE+":tests/readiness_identity/check_proofs.py")
    oldtree = ast.parse(oldsrc.decode("utf-8"))
    oldnodes = [node for node in oldtree.body if isinstance(node,ast.Assign) and len(node.targets)==1
                and isinstance(node.targets[0],ast.Name) and node.targets[0].id=="NATIVE_NAMES"]
    need(len(oldnodes)==1,"wrong original native roster declaration")
    old = ast.literal_eval(oldnodes[0].value)
    expected = load()["native_rosters"][kind+"_new_names"]
    need(type(names) is tuple and len(names)==len(set(names))==p["count"] and names==tuple(sorted(names))
         and type(old) is tuple and len(old)==len(set(old))==308 and set(names)==set(old)|set(expected)
         and not set(old).intersection(expected) and sha(encoded(list(names)))==p["inventory"],
         "wrong exact image inventory or lost prior native roster")
    return names


def generated_file_witness(path):
    info = path.lstat()
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)


def generated_state(root, expected_name, directories, status_bytes, expected_output_base=None):
    # The source checkout was exactly clean before Bazel ran. Bazel 9.3.1
    # creates these four convenience aliases; check their actual output
    # identity, and reject every other tracked/untracked/ignored change.
    need(root.name == expected_name and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,100}",expected_name) and root.is_dir() and not root.is_symlink(),
            "unexpected native checkout location")
    need(set(directories) == {"workspace", "output_base", "execution_root",
                                "output_path", "bazel-bin", "bazel-testlogs"}
            and all(p.is_absolute() and p.is_dir() for p in directories.values()),
            "invalid actual native Bazel directory roster")
    workspace, base, execution, out, bin_dir, logs = (directories[name] for name in
        ("workspace", "output_base", "execution_root", "output_path", "bazel-bin", "bazel-testlogs"))
    need(workspace.samefile(root) and not base.resolve().is_relative_to(root.resolve())
            and (expected_output_base is None or base.samefile(expected_output_base))
            and execution.parent == base / "execroot" and out == execution / "bazel-out"
            and bin_dir.parent.parent == out and bin_dir.name == "bin"
            and logs.parent == bin_dir.parent and logs.name == "testlogs",
            "wrong actual native Bazel workspace/output/configuration binding")
    expected = {"bazel-"+expected_name: execution, "bazel-out": out,
                "bazel-bin": bin_dir, "bazel-testlogs": logs}
    witnesses, alias_receipts = {}, {}
    for name, target in expected.items():
        path = root / name
        before = generated_file_witness(path)
        need(stat.S_ISLNK(before[2]), "native output alias not a symlink")
        link = os.readlink(path)
        need(Path(link).is_absolute() and Path(link) == target
                and path.samefile(target) and generated_file_witness(path) == before,
                "native output alias detached from actual Bazel directory")
        witnesses[name] = (before, link)
        alias_receipts[name] = {"output_base_relative": str(target.relative_to(base)),
                                "target_sha256": sha(os.fsencode(link))}
    lock_path = root / "MODULE.bazel.lock"
    lock_raw = None
    try:
        before = generated_file_witness(lock_path)
    except FileNotFoundError:
        pass
    else:
        need(stat.S_ISREG(before[2]), "generated native lockfile not regular")
        need(0 < lock_path.stat().st_size <= 16 * 1024 * 1024, "unbounded generated native lockfile")
        lock_raw = lock_path.read_bytes()
        value = decode(lock_raw)
        need(type(value) is dict and type(value.get("lockFileVersion")) is int
                and value["lockFileVersion"] == 28 and generated_file_witness(lock_path) == before,
                "unexpected generated Bazel 9.3.1 lockfile")
        witnesses["MODULE.bazel.lock"] = (before, sha(lock_raw))
    rows = status_bytes.split(b"\0")
    need(rows[-1] == b"" and len(rows[:-1]) == len(witnesses)
            and all(row[:3] in (b"?? ", b"!! ") for row in rows[:-1])
            and {row[3:] for row in rows[:-1]} == {os.fsencode(name) for name in witnesses},
            "native checkout contains a tracked or unrelated generated change")
    receipt = {"schema": "fang-553-native-generated-v1", "aliases": alias_receipts,
               "lockfile": None if lock_raw is None else {"bytes":len(lock_raw),"sha256":sha(lock_raw),"version":28},
               "only_exact_generated_paths": True}
    return receipt, witnesses, lock_raw


def inspect_generated_state(root, expected_name, prefix, options, expected_output_base=None):
    directories = {}
    for name in ("workspace", "output_base", "execution_root", "output_path",
                 "bazel-bin", "bazel-testlogs"):
        raw = subprocess.check_output([*prefix, "info", *options, name], cwd=root,
                                      stderr=subprocess.PIPE, timeout=120)
        text = raw.decode("utf-8", errors="strict").strip()
        need(text and "\n" not in text and "\r" not in text, "malformed Bazel directory receipt")
        directories[name] = Path(text)
    status = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
    return replay_generated(generated_state(root, expected_name, directories, status, expected_output_base)[0],expected_name)


def replay_generated(record, expected_name):
    need(type(record) is dict and set(record)=={"schema","aliases","lockfile","only_exact_generated_paths"}
         and record["schema"]=="fang-553-native-generated-v1" and record["only_exact_generated_paths"] is True,
         "wrong exact generated path receipt")
    aliases=record["aliases"]
    need(type(aliases) is dict and set(aliases)=={"bazel-"+expected_name,"bazel-out","bazel-bin","bazel-testlogs"},
         "wrong exact generated alias roster")
    for value in aliases.values():
        need(type(value) is dict and set(value)=={"output_base_relative","target_sha256"}
             and type(value["output_base_relative"]) is str
             and type(value["target_sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",value["target_sha256"]),
             "malformed generated alias receipt")
    execution=aliases["bazel-"+expected_name]["output_base_relative"]
    out=aliases["bazel-out"]["output_base_relative"]
    bin_dir=aliases["bazel-bin"]["output_base_relative"]
    logs=aliases["bazel-testlogs"]["output_base_relative"]
    need(re.fullmatch(r"execroot/[A-Za-z0-9_+~-]+",execution) and out==execution+"/bazel-out"
         and re.fullmatch(re.escape(out)+r"/[A-Za-z0-9._+~-]+/bin",bin_dir)
         and logs==bin_dir.removesuffix("/bin")+"/testlogs",
         "detached generated output relative paths")
    lock=record["lockfile"]
    need(lock is None or (type(lock) is dict and set(lock)=={"bytes","sha256","version"}
         and type(lock["bytes"]) is int and 0<lock["bytes"]<=16*1024*1024
         and type(lock["version"]) is int and lock["version"]==28
         and type(lock["sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",lock["sha256"])),
         "wrong exact optional generated lock receipt")
    return record


def clean_source(work):
    return not git(work,"status","--porcelain=v1","-z","--untracked-files=all","--ignored=matching")


def check_checkout(work, kind, options=None):
    p = profile(kind)
    need(rev(work,"HEAD") == p["head"] and rev(work,"HEAD^{tree}") == p["tree"]
         and rev(work,"HEAD^") == (OLD_P if kind=="canonical" else P)
         and not git(work,"status","--porcelain=v1","-z","--untracked-files=no"),
         "wrong exact isolated canonical/witness checkout")
    if options is None:
        need(clean_source(work),"unexpected prebuild source state")
        generated=None
    else:
        generated=inspect_generated_state(work,"active-positive-head",["bazel"],options)
    for path in PATHS:
        need(regular(work/path) == source_bytes(kind,path), "detached physical dual-image source")
    return generated


def materialize(work, kind, output=None):
    p = profile(kind)
    ctx = context()
    need(not work.exists() and not work.is_symlink(), "isolated image worktree already exists")
    git(ROOT,"worktree","add","--detach",str(work),P)
    check_checkout(work,"canonical")
    value = load()
    if kind == "witness":
        for path in PATHS:
            (work/path).write_bytes(source_bytes("witness",path,value))
        git(work,"add","--",*PATHS)
        need(git(work,"write-tree").decode().strip() == I_TREE,"wrong exact local witness tree")
        actual = git(work,"-c","commit.gpgSign=false","commit-tree",I_TREE,"-p",P,
                     "-m","Research witness image V5",env=dict(os.environ,**IDENT)).decode().strip()
        need(actual == I, "wrong deterministic local witness commit")
        git(work,"reset","--hard",I)
        need(set(git(work,"diff","--name-only",P,I).decode().splitlines())==set(PATHS),
             "unexpected witness source projection paths")
    check_checkout(work,kind)
    names = roster(kind)
    result = {"schema":1,**ctx,"kind":kind,"head":p["head"],"base":p["base"],"tree":p["tree"],
              "canonical":P,"canonical_tree":P_TREE,"witness":I,"witness_tree":I_TREE,
              "projection_sha256":PROJECTION,"projection_groups":47,
              "native_count":len(names),"native_inventory_sha256":p["inventory"],
              "five_exact_reversible_source_paths":True,"witness_local_only":True,
              "no_binary_equivalence_claim":True}
    if output is not None:
        with output.open("xb") as file:
            file.write(encoded(result))
    return result


def canonical_mutant_tree(path, raw):
    # Local temporary Git index only. No checkout or public ref is created.
    with tempfile.TemporaryDirectory(prefix="fang-553-canonical-projection-") as temp:
        env = dict(os.environ,GIT_INDEX_FILE=str(Path(temp)/"index"))
        git(ROOT,"read-tree",P,env=env)
        exact_blob = git(ROOT,"hash-object","-w","--stdin",data=raw).decode().strip()
        need(exact_blob == blob(raw),"wrong canonical mutant Git blob")
        git(ROOT,"update-index","--add","--cacheinfo","100644,"+exact_blob+","+path,env=env)
        return git(ROOT,"write-tree",env=env).decode().strip()


def mutation_projection(item, actual_witness=None):
    value = load()
    row, = [r for r in value["canonical_mutants"] if r["id"]==item["id"]]
    need(row["path"]==item["path"] and row["shard"]==item["shard"]
         and row["required_native_failures"]==item["required_native_failures"]
         and row["witness_tree"]==item["tree"] and row["witness_mutant_blob"]==item["mutant_blob"]
         and row["witness_mutant_sha256"]==item["mutant_sha256"],"wrong exact canonical/witness mutant pair")
    witness = source_bytes("witness",item["path"],value)
    canonical = source_bytes("canonical",item["path"],value)
    wold,wnew = item["old"].encode(),item["new"].encode()
    cold,cnew = row["old"].encode(),row["new"].encode()
    need(wold and cold and wold!=wnew and cold!=cnew and witness.count(wold)==canonical.count(cold)==1,
         "wrong exact single-factor mutation occurrence")
    mutated = witness.replace(wold,wnew)
    target = canonical.replace(cold,cnew)
    need((actual_witness is None or actual_witness==mutated)
         and blob(mutated)==item["mutant_blob"] and sha(mutated)==item["mutant_sha256"]
         and blob(target)==row["mutant_blob"] and sha(target)==row["mutant_sha256"]
         and forward(mutated,groups(value,item["path"]),False)==target
         and canonical_mutant_tree(item["path"],target)==row["tree"],
         "actual witness mutation does not project to exact sealed canonical mutant source/tree")
    return {"schema":1,"id":item["id"],"path":item["path"],"witness_tree":item["tree"],
            "witness_blob":item["mutant_blob"],"witness_sha256":item["mutant_sha256"],
            "canonical_tree":row["tree"],"canonical_blob":row["mutant_blob"],"canonical_sha256":row["mutant_sha256"],
            "projection_sha256":PROJECTION,"exact_canonical_source_projection":True,
            "canonical_mutant_not_compiled_or_executed":True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind",choices=tuple(PROFILES),required=True)
    parser.add_argument("--worktree",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    materialize(args.worktree,args.kind,args.output)
    print("Exact independent "+args.kind+" source image materialized",flush=True)


if __name__=="__main__":
    main()
