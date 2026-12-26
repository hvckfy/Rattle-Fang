"""Strict exact radix comparison arm, primary-only native proof and retained image."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import check_proof_graph as gate

COUNTS = (2, 50, 200, 1000)
DEPTHS = (0, 4, 16)
SCAN_OPS = dict(zip(COUNTS, (8192, 2048, 512, 128)))
CASES = {
    "literal": (200, 1), "param": (200, 1), "wild": (200, 2),
    "404": (404, 0), "405": (405, 0), "reader": (200, 1),
    "reader-other": (200, 1), "callback-error": (409, 1),
    "logged": (200, 1), "logged-miss": (404, 0), "preflight": (204, 0),
    "preflight-miss": (404, 0), "first": (200, None), "last": (200, None),
}
LOG = {"logged", "logged-miss", "preflight", "preflight-miss"}
NAME = re.compile(r"fang::[A-Za-z0-9_:]+")
PREFIX = "fang::routing::dispatch_bench::"
BENCH = {PREFIX + f"router_dispatch_bench_{n}": n for n in COUNTS}
NATIVE = PREFIX + "router_dispatch_oracle"
TARGET = "routing_benchmark_primary"
PRIMARY = "routing_benchmark_harness"
IO = "routing_benchmark_io_harness"
LIST = "fang.tests.test-list"
RUNNER = "external/rattle+/bazel/run_tests.sh"
RUNNER_SHA = "cc9234934ca299099b11badacbebc1a77a7721613fcb1aeb4ab3246d301c4ec2"
COMPILER_SHA = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
# Exact production parents: root source of base still matches the actual
# historical 293-member roster; candidate adds exactly six native tests.
ROSTER_BASE = "1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
ROSTER_INDEXED = "974daeb1ef7d3ab68ea3c85b6af1b844d3971cbe"
ROSTERS = {
    ROSTER_INDEXED: {"count": 299, "sha": "8fbf4d412053055ab7b6b17a44e478318d5d3af374f970d1e29a5f1a4964e412",
                     "full_count": 311, "full_sha": "29008e4c97c094cb5238f08fc873261ce3e7d0bb87aee5033ec2b6c17beb76a2"},
}
WIRE = PREFIX + "router_index_wire_receipt"
SETUP = PREFIX + "router_index_setup_receipt"
CROSS_ORACLE = PREFIX + "router_crossover_oracle"
CROSS_WIRE = PREFIX + "router_crossover_wire_receipt"
CROSS_TIMING = PREFIX + "router_crossover_timing"
CROSS_FALLBACK = PREFIX + "router_crossover_fallback_receipt"
CROSS_SETUP = PREFIX + "router_crossover_setup_receipt"
CROSS_NAMES = {CROSS_ORACLE, CROSS_WIRE, CROSS_TIMING, CROSS_FALLBACK, CROSS_SETUP}
DIAGNOSTICS = {NATIVE, *BENCH, WIRE, SETUP, *CROSS_NAMES}
CROSS_PATCHES = (
    ("    fn build(entries: &[Entry]) -> Option<Box<Self>> {\n        if entries.len() < RADIX_MIN_ENTRIES || entries.len() > RADIX_BUILD_LIMIT { return None; }", "    fn build(entries: &[Entry]) -> Option<Box<Self>> {\n        Self::build_minimum(entries, RADIX_MIN_ENTRIES)\n    }\n\n    // Private diagnostic minimum; the production builder always uses the existing guard.\n    fn build_minimum(entries: &[Entry], minimum: usize) -> Option<Box<Self>> {\n        if entries.len() < minimum || entries.len() > RADIX_BUILD_LIMIT { return None; }"),
    ("    pub fn build(mut self) -> Result<Router, RequestError> {\n        let mut routes = self.entries;", "    pub fn build(self) -> Result<Router, RequestError> {\n        self.build_index_minimum(Some(RADIX_MIN_ENTRIES))\n    }\n\n    // The test-only child can choose construction policy before build. The\n    // ordinary public builder above always uses the original minimum.\n    fn build_index_minimum(mut self, minimum: Option<usize>) -> Result<Router, RequestError> {\n        let mut routes = self.entries;"),
    ("        let winner_index = WinnerIndex::build(&entries);", "        let winner_index = match minimum {\n            None => None,\n            Some(n) if n == RADIX_MIN_ENTRIES => WinnerIndex::build(&entries),\n            Some(n) => WinnerIndex::build_minimum(&entries, n),\n        };"),
)
SCRIPT_SHA = "9b5ba92e7322e7d399e609c77af4948855fa987afb2bc7853c6b7f3cc6d6cbdc"
PINS = ["bazel=9.3.1", "rattle=3237c1496bb7566637d2bacf51c67d8c984d4e56"]
SCOPE = {
    "BUILD.bazel", "src/routing.rt", "src/routing/dispatch_bench.rt",
    "tests/route_dispatch/primary.bzl", "tests/route_dispatch/check.py",
    "tests/route_dispatch/test_check.py",
}
EXTRA_SOURCE = {"tests/check_proof_graph.py", "tests/BUILD.bazel", "tests/exchange.rt",
                "MODULE.bazel", ".bazelversion"}
SOURCE_SECTIONS = ("src", "specs", "lemmas", "proofs")
ROUTING_APPEND = "\n#[cfg(test)]\nmod dispatch_bench;\n"
BUILD_LOAD = "load(\"//tests:route_dispatch/primary.bzl\", \"router_primary_test\")\n"
BUILD_APPEND = "\nrattle_test(\n    name = \"routing_benchmark\",\n    crate = \":fang\",\n    o3 = True,\n    fallback = False,\n    tags = [\"manual\"],\n    timeout = \"long\",\n    args = [\"180\"],\n)\n\nrouter_primary_test(\n    name = \"routing_benchmark_primary\",\n    original = \":routing_benchmark\",\n    tags = [\"manual\"],\n    timeout = \"long\",\n)\n"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=120)


def read_limited(path, limit, allow_empty=False):
    require(path.is_file() and not path.is_symlink(), "invalid regular evidence file")
    size = path.stat().st_size
    require((allow_empty or size > 0) and size <= limit, "evidence file size out of bounds")
    raw = path.read_bytes()
    require(len(raw) == size, "changed evidence file size")
    return raw


def prebuild_clean():
    require(git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching", "-z") == b"",
            "expected fully pristine source checkout before Bazel")


def crossover_router(old):
    # Exact corrected parent dispatcher, exact three private construction
    # refactors, no modification to any request-path function or threshold.
    require(hashlib.sha1(f"blob {len(old)}\0".encode()+old).hexdigest()=="abc0d1e5d55cd8fc5aae655efdab7773d4622455",
            "wrong exact original corrected dispatcher")
    for before, after in CROSS_PATCHES:
        left, right = before.encode("utf-8"), after.encode("utf-8")
        require(old.count(left)==1, "wrong exact construction-policy patch site")
        old=old.replace(left,right,1)
    return old+ROUTING_APPEND.encode("utf-8")


def exact_source_inventory(head, base, expected_tree):
    require(all(re.fullmatch(r"[0-9a-f]{40}", x) is not None for x in (head, base, expected_tree))
            and head != base and base in ROSTERS, "arm needs exact overlay HEAD/tree and roster-pinned production parent")
    require(git("rev-parse", "HEAD").decode().strip() == head
            and git("rev-parse", base + "^{commit}").decode().strip() == base
            and git("rev-list", "--parents", "-n1", head).decode().split() == [head, base]
            and git("rev-parse", head + "^{tree}").decode().strip() == expected_tree,
            "detached exact private overlay HEAD/tree/parent association")
    changed = git("diff", "--name-only", "-z", base, head).decode("utf-8", errors="strict").split("\0")
    require(changed[-1] == "" and set(changed[:-1]) == SCOPE and len(changed[:-1]) == len(SCOPE),
            "arm changes more or less than the test-only overlay scope")
    old_router = git("show", base + ":src/routing.rt")
    old_build = git("show", base + ":BUILD.bazel")
    require(base==ROSTER_INDEXED and (ROOT / "src/routing.rt").read_bytes()==crossover_router(old_router),
            "private crossover overlay changes more than the exact construction selector")
    require(git("rev-parse", base + ":src/routing.rt").decode().strip()=="abc0d1e5d55cd8fc5aae655efdab7773d4622455",
            "wrong exact source arm dispatcher")
    first = old_build.index(b"\n") + 1
    require((ROOT / "BUILD.bazel").read_bytes() == old_build[:first] + BUILD_LOAD.encode("utf-8")
            + old_build[first:] + BUILD_APPEND.encode("utf-8"), "baseline changes existing build targets")
    selected = (*SOURCE_SECTIONS, *sorted(SCOPE | EXTRA_SOURCE))
    # Whole tracked tree must remain unchanged, including any staged paths.
    # Refuse even untracked/ignored root .bazelrc changes after Bazel. Before
    # the first build, the separate pristine guard also requires every
    # untracked/ignored root and source entry to be absent.
    require(git("status", "--porcelain=v1", "--untracked-files=no", "-z") == b"",
            "tracked tree changed during exact benchmark evidence")
    require(git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching", "-z",
                "--", ".bazelrc") == b"", "unexpected root Bazel configuration change")
    # Whole relevant directories, not only known filenames. Isolated Python
    # entrypoints use -B so they cannot create ignored pycache in this scope.
    cleanliness = (*SOURCE_SECTIONS, "tests", ".github/workflows", "BUILD.bazel", "MODULE.bazel", ".bazelversion")
    require(git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching", "-z",
                "--", *cleanliness) == b"", "dirty, untracked or ignored proof/benchmark/test source")
    inventory = {}
    raw = git("ls-tree", "-r", "-z", head, "--", *selected)
    require(raw.endswith(b"\0"), "empty source inventory")
    for entry in raw[:-1].split(b"\0"):
        meta, name = entry.decode("utf-8", errors="strict").split("\t", 1)
        mode, kind, blob = meta.split()
        require(kind == "blob" and mode in ("100644", "100755") and name not in inventory
                and re.fullmatch(r"[0-9a-f]{40}", blob) is not None, "invalid tracked source identity")
        data = read_limited(ROOT / name, 4 * 1024 * 1024)
        framed = f"blob {len(data)}\0".encode("ascii") + data
        require(hashlib.sha1(framed).hexdigest() == blob, "worktree bytes differ from Git object")
        inventory[name] = {"mode": mode, "blob": blob, "bytes": len(data), "sha256": sha(data)}
    require((SCOPE | EXTRA_SOURCE).issubset(inventory), "incomplete baseline source inventory")
    return inventory


def source_roles(inventory):
    roles = [[] for _ in range(3)]
    for p in inventory:
        section = p.split("/", 1)[0]
        if section not in SOURCE_SECTIONS:
            continue
        if section == "src" and p.endswith((".rt", ".rs")): roles[0].append(p)
        elif section in ("specs", "lemmas") and p.endswith(".antt"): roles[1].append(p)
        elif section == "proofs" and p.endswith(".antt"): roles[2].append(p)
        else: raise AssertionError("unexpected source inventory")
    require("src/routing/dispatch_bench.rt" in roles[0], "missing private benchmark source")
    return [sorted(r) for r in roles]


def budget(count, case, mode):
    if mode == "entry-run" or (mode == "body-limits" and case not in ("reader", "reader-other")):
        return 4096, 128
    operations = SCAN_OPS[count]
    return operations, min(256, operations // 4)


def modes(case):
    values = ["winner", "body-limits"]
    if case == "callback-error": values.append("route-policy")
    if case in LOG: values.append("log-label")
    if CASES[case][0] == 200: values.append("entry-run")
    values.append("dispatch")
    return values


def expected_rows(count):
    for depth in DEPTHS:
        for case in CASES:
            for rep in range(6):
                layouts = ("flat", "mounted") if rep % 2 == 0 else ("mounted", "flat")
                for layout in layouts:
                    for mode in modes(case):
                        yield (count, depth, case, layout, mode, rep)


def decimal(word):
    require(re.fullmatch(r"[0-9]{1,19}", word) is not None, "malformed integer")
    return int(word)


def parse_roster(raw):
    require(0 < len(raw) <= 1024 * 1024, "invalid manifest size")
    names = {}
    ids = set()
    for line in raw.decode("utf-8", errors="strict").splitlines():
        words = line.split()
        require(2 <= len(words) <= 4 and re.fullmatch(r"[0-9a-fA-F]+", words[0]) is not None
                and NAME.fullmatch(words[1]) is not None and int(words[0], 16) not in ids and words[1] not in names
                and (len(words) < 3 or words[2] == "panics")
                and (len(words) < 4 or re.fullmatch(r"[0-9a-fA-F]+", words[3]) is not None),
                "malformed, ignored or duplicate native manifest entry")
        ids.add(int(words[0], 16))
        names[words[1]] = words[0]
    required = {NATIVE, *BENCH}
    require(required.issubset(names), "missing router native/measurement names")
    return names


def pinned_roster(raw, base=ROSTER_INDEXED):
    names = parse_roster(raw)
    expected = ROSTERS[base]
    baseline_names = sorted(set(names) - DIAGNOSTICS)
    require(DIAGNOSTICS.issubset(names) and len(baseline_names) == expected["count"]
            and len(names) == expected["full_count"] and sha(json_bytes(baseline_names)) == expected["sha"]
            and sha(json_bytes(sorted(names))) == expected["full_sha"],
            "actual configured manifest differs from exact 299-member candidate plus twelve private diagnostics")
    return names


# Bazel 9.3.1 emits BuildComplete separately from the terminal test
# notifier. The notifier's own target/executed sequence is fixed; the
# BuildComplete event may be before or after it. Treat other terminal-
# looking rows as refusals, not unrelated progress.
BAZEL_PROGRESS = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
BAZEL_BUILD_OK = re.compile(r"INFO: Build completed successfully, [1-9]\d* total actions?")
BAZEL_TARGET_OK = re.compile(r"//:" + re.escape(TARGET) + r"[ \t]+PASSED in [0-9]+(?:[.][0-9]+)?s")
BAZEL_EXECUTED_OK = "Executed 1 out of 1 test: 1 test passes."
BAZEL_STATUS_HINT = re.compile(r"\bBuild[ \t]+(?:complet(?:e|ed|ion)|did[ \t]+not[ \t]+complete|fail(?:ed|ure)|finish(?:ed)?)\b"
                               r"|\bExecuted\b|\bFinished[ \t]+with\b", re.IGNORECASE)
BAZEL_TARGET_HINT = re.compile(BAZEL_PROGRESS + r"(?:(?:INFO|ERROR|WARNING):[ \t]*)?"
                               r"(?:(?:@{1,2}[^ \t]+)?//|(?:PASS|PASSED|FAIL|FAILED|TIMEOUT|FLAKY|SKIPPED)\b)",
                               re.IGNORECASE)
BAZEL_TEST_LOG_HINT = re.compile(r"^[ \t]+/[^\r\n]*/testlogs/[^\r\n]*test[.]log[ \t]*$")


def terminal_inventory(text, target="//:" + TARGET):
    accepted_target = re.compile(re.escape(target) + r"[ \t]+PASSED in [0-9]+(?:[.][0-9]+)?s")
    statuses = []
    for line in text.split("\n"):
        if BAZEL_BUILD_OK.fullmatch(line):
            statuses.append("build-ok")
        elif accepted_target.fullmatch(line):
            statuses.append("target-passed")
        elif line == BAZEL_EXECUTED_OK:
            statuses.append("executed-one-pass")
        elif (BAZEL_STATUS_HINT.search(line) or BAZEL_TARGET_HINT.match(line)
              or BAZEL_TEST_LOG_HINT.fullmatch(line)):
            raise AssertionError("unexpected, malformed or contradictory Bazel terminal row")
    return statuses


def bazel_terminal(build_raw, native_raw, count):
    require(0 < len(build_raw) <= 4 * 1024 * 1024 and 0 < len(native_raw) <= 4 * 1024 * 1024,
            "missing actual baseline build/native log")
    build = build_raw.decode("utf-8", errors="strict")
    native = native_raw.decode("utf-8", errors="strict")
    for text in (build, native):
        require(not re.search(BAZEL_PROGRESS + r"(?:ERROR:|fatal\b|panic(?:ked)?\b|internal compiler error\b|segmentation fault\b|killed\b)",
                              text, re.MULTILINE | re.IGNORECASE),
                "unsafe actual baseline build/native result")
    require(terminal_inventory(build) == ["build-ok"],
            "wrong exact complete build terminal result")
    terminals = terminal_inventory(native)
    require(terminals in (["build-ok", "target-passed", "executed-one-pass"],
                          ["target-passed", "executed-one-pass", "build-ok"])
            and len(re.findall(BAZEL_PROGRESS + r"\d+ passed, \d+ failed[^\n]*$", native, re.MULTILINE)) == 1
            and len(re.findall(BAZEL_PROGRESS + r"(?:ok|failed|ignored|skipped)\b[^\n]*$", native,
                               re.MULTILINE | re.IGNORECASE)) == count,
            "wrong exact complete uncached native terminal result")
    return {"build_exit": 0, "native_exit": 0, "build_log_sha256": sha(build_raw),
            "build_log_bytes": len(build_raw), "native_log_sha256": sha(native_raw),
            "native_test_count": count, "bazel_executed": "1 out of 1", "cached_native": False}


def cpu_set(raw):
    require(re.fullmatch(r"[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*", raw) is not None
            and len(raw) <= 256, "invalid CPU mask")
    result = []
    for part in raw.split(","):
        left, sep, right = part.partition("-")
        a, b = int(left), int(right) if sep else int(left)
        require(0 <= a <= b <= 4095 and (not result or a > result[-1]), "non-canonical CPU mask")
        result.extend(range(a, b + 1))
    require(bool(result), "empty CPU mask")
    return result


def normalized_native(raw):
    require(0 < len(raw) <= 4 * 1024 * 1024, "invalid measurement log size")
    text = raw.decode("utf-8", errors="strict")
    begin = list(re.finditer(r"^=+ Test output for //:routing_benchmark_primary:$", text, re.MULTILINE))
    end = list(re.finditer(r"^=+$", text, re.MULTILINE))
    require(len(begin) == len(end) == 1 and begin[0].end() < end[0].start(), "missing complete native envelope")
    lines = text[begin[0].end():end[0].start()].splitlines()
    require(len(lines) > 3 and lines[0] == "" and lines[1].startswith("ROUTER_EXEC "),
            "missing primary-only execution receipt")
    return ("\n".join(lines[1:]) + "\n").encode("utf-8")


def native_samples(raw, names, expected_hashes, host_cpus):
    require(0 < len(raw) <= 4 * 1024 * 1024, "invalid normalized log size")
    lines = raw.decode("utf-8", errors="strict").splitlines()
    require(len(lines) > 2 and lines[-1] == f"{len(names)} passed, 0 failed", "wrong native terminal count")
    w = lines[0].split()
    require(len(w) == 9 and w[0] == "ROUTER_EXEC" and w[1] == "_main"
            and w[4:7] == expected_hashes and w[7:] == ["primary-only", "180"],
            "detached native primary, roster or runner receipt")
    permitted = cpu_set(w[2])
    actual = cpu_set(w[3])
    require(actual == permitted[:1] and set(permitted).issubset(host_cpus), "wrong pinned diagnostic CPU")
    wanted = {k for n in COUNTS for k in expected_rows(n)}
    rows, order, pending, selected = {}, [], [], {}
    ran = []
    for line in lines[1:-1]:
        if line.startswith("ROUTER_SAMPLE "):
            w = line.split()
            require(len(w) == 11, "bad sample framing")
            count, depth, rep, operations, warmup, nanos, checksum = map(
                decimal, (w[1], w[2], w[6], w[7], w[8], w[9], w[10]))
            case, layout, mode = w[3:6]
            key = count, depth, case, layout, mode, rep
            require(key in wanted and key not in rows and (operations, warmup) == budget(count, case, mode)
                    and nanos > 0 and checksum % operations == 0, "invalid, missing or duplicate sample role")
            rows[key] = {"elapsed_ns": nanos, "operations": operations, "warmup": warmup,
                         "checksum": checksum, "emission_index": len(order)}
            order.append(key)
            pending.append(key)
        else:
            match = re.fullmatch(r"ok[ \t]+(fang::[A-Za-z0-9_:]+)", line)
            require(match is not None, "unexpected native output")
            name = match[1]
            require(len(ran) < len(names) and name == list(names)[len(ran)], "wrong native test roster or emitted order")
            if name in BENCH:
                require(pending == list(expected_rows(BENCH[name])), "samples not in native count/layout/repetition order")
            else:
                require(not pending, "samples not bound to native test")
            pending.clear()
            ran.append(name)
    require(not pending and ran == list(names) and set(rows) == wanted, "incomplete native inventory or matrix")
    for key, row in rows.items():
        count, depth, case, layout, mode, rep = key
        status, ident = CASES[case]
        if ident is None:
            winner_row = rows[count, depth, case, layout, "winner", rep]
            winner = winner_row["checksum"] // winner_row["operations"]
            require(1 <= winner <= count, "invalid hit-position identity")
            stable = count, depth, case, layout
            require(selected.setdefault(stable, winner) == winner, "changed identity across repetitions")
            ident = winner
        expected = {
            "winner": ident, "body-limits": 64 if case == "reader" else 0,
            "dispatch": status * 65536 + (ident if status == 200 else 0),
            "entry-run": 200 * 65536 + ident,
            "route-policy": int(layout == "mounted"), "log-label": 1,
        }[mode]
        require(row["checksum"] == expected * row["operations"], "wrong selected response or route receipt")
    return {"permitted_cpus": permitted, "pinned_cpu": actual[0], "native_order": ran,
            "samples": [{"count": k[0], "depth": k[1], "case": k[2], "layout": k[3], "mode": k[4],
                         "repetition": k[5], **rows[k]} for k in order]}

def exact_native_only(raw, names, expected_hashes, host_cpus):
    require(0 < len(raw) <= 4 * 1024 * 1024, "invalid native-only log size")
    lines = raw.decode("utf-8", errors="strict").splitlines()
    require(len(lines) == len(names) + 2 and lines[-1] == f"{len(names)} passed, 0 failed",
            "wrong exact complete native-only terminal")
    tags = lines[0].split()
    require(len(tags) == 9 and tags[:2] == ["ROUTER_EXEC", "_main"]
            and tags[4:7] == expected_hashes and tags[7:] == ["primary-only", "180"],
            "detached actual primary invocation")
    permitted, actual = cpu_set(tags[2]), cpu_set(tags[3])
    require(actual == permitted[:1] and set(permitted).issubset(host_cpus),
            "wrong actual native-only pinned affinity")
    ran = []
    for line in lines[1:-1]:
        match = re.fullmatch(r"ok[ \t]+(fang::[A-Za-z0-9_:]+)", line)
        require(match is not None, "unexpected timed/ignored/failing native output")
        ran.append(match[1])
    require(ran == list(names), "native-only execution does not match exact ordered configured manifest")
    return {"permitted_cpus": permitted, "pinned_cpu": actual[0], "native_order": ran, "samples": []}


def ordinary_receipt(raw, target, names=None):
    text = raw.decode("utf-8", errors="strict")
    require(target in ("//:protocol_test", "//tests:exchange_loopback_test")
            and not re.search(BAZEL_PROGRESS + r"(?:ERROR:|fatal\b|panic(?:ked)?\b|internal compiler error\b|segmentation fault\b|killed\b)",
                              text, re.MULTILINE | re.IGNORECASE), "ordinary independent native diagnostic refused")
    terminals = terminal_inventory(text, target)
    require(terminals in (["build-ok", "target-passed", "executed-one-pass"],
                          ["target-passed", "executed-one-pass", "build-ok"]), "wrong ordinary uncached Bazel terminal")
    begin = list(re.finditer(r"^=+ Test output for " + re.escape(target) + r":$", text, re.MULTILINE))
    end = list(re.finditer(r"^=+$", text, re.MULTILINE))
    require(len(begin) == len(end) == 1 and begin[0].end() < end[0].start(), "missing exact ordinary native envelope")
    lines = text[begin[0].end():end[0].start()].splitlines()
    require(lines and lines[0] == "", "malformed ordinary native output")
    if names is None:
        require(lines == ["", "exited with 0"], "exchange native program refused")
    else:
        require(len(lines) == len(names) + 2 and lines[-1] == f"{len(names)} passed, 0 failed", "ordinary native count differs")
        ran = []
        for line in lines[1:-1]:
            match = re.fullmatch(r"ok[ \t]+(fang::[A-Za-z0-9_:]+)", line)
            require(match is not None, "ordinary native result refused")
            ran.append(match[1])
        require(ran == list(names), "ordinary complete manifest execution differs")
    output = ("\n".join(lines[1:]) + "\n").encode()
    return {"target": target, "log_sha256": sha(raw), "log_bytes": len(raw), "uncached": True,
            "normalized_sha256": sha(output), "count": 1 if names is None else len(names)}, output


def wanted_chains(roles):
    wanted = gate.chains(*roles, harness=PRIMARY)
    # Scope -O3 to the exact plain benchmark verdict; keep production and
    # every other chain's flag predicates unchanged.
    gate.PLAIN = gate.PLAIN | {"-O3"}
    gate.ALLOWED = {k: flags | ({"-O3"} if k == "verdict" else set()) for k, flags in gate.ALLOWED.items()}
    last = wanted["tests"][-1]
    require(last.output == PRIMARY + ".verdict", "wrong harness role")
    wanted["tests"] = (*wanted["tests"][:-1], last._replace(plain=last.plain + ("-O3",)))
    return wanted


def artifact(graph, path):
    return graph.only_artifact(str(path), "exact configured router evidence")


def maker(graph, identifier, owner, mnemonic):
    action = graph.only_producer(identifier, "exact router evidence")
    require(graph.owner(action) == owner and action["mnemonic"] == mnemonic, "wrong configured evidence producer")
    return action


def exact_publication(graph, directory, name):
    owner = "//:" + name
    verdict = artifact(graph, directory / (name + ".verdict"))
    output = artifact(graph, directory / name)
    checked = maker(graph, verdict, owner, "RattleVerdict")
    publish = maker(graph, output, owner, "RattlePublish")
    require(verdict != output and [int(x) for x in publish["outputIds"]] == [output]
            and graph.inputs(publish) == {verdict} and publish["targetId"] == checked["targetId"]
            and graph.arguments(publish) == ["/bin/bash", "-c", 'cp "$1" "$2"', "",
                                              graph.paths[verdict], graph.paths[output]],
            "detached or alternate native publication")
    competing = {i for i in graph.producers if PurePosixPath(graph.paths[i]).name == name}
    require(competing == {output}, "competing native publication")
    return verdict, output, publish


def exact_test_list(graph, directory, compiler, sources):
    path = directory / LIST
    listing = artifact(graph, path)
    action = maker(graph, listing, "//:fang.tests", "RattleTestList")
    repository = PurePosixPath(graph.paths[compiler]).parent
    interfaces = [repository / "library" / crate / (crate + ".rti") for crate in ("core", "std")]
    codegen = [repository / "library" / crate / (crate + ".rtc") for crate in ("core", "std")]
    expected = [graph.paths[compiler], "test-list", "--crate-name", "fang", "--tests",
                "--threads", "1", "--output", str(path)]
    expected += [word for p in interfaces for word in ("--interface", str(p))]
    expected += [word for p in codegen for word in ("--codegen-interface", str(p))]
    expected += ["src/lib.rt"]
    require(graph.arguments(action) == expected and [int(x) for x in action["outputIds"]] == [listing],
            "wrong exact test-list source-step command")
    source_ids = {artifact(graph, p) for p in sources}
    require(all(i not in graph.producers for i in source_ids), "generated replacement of tracked test-list source")
    dependency_ids = set()
    for crate, interface, layout in zip(("core", "std"), interfaces, codegen):
        ids = (artifact(graph, interface), artifact(graph, layout))
        owner = f"@@rattle+//library/{crate}:{crate}"
        produced = maker(graph, ids[0], owner, "RattleInterface")
        require(graph.only_producer(ids[1], "exact dependency layout") is produced
                and set(map(int, produced["outputIds"])) == set(ids), "detached test-list dependency interface")
        dependency_ids.update(ids)
    require(graph.inputs(action) == source_ids | dependency_ids | {compiler},
            "test-list source/dependency input closure is not exact")
    return listing, action


def exact_writer(graph, directory, name):
    output = artifact(graph, directory / (name + ".sh"))
    action = maker(graph, output, "//:" + name, "FileWrite")
    require([int(x) for x in action["outputIds"]] == [output] and not graph.inputs(action),
            "detached generated wrapper")
    return output, action


def reachable_inputs(graph, action):
    # A configured TestRunner may refer to a runfiles tree/manifest as well as
    # direct artifacts. Resolve the real nested input and producer closure.
    seen, visited, pending = set(), set(), list(graph.inputs(action))
    while pending:
        ident = pending.pop()
        require(ident in graph.paths, "unknown runfiles input")
        if ident in seen:
            continue
        seen.add(ident)
        for previous in graph.producers.get(ident, []):
            token = id(previous)
            if token not in visited:
                visited.add(token)
                pending.extend(graph.inputs(previous))
    return seen


def exact_primary_runfiles(graph, directory, test_action, bound):
    # Bazel 9.3.1 TestActionBuilder directly consumes the configured
    # executable's RunfilesTree artifact. RunfilesSupport creates its sole
    # RunfilesTreeAction from runfiles.getArtifacts() plus manifests.
    path = directory / (TARGET + ".sh.runfiles")
    tree = artifact(graph, path)
    action = maker(graph, tree, "//:" + TARGET, "RunfilesTree")
    direct = graph.inputs(action)
    require(tree in graph.inputs(test_action) and list(map(int, action["outputIds"])) == [tree]
            and bound.issubset(direct), "detached exact configured runfiles tree or direct artifact")
    require(bound.issubset(reachable_inputs(graph, test_action)), "detached configured primary-only test runfiles")
    return tree, action, sorted(direct)


def graph_bindings(value, wanted, roles):
    found = gate.check(value, wanted)
    graph = gate.Graph(value)
    verdict_paths = [p for p in graph.paths.values()
                     if re.fullmatch(r"bazel-out/[^/]+/bin/" + PRIMARY + r"[.]verdict", p)]
    require(len(verdict_paths) == 1, "wrong configured native verdict directory")
    directory = PurePosixPath(verdict_paths[0]).parent
    verdict, primary, publisher = exact_publication(graph, directory, PRIMARY)
    compiler = artifact(graph, graph.arguments(graph.only_producer(verdict, "primary verdict"))[0])
    # IO is a configured runfile only, never accepted as execution evidence.
    # Its optional pinned compiler shortcut is not permitted in the primary chain.
    io_verdict, io, io_publisher = exact_publication(graph, directory, IO)
    listing, list_action = exact_test_list(graph, directory, compiler, roles[0])
    original, _ = exact_writer(graph, directory, "routing_benchmark")
    wrapper, _ = exact_writer(graph, directory, TARGET)
    runner = artifact(graph, RUNNER)
    require(runner not in graph.producers, "unexpected generated pinned runner")
    testlog_path = directory.parent / "testlogs" / TARGET / "test.log"
    testlog = artifact(graph, testlog_path)
    test_action = maker(graph, testlog, "//:" + TARGET, "TestRunner")
    bound = {primary, io, listing, original, wrapper, runner}
    tree, tree_action, direct_runfiles = exact_primary_runfiles(graph, directory, test_action, bound)

    record = {"directory": str(directory),
              "artifacts": {k: {"id": a, "path": graph.paths[a]} for k, a in
                  {"verdict": verdict, "primary": primary, "io_verdict": io_verdict, "io": io,
                   "listing": listing, "original_wrapper": original, "primary_wrapper": wrapper,
                   "runner": runner, "test_log": testlog, "compiler": compiler, "runfiles_tree": tree}.items()},
              "test_runner": {"owner": graph.owner(test_action), "mnemonic": test_action["mnemonic"],
                              "outputs": sorted(map(int, test_action["outputIds"])),
                              "direct_inputs": sorted(graph.inputs(test_action)),
                              "reachable_runfile_ids": sorted(bound)},
              "runfiles_tree": {"owner": graph.owner(tree_action), "mnemonic": tree_action["mnemonic"],
                                "direct_inputs": direct_runfiles, "output_id": tree},
              "test_list_inputs": sorted(graph.inputs(list_action)),
              "test_list_arguments_sha256": gate.digest(graph.arguments(list_action)),
              "primary_publish_arguments_sha256": gate.digest(graph.arguments(publisher)),
              "io_publish_arguments_sha256": gate.digest(graph.arguments(io_publisher)),
              "io_executed": False, "ordinary_wrapper_executed_here": False}
    selected = [graph.only_producer(x["output"]["id"], "proof chain")
                for chain in found["chains"].values() for x in chain]
    selected.extend((publisher, io_publisher, list_action))
    return found, graph, record, {id(x) for x in selected}


def safe_path(path):
    require(path and not path.startswith("/") and len(path) <= 8192
            and re.fullmatch(r"[A-Za-z0-9_+./@~:%=,()#-]+", path) is not None
            and all(part not in ("", ".", "..") for part in path.split("/")),
            "unsafe graph path for public projection")
    return path


def safe_word(word):
    if word in ("", "/bin/bash", "-c", 'cp "$1" "$2"'):
        return word
    require(len(word) <= 8192 and re.fullmatch(r"[A-Za-z0-9_+./@~:%=,()#-]+", word) is not None
            and not word.startswith("/") and ".." not in word.split("/"), "unsafe selected graph argument")
    return word


def project(value, graph, selected):
    # Retain ALL artifact paths, producer identities and input-set relations,
    # including competing outputs. Keep arguments only of the checked chains
    # and exact test-list/publication roles, after expanding paramfiles and
    # refusing unexpected absolute/opaque values. Never retain action env.
    for path in graph.paths.values():
        safe_path(path)
    paths = []
    for row in value["pathFragments"]:
        safe_path(row["label"])
        paths.append({k: row[k] for k in ("id", "label", "parentId") if k in row})
    targets = []
    for row in value["targets"]:
        require(re.fullmatch(r"[A-Za-z0-9_+./@:~%#()-]+", row["label"]) is not None, "unsafe graph target")
        targets.append({"id": row["id"], "label": row["label"]})
    actions = []
    for action in value["actions"]:
        require(re.fullmatch(r"[A-Za-z0-9_+-]+", action["mnemonic"]) is not None, "unsafe graph mnemonic")
        row = {k: action[k] for k in ("targetId", "mnemonic", "outputIds", "inputDepSetIds") if k in action}
        if id(action) in selected:
            row["arguments"] = [safe_word(word) for word in graph.arguments(action)]
        actions.append(row)
    return {"pathFragments": paths,
            "artifacts": [{k: row[k] for k in ("id", "pathFragmentId", "isTreeArtifact") if k in row}
                          for row in value["artifacts"]],
            "targets": targets,
            "depSetOfFiles": [{k: row[k] for k in ("id", "directArtifactIds", "transitiveDepSetIds") if k in row}
                              for row in value.get("depSetOfFiles", [])],
            "actions": actions}


def configured_bytes(path, alias, limit, allow_empty=False):
    actual = ROOT / path
    raw = read_limited(actual, limit, allow_empty)
    require(alias.is_file() and not alias.is_symlink() and actual.samefile(alias)
            and actual.parent.resolve(strict=True) == alias.parent.resolve(strict=True),
            "detached configured materialized output")
    return raw


def elf64_amd64(raw):
    require(len(raw) >= 64 and raw[:7] == b"\x7fELF\x02\x01\x01", "not a regular ELF64 LE executable")
    kind, machine, version, entry = struct.unpack_from("<HHIQ", raw, 16)
    require(kind in (2, 3) and machine == 62 and version == 1 and entry != 0, "wrong native ELF machine/type/entry")


def pinned_compiler(record):
    path = Path(record["artifacts"]["compiler"]["path"])
    directory = Path(record["directory"])
    require(re.fullmatch(re.escape(str(directory)) + r"/external/rattle[^/]*/rattle", str(path)) is not None,
            "wrong exact configured compiler materialization path")
    actual = ROOT / path
    alias = ROOT / "bazel-bin" / path.relative_to(directory)
    setup = Path(__import__("os").environ["RATTLE_WORKSPACE"]) / "build/rattle"

    def regular_digest(file):
        require(file.is_file() and not file.is_symlink() and 0 < file.stat().st_size <= 512 * 1024 * 1024,
                "invalid physical compiler file")
        before = file.stat()
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = file.stat()
        require((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) ==
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns), "changed physical compiler")
        return {"sha256": digest, "bytes": before.st_size}

    require(alias.is_file() and not alias.is_symlink() and actual.samefile(alias), "detached compiler output alias")
    configured, original = regular_digest(actual), regular_digest(setup)
    require(configured == original and configured["sha256"] == COMPILER_SHA, "wrong actual pinned compiler bytes")
    return {"configured": configured, "setup_bootstrapped": original}


def materialized(record):
    directory = Path(record["directory"])
    configured = ROOT / directory
    alias = ROOT / "bazel-bin"
    artifacts = record["artifacts"]
    require(configured.resolve(strict=True) == alias.resolve(strict=True), "wrong configured Bazel output directory")
    data = {}
    for key in ("verdict", "primary", "io_verdict", "io", "listing", "original_wrapper", "primary_wrapper"):
        path = Path(artifacts[key]["path"])
        data[key] = configured_bytes(path, alias / path.name, 256 * 1024 * 1024,
                                     allow_empty=key in ("io_verdict", "io"))
    require(data["primary"] == data["verdict"], "primary executable differs from its proved verdict")
    elf64_amd64(data["primary"])
    require(data["io"] == data["io_verdict"], "configured unexecuted IO differs from its publication")
    if data["io"]:
        elf64_amd64(data["io"])
    expected_original = ('#!/bin/sh\nexec ../rattle+/bazel/run_tests.sh '
        + PRIMARY + ' ' + IO + ' ' + LIST + ' "$@"\n').encode("utf-8")
    require(data["original_wrapper"] == expected_original and sha(data["primary_wrapper"]) == SCRIPT_SHA,
            "wrong actual original/primary-only wrapper bytes")
    runner_source = Path(__import__("os").environ["RATTLE_WORKSPACE"]) / "bazel/run_tests.sh"
    data["runner"] = read_limited(runner_source, 1024 * 1024)
    require(sha(data["runner"]) == RUNNER_SHA, "wrong actual pinned Rattle runner bytes")

    runfiles = configured / (TARGET + ".sh.runfiles")
    main = runfiles / "_main"
    mapping = {
        "_main/" + PRIMARY: configured / PRIMARY,
        "_main/" + IO: configured / IO,
        "_main/" + LIST: configured / LIST,
        "_main/routing_benchmark.sh": configured / "routing_benchmark.sh",
        "_main/" + TARGET + ".sh": configured / (TARGET + ".sh"),
        "rattle+/bazel/run_tests.sh": runner_source,
    }
    require(main.is_dir(), "missing actual configured primary runfiles tree")
    for relative, expected in mapping.items():
        actual = runfiles / relative
        require(actual.is_file() and actual.samefile(expected), "detached actual primary runfile")
    # Keep only verified relative runfile bindings, never absolute local manifest paths.
    runfile_record = {key: ("pinned-rattle/bazel/run_tests.sh" if path == runner_source
                            else str(directory / path.name)) for key, path in sorted(mapping.items())}

    logpath = Path(artifacts["test_log"]["path"])
    logalias = ROOT / "bazel-testlogs" / TARGET / "test.log"
    testlog = configured_bytes(logpath, logalias, 4 * 1024 * 1024)
    return data, runfile_record, testlog


def testlog_native(raw):
    # Bazel's test.log has its own test-launch preamble. Only the exact native
    # suffix beginning at the unique execution receipt can be retained.
    require(0 < len(raw) <= 4 * 1024 * 1024, "invalid configured test.log size")
    text = raw.decode("utf-8", errors="strict")
    matches = list(re.finditer(r"^ROUTER_EXEC ", text, re.MULTILINE))
    require(len(matches) == 1, "missing or repeated configured primary-only invocation receipt")
    return ("\n".join(text[matches[0].start():].splitlines()) + "\n").encode("utf-8")


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proof-graph", type=Path, required=True)
    parser.add_argument("--native-log", type=Path, required=True)
    parser.add_argument("--ordinary-log", type=Path, required=True)
    parser.add_argument("--exchange-log", type=Path, required=True)
    parser.add_argument("--tree", required=True)
    parser.add_argument("--build-log", type=Path, required=True)
    parser.add_argument("--host-cpus", type=Path, required=True)
    parser.add_argument("--host-info", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--toolchain", action="append", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    require(args.toolchain == PINS, "unexpected toolchain pins")
    source = exact_source_inventory(args.head, args.base, args.tree)
    roles = source_roles(source)
    raw = read_limited(args.proof_graph, 256 * 1024 * 1024)
    value = json.loads(raw.decode("utf-8", errors="strict"))
    wanted = wanted_chains(roles)
    found, graph, bindings, selected = graph_bindings(value, wanted, roles)
    projected = project(value, graph, selected)
    replayed, _, replayed_bindings, _ = graph_bindings(projected, wanted, roles)
    require(replayed == found and replayed_bindings == bindings, "sanitized graph is not independently replayable")
    projection = json_bytes(projected)
    compiler_bytes = pinned_compiler(bindings)
    data, runfiles, actual_log = materialized(bindings)
    raw_console = read_limited(args.native_log, 4 * 1024 * 1024)
    normalized = normalized_native(raw_console)
    require(normalized == testlog_native(actual_log), "native console differs from actual configured test.log")
    host_cpus_raw = read_limited(args.host_cpus, 256)
    host = cpu_set(host_cpus_raw.decode("ascii").strip())
    host_info = read_limited(args.host_info, 32 * 1024)
    kernel = read_limited(args.kernel, 256)
    names = pinned_roster(data["listing"], args.base)
    terminal = bazel_terminal(read_limited(args.build_log, 4 * 1024 * 1024), raw_console, len(names))
    hashes = [sha(data[k]) for k in ("primary", "listing", "runner")]
    results = exact_native_only(normalized, names, hashes, host)
    ordinary, ordinary_normalized = ordinary_receipt(read_limited(args.ordinary_log, 4 * 1024 * 1024),
                                                       "//:protocol_test", names)
    exchange, exchange_normalized = ordinary_receipt(read_limited(args.exchange_log, 4 * 1024 * 1024),
                                                      "//tests:exchange_loopback_test")
    # No public output before every actual role is checked.
    record = gate.whole_record(found, raw, args.head, args.base, args.toolchain, gate.checked_out())
    record["graph_projection_sha256"] = sha(projection)
    record["source_inventory_sha256"] = sha(json_bytes(source))
    record["native_only"] = True
    record["comparison_arm"] = "base" if args.base == ROSTER_BASE else "indexed"
    record["compiled_overlay_tree"] = args.tree
    record["ordinary"] = ordinary
    record["exchange"] = exchange
    record["host"] = {"cpu_sha256": sha(host_info), "kernel_sha256": sha(kernel),
                      "cpu_mask_sha256": sha(host_cpus_raw)}
    record["native"] = bindings | runfiles_record(data, runfiles, actual_log, raw_console, normalized, results, host)
    record["native"]["compiler_materialized"] = compiler_bytes
    record["native"]["terminal"] = terminal
    record["native"]["base_roster_sha256"] = ROSTERS[args.base]["sha"]
    record["native"]["native_inventory_sha256"] = ROSTERS[args.base]["full_sha"]
    record["samples"] = results["samples"]
    evidence = args.evidence
    require(evidence.is_dir() and not evidence.is_symlink() and not any(evidence.iterdir()), "unclean evidence directory")
    (evidence / "receipt.json").write_bytes(json_bytes(record))
    (evidence / "source-inventory.json").write_bytes(json_bytes(source))
    (evidence / "selected-graph.json").write_bytes(projection)
    (evidence / "native-normalized.log").write_bytes(normalized)
    (evidence / "ordinary-normalized.log").write_bytes(ordinary_normalized)
    (evidence / "exchange-normalized.log").write_bytes(exchange_normalized)
    (evidence / "cpu.txt").write_bytes(host_info)
    (evidence / "kernel.txt").write_bytes(kernel)
    (evidence / "host-cpus.txt").write_bytes(host_cpus_raw)
    for name in ("primary", "verdict", "listing", "runner", "original_wrapper", "primary_wrapper", "io", "io_verdict"):
        (evidence / (name + ".bin")).write_bytes(data[name])


def runfiles_record(data, runfiles, log, console, normalized, samples, host):
    return {"runfiles": runfiles, "files": {k: {"bytes": len(v), "sha256": sha(v)} for k, v in data.items()},
            "test_log_sha256": sha(log), "test_log_bytes": len(log),
            "console_sha256": sha(console), "console_bytes": len(console),
            "normalized_sha256": sha(normalized), "normalized_bytes": len(normalized),
            "native_order": samples["native_order"], "count": len(samples["native_order"]),
            "host_cpus": host, "permitted_cpus": samples["permitted_cpus"], "pinned_cpu": samples["pinned_cpu"],
            "invocation": {"runner": "pinned run_tests.sh", "primary": PRIMARY, "io_argument": PRIMARY,
                           "manifest": LIST, "native_timeout_seconds": 180, "all_manifest_entries": True}}


if __name__ == "__main__":
    main()
