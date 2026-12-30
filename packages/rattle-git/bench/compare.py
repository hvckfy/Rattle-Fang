"""Cold consumer comparison. Pass a local RattleForge checkout containing REV."""

import argparse
import csv
import io
import json
import math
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


def fixture(repo):
    first, tip, _, old = populate(repo)
    side = git(repo, "mktree", "-z", data=(
        f"100644 blob {old}\tpayload\0" f"100644 blob {old}\tside\0").encode())
    diverged = git(repo, "commit-tree", side, "-p", first, "-m", "Diverged")
    git(repo, "update-ref", "refs/heads/source", tip)
    git(repo, "update-ref", "refs/heads/bench", first)

    def output_size(*args):
        return len(subprocess.check_output(
            ["git", "-C", repo, *args], env=ENV, timeout=30))

    sizes = {
        "tree": 6, "tree-pages": 6, "log": 2, "log-pages": 2, "refs": 4,
        "blob": 1 << 20,
        "zip": output_size("archive", "--format=zip", f"--prefix=source-{tip[:8]}/", tip),
        "diff": output_size("diff", "--no-renames", first, tip, "--"),
        "edit": 1, "ff": 1, "merge": 1,
    }
    return first, tip, diverged, sizes


def check_write(repo, operation, base, tip):
    actual = git(repo, "rev-parse", "refs/heads/bench")
    assert git(repo, "rev-parse", "refs/heads/source") == tip
    if operation == "ff":
        assert actual == tip
    elif operation == "merge":
        assert git(repo, "show", "-s", "--format=%P", actual) == f"{base} {tip}"
        assert git(repo, "show", actual + ":side") == "old"
    else:
        assert git(repo, "show", "-s", "--format=%P", actual) == base
        assert git(repo, "show", actual + ":payload") == "updated"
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
            result = subprocess.run(["strace", "-f", "-e", "trace=execve", *command],
                                    check=True, capture_output=True, text=True, timeout=60)
            if int(result.stdout) != expected:
                raise RuntimeError(f"wrong output size for {side} {operation}")
            metrics = len(re.findall(r'execve\("/(?:usr/)?bin/git".* = 0$', result.stderr, re.M))
            if not metrics:
                raise RuntimeError("no Git exec observed")
        else:
            metrics = measure(command)
        tree = check_write(work, operation, base, tip) if writing else None
        return metrics, tree


def compare(binary, repo, algorithm, args, raw):
    first, tip, diverged, sizes = fixture(repo)
    for operation, size in sizes.items():
        base = diverged if operation == "merge" else first
        sides = ("forge", "package")
        counts = {}
        trees = {}
        for side in sides:
            counts[side], trees[side] = invoke(binary, repo, side, operation, base, tip, size, True)
        if trees["forge"] != trees["package"]:
            raise RuntimeError(f"mismatched {operation} trees")
        for run in range(args.rounds):
            records = {side: [] for side in sides}
            for pair in range(args.samples):
                order = sides if (pair + run) % 2 == 0 else sides[::-1]
                for position, side in enumerate(order):
                    measures, tree = invoke(binary, repo, side, operation, base, tip, size, False)
                    if tree != trees[side]:
                        raise RuntimeError(f"inconsistent {operation} tree")
                    records[side].append(measures)
                    raw.writerow([algorithm, base, tip, operation, run, pair, position, side,
                                  counts[side], *measures])
            for side, results in records.items():
                wall, cpu, rss = zip(*results)
                p99 = sorted(wall)[math.ceil(args.samples * .99) - 1]
                print(algorithm, base, tip, operation, run, side, args.samples, counts[side],
                      statistics.mean(cpu), statistics.median(wall), statistics.pstdev(wall),
                      p99, max(rss), sep=",", flush=True)


def revision(directory):
    return subprocess.check_output(
        ["git", "-C", directory, "rev-parse", "HEAD"], text=True).strip()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("forge", type=Path)
    parser.add_argument("--process", type=Path, help="local checkout of either supported process revision")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--raw", type=Path, required=True, help="new file for individual samples")
    args = parser.parse_args()
    if not (1 <= args.rounds <= 5 and 1 <= args.samples <= 200):
        parser.error("choose 1–5 rounds and 1–200 paired samples")
    if not __debug__:
        parser.error("fixture assertions must stay enabled")
    pin = FORK
    if args.process:
        args.process = args.process.resolve()
        pin = revision(args.process)
        if pin not in {FORK, UPSTREAM}:
            parser.error("unsupported process revision")
    metadata = {
        "fang": revision(PACKAGE), "forge": REV, "process": pin, "rattle": RATTLE,
        "runner": platform.platform(), "runner_image": os.environ.get("ImageVersion"),
        "workflow_run": os.environ.get("GITHUB_RUN_ID"),
        "git": subprocess.check_output(["git", "--version"], env=ENV, text=True).strip(),
        "rounds": args.rounds, "pairs": args.samples,
    }
    print(json.dumps(metadata), file=sys.stderr)
    with tempfile.TemporaryDirectory() as folder, args.raw.open("x", newline="") as output:
        root = Path(folder)
        binary = build(root, args.forge.resolve(), args.process)
        raw = csv.writer(output)
        raw.writerow(["format", "base", "tip", "operation", "round", "pair", "position",
                      "implementation", "git_execs", "wall_ms", "cpu_ms", "peak_rss_kib"])
        print("format,base,tip,operation,round,implementation,n,git_execs,cpu_ms_op,"
              "median_ms,sd_ms,p99_ms,peak_rss_kib")
        for algorithm in ("sha1", "sha256"):
            compare(binary, repository(root, algorithm), algorithm, args, raw)
