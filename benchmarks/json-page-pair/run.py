"""Fixed paired numeric comparison of the reviewed JSON empty-run candidate.

The historical json-page harness remains unchanged. This adapter reuses its
bounded output oracle and the ordinary non-HTTP timing helper.
"""
import hashlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parent.parent.parent
BASE = "e0f09ea4fcf8defeb381da7b41ab57ed1f1b7fa6"
BASE_TREE = "af89c2e268634b5f8961b05ed5a4ba42343f1e26"
JSON_BASE = "d070bf3eb9d8735dde9a80ac0e7c43ee5401438c"
JSON_B1 = "17e657c32993dccf383562d6f4295b6ea7ba2a95"
ADAPTER = "benchmarks/json-page-pair/run.py"
GUIDE = "benchmarks/json-page-pair/README.md"
WORKFLOW = ".github/workflows/json-page-pair.yml"
FIXTURE = "benchmarks/json-page"
HELPER = "benchmarks/sync/measure.py"
MODES = ("buffer", "nested")
ARMS = ("base-a", "base-b", "candidate")
MAX_RUN_SECONDS = 1800


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], timeout=30)


def leaves(root):
    result = {}
    raw = git(root, "ls-tree", "-r", "-z", "HEAD")
    if not raw.endswith(b"\0"):
        raise ValueError("incomplete tree")
    for entry in raw[:-1].split(b"\0"):
        info, path = entry.split(b"\t", 1)
        if path in result:
            raise ValueError("duplicate tree path")
        result[path] = info.decode("ascii").split()
    return result


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def source(root):
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("tracked source differs from checkout")
    return {"commit": git(root, "rev-parse", "HEAD").decode("ascii").strip(),
            "tree": git(root, "rev-parse", "HEAD^{tree}").decode("ascii").strip()}


def identity(base):
    a, b = source(base), source(REPO)
    if a != {"commit": BASE, "tree": BASE_TREE}:
        raise ValueError("reviewed baseline differs")
    before, after = leaves(base), leaves(REPO)
    changed = {path for path in before.keys() | after.keys()
               if before.get(path) != after.get(path)}
    if changed != {b"src/json.rt", ADAPTER.encode(), GUIDE.encode(), WORKFLOW.encode()}:
        raise ValueError("unexpected candidate tree delta")
    if before[b"src/json.rt"] != ["100644", "blob", JSON_BASE] or \
       after[b"src/json.rt"] != ["100644", "blob", JSON_B1]:
        raise ValueError("unexpected JSON revision")
    if blob((base / "src/json.rt").read_bytes()) != JSON_BASE or \
       blob((REPO / "src/json.rt").read_bytes()) != JSON_B1:
        raise ValueError("unexpected JSON source bytes")
    fixture_files = (".bazelversion", "MODULE.bazel", "BUILD.bazel", "main.rt",
                     "run.py", "test_run.py", "README.md")
    common = [f"{FIXTURE}/{name}" for name in fixture_files] + [HELPER, "src/json_record.rt"]
    for path in common:
        entry = before[path.encode()]
        for root in (base, REPO):
            if entry != ["100644", "blob", blob((root / path).read_bytes())]:
                raise ValueError("unexpected common source bytes")
    if any(path.encode() in before for path in (ADAPTER, GUIDE, WORKFLOW)):
        raise ValueError("unexpected baseline adapter")
    hashes = {}
    for path in (ADAPTER, GUIDE, WORKFLOW):
        data = (REPO / path).read_bytes()
        if after[path.encode()] != ["100644", "blob", blob(data)]:
            raise ValueError("unexpected adapter source")
        hashes[path] = hashlib.sha256(data).hexdigest()
    return {"base": a, "candidate": b, "adapter_sha256": hashes}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError("missing reviewed helper")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def binary(root):
    path = (root / FIXTURE / "bazel-bin/json_page_profile").resolve(strict=True)
    if not path.is_file():
        raise ValueError("missing reviewed benchmark binary")
    return path


