#!/usr/bin/env python3
"""Run the native lint executable on regular tracked source blobs, never checkout code."""
import argparse
import collections
import contextlib
import hashlib
import json
from pathlib import Path
import os
import selectors
import time
import re
import subprocess
import tempfile

MAX_FILES = 4096
MAX_FILE = 1 << 20
MAX_TOTAL = 64 << 20
MAX_TREE_OUTPUT = 16 << 20
MAX_BLOB_HEADER = 128
MAX_BATCH_OUTPUT = 8 << 20
MAX_TOTAL_DIAGNOSTICS = 100_000
PATH_RE = re.compile(r"[A-Za-z0-9._/-]{1,1024}\Z")
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
BLOB_HEADER_RE = re.compile(rb"([0-9a-f]{40}) blob (0|[1-9][0-9]{0,18})\n")
COVERAGE_RE = re.compile(
    r"(?P<path>[A-Za-z0-9._/-]+): coverage=(?P<coverage>supported-subset|declaration-headers-only|unsupported|invalid|excluded)"
    r" names=(?P<names>[0-9]+) opaque=(?P<opaque>[0-9]+) skipped=(?P<skipped>[0-9]+)"
    r" violations=(?P<violations>[0-9]+) suppressed=(?P<suppressed>[0-9]+)\Z"
)
DIAGNOSTIC_RE = re.compile(
    r"(?P<path>[A-Za-z0-9._/-]+):(?P<line>[1-9][0-9]*):(?P<column>[1-9][0-9]*): "
    r"(?P<severity>error|warning|suppressed)\[(?P<rule>RL[0-9]{3})\] "
    r"(?P<symbol>[A-Za-z0-9_#-]+): (?P<reason>[^\r\n]+)\Z"
)

def read_chunk(selector, stream, limit, deadline):
    remain = deadline - time.monotonic()
    if remain <= 0 or not selector.select(remain):
        raise ValueError("inventory command exceeded its deadline")
    return os.read(stream.fileno(), min(65536, limit))

def stop(proc):
    if proc.poll() is None:
        proc.kill()
    proc.wait()
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            stream.close()

def bounded_command(argv, work, limit, seconds):
    deadline = time.monotonic() + seconds
    data = bytearray()
    proc = subprocess.Popen(argv, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                chunk = read_chunk(selector, proc.stdout, 1 + limit - len(data), deadline)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError("inventory command output exceeded its bound")
        return proc.wait(timeout=max(0.001, deadline - time.monotonic())), bytes(data)
    finally:
        stop(proc)

def git(repo, *args, limit=128):
    code, output = bounded_command(["git", "-C", str(repo), *args], None, limit, 60)
    if code != 0:
        raise ValueError("Git object lookup did not complete")
    return output

def tracked_sources(repo, revision):
    if not SHA_RE.fullmatch(revision):
        raise ValueError("revision must be one full lowercase SHA")
    if git(repo, "rev-parse", "--verify", revision + "^{commit}").decode().strip() != revision:
        raise ValueError("revision is not this exact commit")
    rows = git(repo, "ls-tree", "-r", "-z", "--full-tree", revision, limit=MAX_TREE_OUTPUT).split(b"\0")
    result = {}
    for row in rows:
        if not row:
            continue
        meta, raw_path = row.split(b"\t", 1)
        if not raw_path.endswith((b".rt", b".rs")):
            continue
        path = raw_path.decode("ascii")
        parts = path.split("/")
        if (not PATH_RE.fullmatch(path) or path.startswith("-") or len(parts) > 64
                or any(part in ("", ".", "..", ".git") for part in parts)):
            raise ValueError("unrepresentable source path")
        mode, kind, oid = meta.decode("ascii").split(" ")
        if mode not in ("100644", "100755") or kind != "blob" or not SHA_RE.fullmatch(oid):
            raise ValueError("nonregular source entry: " + path)
        if path in result or len(result) >= MAX_FILES:
            raise ValueError("duplicate or excessive sources")
        result[path] = oid
    return dict(sorted(result.items()))

def read_blobs(argv, files, seconds):
    """Yield (path, bytes) in order from one `git cat-file --batch` process.

    Only one request is outstanding. Its reply is read in full before the next
    request is written, so the request pipe is empty at every write, the 41 bytes
    fit in it, and neither process can wait for the other to drain a full pipe.

    All waits for replies share a budget of `seconds`. The caller's work between two
    replies uses it up as well, but is not interrupted. The final wait for the process
    and the cleanup can take longer.
    """
    deadline = time.monotonic() + seconds
    remaining = MAX_TOTAL
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)

            def extend(reply, end):
                chunk = read_chunk(selector, proc.stdout, end - len(reply), deadline)
                if not chunk:
                    raise ValueError("truncated Git blob reply")
                reply.extend(chunk)

            for path, oid in files.items():
                request = oid.encode("ascii")
                proc.stdin.write(request + b"\n")
                reply = bytearray()
                while b"\n" not in reply and len(reply) < MAX_BLOB_HEADER:
                    extend(reply, MAX_BLOB_HEADER)
                header = BLOB_HEADER_RE.match(reply)
                if not header or header[1] != request:
                    raise ValueError("missing or malformed Git blob: " + path)
                size, start = int(header[2]), header.end()
                if size > min(MAX_FILE, remaining):
                    raise ValueError("source size limit: " + path)
                end = start + size + 1  # Git ends each body with one LF.
                while len(reply) < end:
                    extend(reply, end)
                if len(reply) != end or reply[-1:] != b"\n":
                    raise ValueError("source size changed: " + path)
                remaining -= size
                yield path, reply[start:-1]
            proc.stdin.close()
            if read_chunk(selector, proc.stdout, 1, deadline):
                raise ValueError("unexpected data after the last Git blob")
        if proc.wait(timeout=max(0.001, deadline - time.monotonic())) != 0:
            raise ValueError("Git blob reader did not complete")
    finally:
        stop(proc)

