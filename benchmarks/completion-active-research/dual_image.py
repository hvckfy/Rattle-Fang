#!/usr/bin/env python3
"""Exact owner-push, independent source-only projections; only base/head are selected for static observation."""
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
P = "e35a74b0440085a6a91240d91de2cca16e7fef2e"
P_TREE = "c619c000deb131456a6e876e5e34b7937667107e"
REF = "refs/heads/bench/553-exclusive-last-owner-drop-v1.2"
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
PROJECTION = "61b1f86556aa1091d2a08674081a3e6673c4d4a2b99adb326e87cd417d207f52"
PATH = "src/pool/completion.rt"
INVENTORY = "f440f1ba62f485f98846882bdb38a63689e870ed6f1a2a481fced0ca7f546c91"
TARGET = "fang::pool::completion::tests::actual_cancel_with_ready_payload_while_mailbox_lock_is_held"
KINDS = ("original","canonical","equivalent","order","refusal","restored")
POSITIVES = ("original","canonical","equivalent","restored")
NEGATIVES = ("order","refusal")
IDENT = {"GIT_AUTHOR_NAME": "Fang research", "GIT_AUTHOR_EMAIL": "research@example.invalid",
         "GIT_COMMITTER_NAME": "Fang research", "GIT_COMMITTER_EMAIL": "research@example.invalid",
         "GIT_AUTHOR_DATE": "2026-12-26T00:00:00+00:00", "GIT_COMMITTER_DATE": "2026-12-26T00:00:00+00:00"}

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
    raw=regular(HERE/"drop-controls.json")
    need(sha(raw)==PROJECTION, "wrong exact source controls manifest")
    value=decode(raw)
    need(value["schema"]=="fang-553-exclusive-drop-controls-v1"
         and value["base"]==BASE and value["base_tree"]==BASE_TREE
         and value["candidate"]==P and value["candidate_tree"]==P_TREE
         and value["file"]==PATH and value["native_count"]==308
         and value["native_inventory"]==INVENTORY and value["test"]==TARGET
         and set(value["variants"])=={"equivalent","order","refusal"},
         "wrong exact independent source controls")
    return value


def profile(kind):
    need(kind in KINDS,"unknown exact control kind")
    value=load()
    if kind=="original":
        return {"head":BASE,"base":value["base_proof_base"],"tree":BASE_TREE,"parent":None,"count":308,"inventory":INVENTORY}
    if kind in ("canonical","restored"):
        return {"head":P,"base":BASE,"tree":P_TREE,"parent":BASE,"count":308,"inventory":INVENTORY}
    row=value["variants"][kind]
    return {"head":row["commit"],"base":P,"tree":row["tree"],"parent":P,"count":308,"inventory":INVENTORY}