def schedule(cells):
    for pair, order in enumerate(itertools.permutations(ARMS)):
        for kind, size in (cells if pair % 2 == 0 else cells[::-1]):
            for mode in (MODES if pair % 2 == 0 else MODES[::-1]):
                for arm in order:
                    yield kind, size, mode, pair, arm


def main():
    if len(sys.argv) != 1:
        raise ValueError("no selectable target or workload arguments")
    start = time.monotonic_ns()
    temporary = Path(os.environ["RUNNER_TEMP"])
    if not temporary.is_absolute():
        raise ValueError("missing hosted runner temporary root")
    base = (temporary / "json-page-pair-base").resolve(strict=True)
    if base == REPO:
        raise ValueError("baseline and candidate require distinct worktrees")
    state = identity(base)

    # Both files are tracked, unchanged leaves of the exact reviewed baseline.
    fixture = load("page_fixture", base / FIXTURE / "run.py")
    markers = fixture.source_identity()
    helper = load("sync_measure", base / HELPER)
    signal.signal(signal.SIGALRM, helper.timeout)
    paths = {"base": binary(base), "candidate": binary(REPO)}
    if paths["base"].samefile(paths["candidate"]):
        raise ValueError("builds must produce separate executable files")
    hashes = {name: fixture.binary_hash(path) for name, path in paths.items()}
    mask = fixture.affinity()
    jobs = list(schedule(fixture.CELLS))
    if not mask or len(jobs) != 180 or len(set(jobs)) != 180:
        raise ValueError("unexpected measurement plan")
    fixture.record({"type": "manifest", **state, "fixture": markers,
                    "binaries_sha256": hashes, "platform": os.uname().machine,
                    "kernel": os.uname().release, "affinity": mask,
                    "operations_per_sample": fixture.OPERATIONS,
                    "warmups_per_sample": 16, "planned_samples": len(jobs),
                    "planned_oracles": 20, "allocation": {"available": False}})

    for target, path in paths.items():
        if fixture.emit(path, "verify") != b"VERIFIED\n":
            raise ValueError("bounded output checks failed")
        for kind, size in fixture.CELLS:
            expected = fixture.expected_page(kind, size)
            for mode in MODES:
                outcome = fixture.parse_emit(fixture.emit(path, "emit", kind, mode, str(size)),
                                             expected)
                fixture.record({"type": "oracle", "target": target, "kind": kind,
                                "rows": size, "mode": mode, **outcome})

    count = 0
    for kind, size, mode, pair, arm in jobs:
        if fixture.affinity() != mask or time.monotonic_ns() - start > MAX_RUN_SECONDS * 10**9:
            raise ValueError("run envelope or affinity changed")
        target = "candidate" if arm == "candidate" else "base"
        before = time.monotonic_ns()
        metrics = helper.sample(str(paths[target]), kind, size, mode, fixture.OPERATIONS,
                                profile=False)
        after = time.monotonic_ns()
        if after - start > MAX_RUN_SECONDS * 10**9 or fixture.affinity() != mask:
            raise ValueError("run envelope or affinity changed")
        elapsed = fixture.validate_sample(metrics, after - before, mask)
        fixture.record({"type": "sample", "kind": kind, "rows": size, "mode": mode,
                        "pair": pair, "arm": arm, "target": target,
                        "operations": fixture.OPERATIONS, "parent_envelope_ns": after - before,
                        "elapsed_ns_reconstructed_from_rate": elapsed, "metrics": metrics})
        count += 1
    if count != len(jobs) or identity(base) != state or fixture.source_identity() != markers:
        raise ValueError("incomplete or changing source identity")
    if any(fixture.binary_hash(path) != hashes[name] for name, path in paths.items()):
        raise ValueError("changing executable identity")
    if fixture.affinity() != mask:
        raise ValueError("final affinity changed")
    fixture.record({"type": "complete", "samples": count, "binaries_sha256": hashes})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(json.dumps({"type": "refused", "category": type(error).__name__}), flush=True)
        sys.exit(1)
