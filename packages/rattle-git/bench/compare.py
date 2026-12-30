"""Cold consumer comparison. Pass a local RattleForge checkout containing REV."""

import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from compatibility import PACKAGE, workspace
from repositories import populate, repository
from bench_report import CELL, SCOPE, expected_stdout, pair_row, summarize


REV = "4619a1422b8c93291a7da035fead59bb277fcddf"


def build(root, forge):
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
    subprocess.run(["bazel", "build", "//:read"], cwd=consumer, check=True)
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


def compare(executable, repo, algorithm, samples):
    first, tip, _, old = populate(repo)
    cells = []
    for operation in ("tree", "log", "blob"):
        commands = {side: [executable, side, operation, repo, tip] for side in ("forge", "package")}
        counts = {}
        expected = expected_stdout(algorithm, operation, first, tip, old)
        for side, command in commands.items():
            trace = subprocess.run(["strace", "-f", "-e", "trace=execve", *command, "verify-fixture"],
                                   check=True, capture_output=True, text=True)
            if trace.stdout != expected:
                raise RuntimeError(f"synthetic {operation} result differs for {side}")
            counts[side] = len(re.findall(r'execve\("/(?:usr/)?bin/git".* = 0$', trace.stderr, re.M))
            if not counts[side]:
                raise RuntimeError("no Git exec observed")
        records = {side: [] for side in commands}
        pairs = []
        for index in range(samples):
            order = list(commands) if index % 2 == 0 else list(reversed(commands))
            values = {}
            for side in order:
                values[side] = measure(commands[side])
                records[side].append(values[side])
            pairs.append(pair_row(index + 1, order, values))
        summary = {side: summarize(results) for side, results in records.items()}
        for side, result in summary.items():
            print(algorithm, tip, operation, side, samples, counts[side],
                  result["cpu_ms_op"], result["p99_ms"], result["peak_rss_kib"], sep=",")
        cells.append(dict(format=algorithm, oid=tip, operation=operation, cell=CELL,
                          n=samples, fixture_parity=True, git_execs=counts, summary=summary, pairs=pairs))
    return cells


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forge", type=Path)
    parser.add_argument("--raw-json", type=Path, help="write raw paired rows to a new file without replacing an existing one")
    args = parser.parse_args()
    if args.raw_json is not None and args.raw_json.exists():
        parser.error("raw report already exists")
    cells = []
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        binary = build(root, args.forge.resolve())
        print("format,oid,operation,implementation,n,git_execs,cpu_ms_op,p99_ms,peak_rss_kib")
        for algorithm in ("sha1", "sha256"):
            cells.extend(compare(binary, repository(root, algorithm), algorithm, 200))
    if args.raw_json is not None:
        with args.raw_json.open("x", encoding="utf-8") as report:
            json.dump(dict(schema_version=1, forge_revision=REV, cell=CELL, scope=SCOPE, cells=cells),
                      report, indent=2, allow_nan=False)
            report.write("\n")
