"""Cold consumer comparison. Pass a local RattleForge checkout containing REV."""

import argparse
import csv
from contextlib import nullcontext
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_report import CELL, SCOPE, expected_stdout, pair_row, summarize
from compatibility import FORK, PACKAGE, RATTLE, UPSTREAM, workspace
from repositories import ENV, git, populate, repository


REV = "4619a1422b8c93291a7da035fead59bb277fcddf"


def build(root, forge, process):
    consumer = workspace(root)
    source = subprocess.check_output(["git", "-C", forge, "archive", REV, "forge_git"])
    with tarfile.open(fileobj=io.BytesIO(source)) as archive:
        archive.extractall(root, filter="data")
    (root / "forge_git/MODULE.bazel").write_text(
        'module(name = "forge_git", version = "0.1.0")\n'
        'bazel_dep(name = "rattle")\nbazel_dep(name = "rattle_process", version = "0.1.0")\n')
    with (consumer / "MODULE.bazel").open("a") as module:
        module.write('\nbazel_dep(name = "forge_git", version = "0.1.0")\n'
                     'local_path_override(module_name = "forge_git", path = "../forge_git")\n')
    (consumer / "read.rt").write_bytes((PACKAGE / "bench/read.rt").read_bytes())
    with (consumer / "BUILD.bazel").open("a") as targets:
        targets.write("""
rattle_binary(
    name = "read",
    root = "read.rt",
    srcs = ["read.rt"],
    deps = ["@forge_git//:forge_git", "@rattle_git//:rattle_git", "@rattle//library/std"],
    cc_deps = [],
    axioms = PROCESS_AXIOMS,
    foreign_stack = 524288,
    fallback = False,
    o3 = True,
)
""")
    options = ["--sandbox_default_allow_network=false"]
    if "RATTLE_WORKSPACE" in os.environ:
        options.append("--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"])
    if process:
        options.append(f"--override_module=rattle_process={process}")
    subprocess.run(["bazel", "build", *options, "//:read"], cwd=consumer, check=True, stdout=sys.stderr)
    return consumer / "bazel-bin/read"


def measure(command):
    start = time.perf_counter_ns()
    with subprocess.Popen(command, stdout=subprocess.DEVNULL) as child:
        _, status, usage = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
        if child.returncode:
            raise RuntimeError(command)
    return ((time.perf_counter_ns() - start) / 1e6,
            (usage.ru_utime + usage.ru_stime) * 1e3, usage.ru_maxrss)


def git_bytes(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], env=ENV, timeout=30)


def fixture(repo, algorithm, extended):
    first, tip, _, old = populate(repo)
    expected = {name: expected_stdout(algorithm, name, first, tip, old).encode("ascii")
                for name in ("tree", "log", "blob")}
    if not extended:
        return first, tip, None, expected
    side = git(repo, "mktree", "-z", data=(
        f"100644 blob {old}\tpayload\0" f"100644 blob {old}\tside\0").encode())
    diverged = git(repo, "commit-tree", side, "-p", first, "-m", "Diverged")
    git(repo, "update-ref", "refs/heads/source", tip)
    git(repo, "update-ref", "refs/heads/bench", first)

    expected = {
        "tree": expected["tree"], "tree-pages": expected["tree"],
        "log": expected["log"], "log-pages": expected["log"],
        "refs": (f"4\n{first}\tbackup/source\n{first}\tbench\n{tip}\tmain\n{tip}\tsource\n").encode("ascii"),
        "blob": expected["blob"],
        "zip": git_bytes(repo, "archive", "--format=zip", f"--prefix=source-{tip[:8]}/", tip),
        "diff": git_bytes(repo, "diff", "--no-renames", first, tip, "--"),
        "edit": b"1\n", "ff": b"1\n", "merge": b"1\n",
    }
    return first, tip, diverged, expected


