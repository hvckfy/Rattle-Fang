#!/usr/bin/env python3
"""Read-only, current-pair review. Base code only; candidate objects remain inert."""
import argparse
from dataclasses import asdict
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]


def module(name, file):
    # Every implementation path is anchored in the trusted checkout, not cwd.
    spec = importlib.util.spec_from_file_location(name, file)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


api = module("fang_verified_pr_metadata", REPO / "tools/api/trusted_review.py")
inv = module("fang_reviewed_lint_inventory", HERE / "inventory.py")
ratchet = module("fang_reviewed_lint_ratchet", HERE / "ratchet.py")
policy = module("fang_literal_proof_policy", HERE / "proof_policy.py")
CONFIG = "tools/rattle-lint/fang-exemptions.tsv"
WORKFLOW = ".github/workflows/lint-trusted-review.yml"
TOOL_WORKFLOW = ".github/workflows/rattle-lint-tool.yml"
FULL_TRIGGER = {WORKFLOW, TOOL_WORKFLOW, "tools/api/trusted_review.py",
                ".github/workflows/api-inventory.yml", ".bazelversion"}
MAX_PATHS = 4096
MAX_POLICY_TOTAL = 4 << 20


def changed_paths(repo, base, head):
    # Paths are always inert, never interpreted as an option, workflow
    # expression, shell fragment or action output.
    raw = inv.git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                  "--name-only", "-z", base, head, "--", limit=1 << 20)
    rows = raw.split(b"\0")
    if rows[-1] or len(rows) - 1 > MAX_PATHS:
        raise ValueError("incomplete or excessive diff namespace")
    paths = []
    for row in rows[:-1]:
        path = row.decode("ascii")
        if (not inv.PATH_RE.fullmatch(path) or path.startswith("-")
                or any(c in {"", ".", "..", ".git"} for c in path.split("/"))):
            raise ValueError("unrepresentable changed path")
        paths.append(path)
    if len(set(paths)) != len(paths):
        raise ValueError("duplicate changed path")
    return sorted(paths)


def scope(paths):
    full = sorted(p for p in paths if p in FULL_TRIGGER or p.startswith("tools/rattle-lint/"))
    sources = sorted(p for p in paths if p.endswith((".rt", ".rs")))
    starlark = sorted(p for p in paths if p.endswith((".bzl", ".bazel")) or p.split("/")[-1] == "BUILD")
    ci = sorted(p for p in paths if p.startswith(".github/workflows/") or
                p in {"AGENTS.md", "CONTRIBUTING.md", "docs/CODE_STYLE.md"} or
                p.startswith(".github/actions/") or p.endswith("/.bazelrc") or p == ".bazelrc")
    ffi = sorted(p for p in paths if p.endswith((".c", ".h", ".cc", ".cpp", ".cxx", ".hpp")))
    return {"full_review_inputs": full, "sources": sources, "starlark": starlark,
            "ci_or_review_policy": ci, "native_boundary_files": ffi,
            "needs_native": bool(full or sources)}


def regular_blob(repo, rev, path, cap):
    # Path supplied only by validated changed_paths or a hard-coded constant.
    entry = inv.git(repo, "--literal-pathspecs", "ls-tree", "-z", rev, "--", path, limit=2048)
    if not entry:
        return None
    meta, name = entry.rstrip(b"\0").split(b"\t", 1)
    mode, kind, oid = meta.decode("ascii").split(" ")
    if (name.decode("ascii") != path or mode not in {"100644", "100755"}
            or kind != "blob" or not inv.SHA_RE.fullmatch(oid)):
        raise ValueError("nonregular trusted review input")
    size = int(inv.git(repo, "cat-file", "-s", oid))
    if not 0 <= size <= cap:
        raise ValueError("policy blob size bound")
    data = inv.git(repo, "cat-file", "blob", oid, limit=size)
    if len(data) != size:
        raise ValueError("policy blob identity mismatch")
    return data


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, sort_keys=True, indent=2)
        out.write("\n")


def proof_notes(repo, layout, base, head):
    notes, used = {}, 0
    if len(layout["starlark"]) > 128:
        raise ValueError("excessive proof-policy diff")
    for path in layout["starlark"]:
        pair = [regular_blob(repo, rev, path, 131072) or b"" for rev in (base, head)]
        used += sum(map(len, pair))
        if used > MAX_POLICY_TOTAL:
            raise ValueError("aggregate proof-policy diff bound")
        notes[path] = policy.compare_literals(path, *pair)
    return notes