def context():
    head=os.environ["GITHUB_SHA"]; run=os.environ["GITHUB_RUN_ID"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) and head not in (BASE,P)
         and re.fullmatch(r"[1-9][0-9]*",run) and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["GITHUB_ACTIONS"]=="true" and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["GITHUB_ACTOR"]==os.environ["GITHUB_TRIGGERING_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_EVENT_NAME"]=="push",
         "wrong exact owner-push research context")
    event=decode(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    repo=event["repository"]
    need(type(repo["id"]) is int and repo["id"]==1503609059
         and repo["full_name"]=="hvckfy/Rattle-Fang" and repo["private"] is False
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"]==174900658
         and type(event["sender"]["id"]) is int and event["sender"]["id"]==174900658
         and event["sender"]["login"]=="hvckfy" and event["ref"]==REF
         and event["before"]==P and event["after"]==head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False,
         "wrong exact owner event")
    need(rev(ROOT,"HEAD")==head
         and git(ROOT,"rev-list","--parents","-n1",head).decode().split()==[head,P]
         and git(ROOT,"rev-list","--parents","-n1",P).decode().split()==[P,BASE]
         and rev(ROOT,P+"^{tree}")==P_TREE and rev(ROOT,BASE+"^{tree}")==BASE_TREE,
         "wrong exact single factor and research direct ancestry")
    return {"research_commit":head,"run_id":run,"run_attempt":"1"}


def source_meta(raw):
    return {"bytes":len(raw),"blob":blob(raw),"sha":sha(raw)}


def replace_once(raw, old, new):
    old,new=old.encode(),new.encode()
    need(old and old!=new and raw.count(old)==1,"wrong unique exact source anchor")
    changed=raw.replace(old,new)
    # Reverse at the exact original anchor, not an arbitrary matching string.
    position=raw.index(old)
    need(changed[position:position+len(new)]==new
         and changed[:position]+old+changed[position+len(new):]==raw,
         "non-reversible one-factor control")
    return changed


def source_bytes(kind,path):
    profile(kind)
    value=load()
    original=git(ROOT,"show",BASE+":"+path)
    selected=git(ROOT,"show",P+":"+path)
    if path!=PATH:
        need(original==selected,"unexpected production factor path")
        return original
    for raw,meta in ((original,value["old"]),(selected,value["new"])):
        need(all(source_meta(raw)[key]==meta[key] for key in ("bytes","blob","sha")),
             "wrong exact original/candidate source")
    for key in ("production","test"):
        row=value["exact_reversible"][key]
        original=replace_once(original,row["old"],row["new"])
    need(original==selected,"wrong exact two-part candidate projection")
    if kind=="original":
        return git(ROOT,"show",BASE+":"+PATH)
    if kind in ("canonical","restored"):
        return selected
    row=value["variants"][kind]
    changed=replace_once(selected,row["old"],row["new"])
    need(all(source_meta(changed)[key]==row[key] for key in ("bytes","blob","sha")),
         "wrong exact separate control source")
    return changed


def roster(kind):
    p=profile(kind)
    raw=source_bytes(kind,"tests/readiness_identity/check_proofs.py")
    tree=ast.parse(raw.decode("utf-8"))
    nodes=[node for node in tree.body if isinstance(node,ast.Assign) and len(node.targets)==1
           and isinstance(node.targets[0],ast.Name) and node.targets[0].id=="NATIVE_NAMES"]
    need(len(nodes)==1,"missing exact native roster declaration")
    names=ast.literal_eval(nodes[0].value)
    need(type(names) is tuple and len(names)==len(set(names))==308 and names==tuple(sorted(names))
         and TARGET in names and sha(encoded(list(names)))==p["inventory"],
         "wrong exact original 308 native names")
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


def work_name(kind):
    profile(kind)
    return "drop-native-"+kind


def check_checkout(work,kind,options=None):
    p=profile(kind)
    need(rev(work,"HEAD")==p["head"] and rev(work,"HEAD^{tree}")==p["tree"]
         and (p["parent"] is None or rev(work,"HEAD^")==p["parent"])
         and not git(work,"status","--porcelain=v1","-z","--untracked-files=no")
         and regular(work/PATH)==source_bytes(kind,PATH),
         "detached exact native control checkout")
    if options is None:
        need(clean_source(work),"unexpected prebuild source state")
        return None
    return inspect_generated_state(work,work_name(kind),["bazel"],options)


def materialize(work,kind):
    p=profile(kind); ctx=context()
    need(work.name==work_name(kind) and not work.exists() and not work.is_symlink(),
         "wrong exact new local worktree")
    start=BASE if kind=="original" else P
    git(ROOT,"worktree","add","--detach",str(work),start)
    need(clean_source(work),"new worktree not completely clean")
    if kind in ("equivalent","order","refusal"):
        expected=source_bytes(kind,PATH)
        (work/PATH).write_bytes(expected)
        git(work,"add","--",PATH)
        need(rev(work,"HEAD")==P and git(work,"write-tree").decode().strip()==p["tree"],
             "wrong independently sealed separate control tree")
        actual=git(work,"-c","commit.gpgSign=false","commit-tree",p["tree"],"-p",P,
                   "-m","Research drop control "+kind,env=dict(os.environ,**IDENT)).decode().strip()
        need(actual==p["head"],"wrong deterministic local-only source commit")
        git(work,"reset","--hard",actual)
        need(git(work,"diff","--name-only",P,actual).decode().splitlines()==[PATH],
             "unexpected control source change")
    check_checkout(work,kind)
    return {"schema":1,**ctx,"kind":kind,"head":p["head"],"base":p["base"],"tree":p["tree"],
            "source":source_meta(regular(work/PATH)),"source_manifest_sha256":PROJECTION,
            "native_count":308,"native_inventory_sha256":INVENTORY,
            "local_control_only":kind not in ("original","canonical","restored")}