def check_write(repo, operation, base, tip):
    actual = git(repo, "rev-parse", "refs/heads/bench")
    assert git(repo, "rev-parse", "refs/heads/source") == tip
    if operation == "ff":
        assert actual == tip
    elif operation == "merge":
        assert git(repo, "show", "-s", "--format=%P", actual) == f"{base} {tip}"
        assert git(repo, "show", actual + ":side") == "old"
        expected = git_bytes(repo, "ls-tree", "-z", tip) + git_bytes(repo, "ls-tree", "-z", base, "--", "side")
        assert git_bytes(repo, "ls-tree", "-z", actual) == expected
    else:
        assert git(repo, "show", "-s", "--format=%P", actual) == base
        assert git_bytes(repo, "show", actual + ":payload") == b"updated\n"
        assert git_bytes(repo, "ls-tree", "--name-only", "-z", actual) == b"payload\0"
    return git(repo, "rev-parse", actual + "^{tree}")


def invoke(binary, repo, side, operation, base, tip, expected, trace):
    # A writer always starts with identical refs and objects. Exclude fixture
    # copies, independent result checks and cleanup from timing.
    writing = operation in {"edit", "ff", "merge"}
    with tempfile.TemporaryDirectory(dir=repo.parent) as folder:
        work = Path(folder) / "copy.git" if writing else repo
        if writing:
            shutil.copytree(repo, work)
            if operation == "merge":
                git(work, "update-ref", "refs/heads/bench", base)
        command = [binary, side, operation, work, tip, base]
        if trace:
            if not writing:
                command.append("verify-fixture")
            result = subprocess.run(["strace", "-f", "-e", "trace=execve", *command],
                                    check=True, capture_output=True, timeout=60)
            if result.stdout != expected:
                raise RuntimeError(f"synthetic result differs for {side} {operation}")
            metrics = len(re.findall(rb'execve\("/(?:usr/)?bin/git".* = 0$', result.stderr, re.M))
            if not metrics:
                raise RuntimeError("no Git exec observed")
        else:
            metrics = measure(command)
        tree = check_write(work, operation, base, tip) if writing else None
        return metrics, tree


def preflight(binary, repo, algorithm, extended):
    first, tip, diverged, outputs = fixture(repo, algorithm, extended)
    jobs = []
    for operation, expected in outputs.items():
        base = diverged if operation == "merge" else first
        counts = {}
        trees = {}
        for side in ("forge", "package"):
            counts[side], trees[side] = invoke(binary, repo, side, operation, base, tip, expected, True)
        if trees["forge"] != trees["package"]:
            raise RuntimeError(f"mismatched {operation} trees")
        jobs.append((repo, algorithm, operation, base, tip, counts, trees["forge"]))
    return jobs


def compare(binary, args, raw, job):
    repo, algorithm, operation, base, tip, counts, expected_tree = job
    sides = ("forge", "package")
    for run in range(args.rounds):
        records = {side: [] for side in sides}
        pairs = []
        for pair in range(args.samples):
            order = sides if (pair + run) % 2 == 0 else sides[::-1]
            values = {}
            for position, side in enumerate(order):
                measures, tree = invoke(binary, repo, side, operation, base, tip, None, False)
                if tree != expected_tree:
                    raise RuntimeError(f"inconsistent {operation} tree")
                values[side] = measures
                records[side].append(measures)
                if raw is not None:
                    raw.writerow([algorithm, base, tip, operation, run, pair, position, side,
                                  counts[side], *measures])
            pairs.append(pair_row(pair + 1, order, values))
        summary = {side: summarize(results) for side, results in records.items()}
        for side, result in summary.items():
            if raw is None:
                print(algorithm, tip, operation, side, args.samples, counts[side],
                      result["cpu_ms_op"], result["p99_ms"], result["peak_rss_kib"], sep=",", flush=True)
            else:
                wall, cpu, _ = zip(*records[side])
                result.update(cpu_ms_op=statistics.mean(cpu), median_ms=statistics.median(wall),
                              sd_ms=statistics.pstdev(wall))
                print(algorithm, base, tip, operation, run, side, args.samples, counts[side],
                      result["cpu_ms_op"], result["median_ms"], result["sd_ms"],
                      result["p99_ms"], result["peak_rss_kib"], sep=",", flush=True)
        cell = dict(format=algorithm, oid=tip, operation=operation, cell=CELL,
                    n=args.samples, fixture_parity=True, git_execs=counts, summary=summary, pairs=pairs)
        if raw is not None:
            cell.update(base=base, round=run)
        yield cell