def verified_review(client, env, *, fetch):
    api.require(env["GITHUB_REPOSITORY"].lower() == api.REPO.lower() and
                env["GITHUB_REF"] == "refs/heads/" + api.BRANCH, "not default branch")
    base = api.sha(env["GITHUB_SHA"])
    api.require(env["GITHUB_WORKFLOW_REF"] == api.REPO + "/" + WORKFLOW + "@refs/heads/" + api.BRANCH
                and api.sha(env["GITHUB_WORKFLOW_SHA"]) == base, "unexpected workflow identity")
    api.require(api.git(REPO, "rev-parse", "HEAD") == base, "default checkout changed")
    api.require(api.git(REPO, "remote", "get-url", "origin") in
                ("https://github.com/" + api.REPO, "https://github.com/" + api.REPO + ".git"),
                "unexpected checkout origin")
    repo_id = api.current_repo(client)
    rev = api.resolve(client, api.event_data(env["GITHUB_EVENT_PATH"]),
                      env["GITHUB_EVENT_NAME"], base, repo_id)
    api.validate_live(client, rev, repo_id)
    if fetch:
        api.git(REPO, "fetch", "--no-tags", "--no-recurse-submodules", "origin",
                f"refs/pull/{rev.pr}/head")
    api.require(api.git(REPO, "rev-parse", "FETCH_HEAD") == rev.head, "candidate ref changed")
    return rev, repo_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["plan", "finish"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    args = parser.parse_args()
    start = time.monotonic()
    try:
        # Keep the read token out of every Git/native child.
        client = api.GitHub(os.environ.pop("GH_TOKEN", ""))
        rev, repo_id = verified_review(client, os.environ, fetch=args.phase == "plan")
        paths = changed_paths(REPO, rev.base, rev.head)
        layout = scope(paths)
        args.out.mkdir(parents=True, exist_ok=True)
        if args.phase == "plan":
            write_json(args.out / "plan.json", {"association": asdict(rev), "scope": layout})
            # Only a trusted boolean enters GitHub outputs. No path or candidate text.
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as output:
                output.write("native=" + ("true" if layout["needs_native"] else "false") + "\n")
            api.validate_live(client, rev, repo_id)
            return 0
        reviewed = json.loads((args.out / "plan.json").read_text(encoding="utf-8"))
        api.require(reviewed == {"association": asdict(rev), "scope": layout}, "scope drift")
        notes = proof_notes(REPO, layout, rev.base, rev.head)
        delta = {"introduced_definite": [], "no_longer_reported": [],
                 "manual_source_reviews": [], "invalid_inputs": []}
        if layout["needs_native"]:
            tool = args.binary.resolve(strict=True)
            selected = None if layout["full_review_inputs"] else set(layout["sources"])
            config = regular_blob(REPO, rev.base, CONFIG, 65536)
            api.require(config is not None, "reviewed config missing")
            snapshots = []
            for label, revision in [("base", rev.base), ("candidate", rev.head)]:
                report = inv.inventory(REPO, revision, tool, rev.base,
                                       selected_paths=selected, reviewed_config=config)
                write_json(args.out / (label + ".json"), report)
                snapshots.append(report["files"])
            delta = ratchet.compare_rows(*snapshots)
        manual = bool(layout["full_review_inputs"] or layout["ci_or_review_policy"] or
                      layout["native_boundary_files"] or layout["starlark"] or
                      delta["manual_source_reviews"])
        status = ("failed" if delta["introduced_definite"] or delta["invalid_inputs"]
                  else "manual_review_required" if manual else "verified")
        api.validate_live(client, rev, repo_id)
        api.require(api.git(REPO, "rev-parse", "HEAD") == rev.base, "base changed")
        write_json(args.out / "review.json", {"association": asdict(rev),
            "workflow_sha": rev.base, "status": status, "scope": layout, "lint": delta,
            "proof_policy": notes, "review_source_ffi_manually": bool(layout["sources"]),
            "finish_seconds": round(time.monotonic() - start, 3)})
        # Do not let untrusted filenames, refs or symbols supply Actions commands.
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write(f"Trusted lint: **{status}**. New definite findings: "
                      f"{len(delta['introduced_definite'])}. Changed-source reviews: "
                      f"{len(delta['manual_source_reviews'])}. Inspect the exact report before merge.\n")
        return int(status == "failed")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, RecursionError):
        print("Trusted lint review incomplete; do not treat as verified.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
