"""Cold consumer comparison. Pass a local RattleForge checkout containing REV."""

import io
import math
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
    _, tip, _, _ = populate(repo)
    for operation, size in (("tree", 6), ("log", 2), ("blob", 1 << 20)):
        commands = {side: [executable, side, operation, repo, tip] for side in ("forge", "package")}
        counts = {}
        for side, command in commands.items():
            trace = subprocess.run(["strace", "-f", "-e", "trace=execve", *command],
                                   check=True, capture_output=True, text=True)
            assert int(trace.stdout) == size
            counts[side] = len(re.findall(r'execve\("/(?:usr/)?bin/git".* = 0$', trace.stderr, re.M))
            if not counts[side]:
                raise RuntimeError("no Git exec observed")
        records = {side: [] for side in commands}
        for index in range(samples):
            for side in (list(commands) if index % 2 == 0 else list(reversed(commands))):
                records[side].append(measure(commands[side]))
        for side, results in records.items():
            wall, cpu, rss = zip(*results)
            print(algorithm, tip, operation, side, samples, counts[side],
                  sum(cpu) / samples, sorted(wall)[math.ceil(samples * .99) - 1], max(rss), sep=",")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        binary = build(root, Path(sys.argv[1]).resolve())
        print("format,oid,operation,implementation,n,git_execs,cpu_ms_op,p99_ms,peak_rss_kib")
        for algorithm in ("sha1", "sha256"):
            compare(binary, repository(root, algorithm), algorithm, 200)