def write_snapshot(repo, files, dest):
    total = 0
    argv = ["git", "-C", str(repo), "cat-file", "--batch"]
    with contextlib.closing(read_blobs(argv, files, 60)) as blobs:
        for path, data in blobs:
            target = dest / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(data)
            total += len(data)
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
        if rec["coverage"] not in ("supported-subset", "declaration-headers-only"):
            expected = 2
        elif rec["findings"]:
            expected = max(expected, 1)
    if result_code != expected:
        raise ValueError("native exit status and coverage disagree")
    return reports

DEFINITE_RULES = {"RL001", "RL002", "RL003", "RL004"}
COVERAGE_RULES = {"RL090", "RL091", "RL092"}

def subsystem(path):
    parts = path.split("/")
    if len(parts) == 1:
        return "(root)"
    if parts[0] in ("packages", "tools") and len(parts) >= 3:
        return "/".join(parts[:2])
    return parts[0]

def summarize(reports):
    groups = {}
    totals = collections.Counter()
    for path, rec in reports.items():
        group = groups.setdefault(subsystem(path), {
            "files": 0, "coverage": {}, "definite_findings": {},
            "coverage_diagnostics": {}, "suppressions": {},
        })
        group["files"] += 1
        coverage = group["coverage"]
        coverage[rec["coverage"]] = coverage.get(rec["coverage"], 0) + 1
        for d in rec["findings"] + rec["suppressions"]:
            rule, severity = d["rule"], d["severity"]
            if rule not in DEFINITE_RULES | COVERAGE_RULES and not (rule == "RL000" and severity == "suppressed" and rec["coverage"] == "excluded"):
                raise ValueError("unrecognized native rule: " + rule)
            if severity == "suppressed":
                category = "suppressions"
            elif rule in COVERAGE_RULES:
                category = "coverage_diagnostics"
            else:
                category = "definite_findings"
                totals[rule] += 1
            by_severity = group[category].setdefault(rule, {})
            by_severity[severity] = by_severity.get(severity, 0) + 1
    return dict(sorted(totals.items())), groups

def binary_digest(tool):
    digest = hashlib.sha256()
    with tool.open("rb") as binary:
        for chunk in iter(lambda: binary.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()

def inventory(repo, revision, tool, tool_sha, *, selected_paths=None, reviewed_config=None):
    if not SHA_RE.fullmatch(tool_sha):
        raise ValueError("exact tool revision required")
    files = tracked_sources(repo, revision)
    if selected_paths is None and not files:
        raise ValueError("empty source inventory")
    if selected_paths is not None:
        files = {path: oid for path, oid in files.items() if path in selected_paths}
    if reviewed_config is not None and len(reviewed_config) > 65536:
        raise ValueError("reviewed config exceeds native bound")
    with tempfile.TemporaryDirectory() as work:
        total = write_snapshot(repo, files, Path(work))
        options = []
        if reviewed_config is not None:
            # Construct a fixed, non-source path; CLI receives only trusted config bytes.
            (Path(work) / ".fang-lint-reviewed.tsv").write_bytes(reviewed_config)
            options = ["--config", ".fang-lint-reviewed.tsv"]
        # Batch to stay below the OS argument limit, without overlooking files.
        paths = list(files)
        reports = {}
        total_diagnostics = 0
        total_output = 0
        for start in range(0, len(paths), 64):
            batch = paths[start:start + 64]
            code, output = bounded_command([str(tool), *options, *batch], work, MAX_BATCH_OUTPUT, 120)
            if code not in (0, 1, 2):
                raise ValueError("native process did not complete")
            total_output += len(output)
            if total_output > MAX_TOTAL:
                raise ValueError("total native output limit")
            subset = {p: files[p] for p in batch}
            parsed = parse_output(output.decode("utf-8"), subset, code)
            total_diagnostics += sum(r["violations"] + r["suppressed"] for r in parsed.values())
            if total_diagnostics > MAX_TOTAL_DIAGNOSTICS:
                raise ValueError("total native diagnostic limit")
            reports.update(parsed)
    counts = collections.Counter(r["coverage"] for r in reports.values())
    rules, groups = summarize(reports)
    return {"schema_version": 1, "source_sha": revision, "tool_sha": tool_sha,
            "tool_binary_sha256": binary_digest(tool),
            "tracked_files": len(files), "tracked_bytes": total,
            "coverage": dict(sorted(counts.items())), "finding_counts": rules,
            "subsystems": groups, "files": reports}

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