def revision(directory):
    return subprocess.check_output(
        ["git", "-C", directory, "rev-parse", "HEAD"], text=True).strip()


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forge", type=Path)
    parser.add_argument("--process", type=Path, help="local checkout of either supported process revision")
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--samples", type=int)
    parser.add_argument("--raw", type=Path, help="select the extended matrix and create a raw CSV")
    parser.add_argument("--raw-json", type=Path, help="create a paired JSON report after successful completion")
    args = parser.parse_args(argv)
    if args.raw is None and (args.rounds is not None or args.samples is not None):
        parser.error("--rounds and --samples apply to the extended --raw matrix")
    if args.rounds is None:
        args.rounds = 2 if args.raw else 1
    if args.samples is None:
        args.samples = 100 if args.raw else 200
    if not (1 <= args.rounds <= 5 and 1 <= args.samples <= 200):
        parser.error("choose 1–5 rounds and 1–200 paired samples")
    if not __debug__:
        parser.error("fixture assertions must stay enabled")
    if args.raw_json and args.raw_json.exists():
        parser.error("raw report already exists")
    if args.raw and args.raw_json and args.raw.resolve() == args.raw_json.resolve():
        parser.error("choose different CSV and JSON report paths")
    args.pin = FORK
    if args.process:
        args.process = args.process.resolve()
        args.pin = revision(args.process)
        if args.pin not in {FORK, UPSTREAM}:
            parser.error("unsupported process revision")
    return args


if __name__ == "__main__":
    args = options(sys.argv[1:])
    metadata = {
        "fang": revision(PACKAGE), "forge": REV, "process": args.pin, "rattle": RATTLE,
        "runner": platform.platform(), "runner_image": os.environ.get("ImageVersion"),
        "workflow_run": os.environ.get("GITHUB_RUN_ID"),
        "git": subprocess.check_output(["git", "--version"], env=ENV, text=True).strip(),
        "rounds": args.rounds, "pairs": args.samples,
    }
    print(json.dumps(metadata), file=sys.stderr)
    cells = []
    destination = args.raw.open("x", newline="") if args.raw else nullcontext()
    with destination as output, tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        binary = build(root, args.forge.resolve(), args.process)
        jobs = []
        for algorithm in ("sha1", "sha256"):
            jobs.extend(preflight(binary, repository(root, algorithm), algorithm, args.raw is not None))
        raw = csv.writer(output) if output is not None else None
        if raw is None:
            print("format,oid,operation,implementation,n,git_execs,cpu_ms_op,p99_ms,peak_rss_kib")
        else:
            raw.writerow(["format", "base", "tip", "operation", "round", "pair", "position",
                          "implementation", "git_execs", "wall_ms", "cpu_ms", "peak_rss_kib"])
            print("format,base,tip,operation,round,implementation,n,git_execs,cpu_ms_op,"
                  "median_ms,sd_ms,p99_ms,peak_rss_kib")
        for job in jobs:
            cells.extend(compare(binary, args, raw, job))
    if args.raw_json is not None:
        with args.raw_json.open("x", encoding="utf-8") as report:
            json.dump(dict(schema_version=1, forge_revision=REV, cell=CELL, scope=SCOPE, cells=cells),
                      report, indent=2, allow_nan=False)
            report.write("\n")
