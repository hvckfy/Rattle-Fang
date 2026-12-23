#!/usr/bin/env python3
"""Run the native lint executable on regular tracked source blobs, never checkout code."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

MAX_FILES = 4096
MAX_FILE = 1 << 20
MAX_TOTAL = 64 << 20
PATH_RE = re.compile(r"[A-Za-z0-9._/-]{1,1024}\Z")
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
COVERAGE_RE = re.compile(
    r"(?P<path>[A-Za-z0-9._/-]+): coverage=(?P<coverage>supported-subset|unsupported|invalid|excluded)"
    r" names=(?P<names>[0-9]+) opaque=(?P<opaque>[0-9]+) skipped=(?P<skipped>[0-9]+)"
    r" violations=(?P<violations>[0-9]+) suppressed=(?P<suppressed>[0-9]+)\Z"
)
DIAGNOSTIC_RE = re.compile(
    r"(?P<path>[A-Za-z0-9._/-]+):(?P<line>[1-9][0-9]*):(?P<column>[1-9][0-9]*): "
    r"(?P<severity>error|warning|suppressed)\[(?P<rule>RL[0-9]{3})\] "
    r"(?P<symbol>[A-Za-z0-9_#-]+): (?P<reason>[^\r\n]+)\Z"
)

def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], timeout=60)

def tracked_sources(repo, revision):
    if not SHA_RE.fullmatch(revision):
        raise ValueError("revision must be one full lowercase SHA")
    if git(repo, "rev-parse", "--verify", revision + "^{commit}").decode().strip() != revision:
        raise ValueError("revision is not this exact commit")
    rows = git(repo, "ls-tree", "-r", "-z", "--full-tree", revision).split(b"\0")
    result = {}
    for row in rows:
        if not row:
            continue
        meta, raw_path = row.split(b"\t", 1)
        if not raw_path.endswith((b".rt", b".rs")):
            continue
        path = raw_path.decode("ascii")
        parts = path.split("/")
        if (not PATH_RE.fullmatch(path) or len(parts) > 64
                or any(part in ("", ".", "..", ".git") for part in parts)):
            raise ValueError("unrepresentable source path")
        mode, kind, oid = meta.decode("ascii").split(" ")
        if mode not in ("100644", "100755") or kind != "blob" or not SHA_RE.fullmatch(oid):
            raise ValueError("nonregular source entry: " + path)
        if path in result or len(result) >= MAX_FILES:
            raise ValueError("duplicate or excessive sources")
        result[path] = oid
    return dict(sorted(result.items()))

def write_snapshot(repo, files, dest):
    total = 0
    for path, oid in files.items():
        size = int(git(repo, "cat-file", "-s", oid))
        if not 0 <= size <= MAX_FILE or total + size > MAX_TOTAL:
            raise ValueError("source size limit: " + path)
        data = git(repo, "cat-file", "blob", oid)
        if len(data) != size:
            raise ValueError("source size changed: " + path)
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(data)
        total += size
    return total

def parse_output(output, files, result_code):
    reports = {p: {"blob": oid, "findings": [], "suppressions": []} for p, oid in files.items()}
    for line in output.splitlines():
        diagnostic = DIAGNOSTIC_RE.fullmatch(line)
        if diagnostic:
            d = diagnostic.groupdict()
            rec = reports[d.pop("path")]
            if "coverage" in rec:
                raise ValueError("diagnostic after coverage row")
            d["line"] = int(d["line"])
            d["column"] = int(d["column"])
            bucket = "suppressions" if d["severity"] == "suppressed" else "findings"
            rec[bucket].append(d)
            continue
        summary = COVERAGE_RE.fullmatch(line)
        if not summary:
            raise ValueError("incomplete or unrecognized native output")
        s = summary.groupdict()
        rec = reports[s.pop("path")]
        if "coverage" in rec:
            raise ValueError("duplicate coverage row")
        rec["coverage"] = s.pop("coverage")
        rec.update({k: int(v) for k, v in s.items()})
        if len(rec["findings"]) != rec["violations"] or len(rec["suppressions"]) != rec["suppressed"]:
            raise ValueError("inconsistent diagnostic counts")
    expected = 0
    for rec in reports.values():
        if "coverage" not in rec:
            raise ValueError("missing source coverage row")
        if rec["coverage"] != "supported-subset":
            expected = 2
        elif rec["findings"]:
            expected = max(expected, 1)
    if result_code != expected:
        raise ValueError("native exit status and coverage disagree")
    return reports

def inventory(repo, revision, tool, tool_sha):
    if not SHA_RE.fullmatch(tool_sha):
        raise ValueError("exact tool revision required")
    files = tracked_sources(repo, revision)
    if not files:
        raise ValueError("empty source inventory")
    with tempfile.TemporaryDirectory() as work:
        total = write_snapshot(repo, files, Path(work))
        # Batch to stay below the OS argument limit, without overlooking files.
        paths = list(files)
        reports = {}
        for start in range(0, len(paths), 64):
            batch = paths[start:start + 64]
            run = subprocess.run([str(tool), *batch], cwd=work, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, timeout=120, check=False)
            if run.returncode not in (0, 1, 2):
                raise ValueError("native process did not complete")
            subset = {p: files[p] for p in batch}
            reports.update(parse_output(run.stdout.decode("utf-8"), subset, run.returncode))
    counts = collections.Counter(r["coverage"] for r in reports.values())
    rules = collections.Counter(d["rule"] for r in reports.values() for d in r["findings"]
                                if d["rule"] not in ("RL090", "RL091", "RL092"))
    return {"schema_version": 1, "source_sha": revision, "tool_sha": tool_sha,
            "tool_binary_sha256": hashlib.sha256(tool.read_bytes()).hexdigest(),
            "tracked_files": len(files), "tracked_bytes": total,
            "coverage": dict(sorted(counts.items())), "finding_counts": dict(sorted(rules.items())),
            "files": reports}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--tool", type=Path, required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--tool-sha", required=True)
    args = parser.parse_args()
    result = inventory(args.repo.resolve(strict=True), args.source_sha,
                       args.tool.resolve(strict=True), args.tool_sha)
    with args.report.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, sort_keys=True, indent=2)
        out.write("\n")
    print(json.dumps({k: v for k, v in result.items() if k != "files"}, sort_keys=True))

if __name__ == "__main__":
    main()
