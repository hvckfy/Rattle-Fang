"""Hosted exact conditional H1/H2 proof -> image -> publication witness.

Reuse the canonical pinned logic/source metadata and action graph resolver
from the JOSE checker (also used by the independent readiness graph lane).
The optional HTTPS variants have their own explicit source and proof roles.
No compiler command line or raw graph is published.
"""
import argparse
import collections
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import stat
import subprocess

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent
ROOT = PACKAGE.parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


shared = load("pinned_conditional_graph", PACKAGE.parent / "fang-jose/ci/check_verdict.py")
ledger = load("exact_https_ledger", HERE / "check_ledger.py")
Graph, require, REPO = shared.Graph, shared.require, shared.REPO
flag_value, values, forbidden = shared.flag_value, shared.values, shared.forbidden
logic_root_specs, PINNED_LOGIC_SOURCES = shared.logic_root_specs, shared.PINNED_LOGIC_SOURCES
STD_CRATES, STD_DIRECT = shared.STD_CRATES, shared.STD_DIRECT
STD_UNPROVED, STD_CONST_EVAL = shared.STD_UNPROVED, shared.STD_CONST_EVAL
PROOF_SHORTCUTS = shared.PROOF_SHORTCUTS
logic_witness = load("https_logic_witness", HERE / "check_logic.py")
std_inventory = load("https_std_inventory", HERE / "pinned_std.py")
negative_controls = load("https_graph_controls", HERE / "check_controls.py")
TARGETS = {"https_fixture": ("h1", "tests/fixture.rt"),
           "https_unit_test_harness": ("h1", None),
           "h2_tls_fixture": ("h2", "h2/fixture.rt"),
           "h2_tls_unit_test_harness": ("h2", None)}
KNOWN = re.compile(r"[A-Za-z0-9_.+~-]+(?:/[A-Za-z0-9_.+~-]+)*")
OWNER = re.compile(r"@{1,2}[A-Za-z0-9_.+~-]+//(?:[A-Za-z0-9_.+~/-]+)?:[A-Za-z0-9_.+~-]+|//(?:[A-Za-z0-9_.+~/-]+)?:[A-Za-z0-9_.+~-]+")
DIGEST = re.compile(r"[a-f0-9]{64}")
GENRULE_ENV = {"PATH": "/bin:/usr/bin:/usr/local/bin"}
GENRULE_SETUP = "external/bazel_tools/tools/genrule/genrule-setup.sh"


def digest(content):
    return hashlib.sha256(content).hexdigest()


def command_digest(words):
    return digest(json.dumps(words, separators=(",", ":")).encode())


def git_sources():
    # The checked source is the exact current checkout (including new H2
    # owner files and future independently merged additions), not a directory
    # glob that could silently add an untracked source.
    raw = subprocess.check_output(["git", "ls-files", "-z", "--", "src", "proofs", "specs"], cwd=ROOT, timeout=30)
    files = raw.decode().strip("\0").split("\0")
    src = sorted(path for path in files if path.startswith("src/") and path.endswith(".rt"))
    proofs = sorted(path for path in files if path.startswith("proofs/") and path.endswith(".antt"))
    specs = sorted(path for path in files if path.startswith("specs/") and path.endswith(".antt"))
    require("src/lib.rt" in src and "proofs/Lib.antt" in proofs, "wrong Fang checked-out source inventory")
    require(len(set(src)) == len(src) and len(set(proofs)) == len(proofs), "duplicate scoped sources")
    return src, proofs, specs


def require_environment(action, expected, message):
    items = action.get("environmentVariables", [])
    require(isinstance(items, list) and all(isinstance(item, dict)
            and set(item) == {"key", "value"}
            and isinstance(item["key"], str) and isinstance(item["value"], str)
            for item in items), message)
    keys = [item["key"] for item in items]
    require(len(keys) == len(set(keys)) and
            {item["key"]: item["value"] for item in items} == expected, message)


def genrule_command(ctx, action, command, sources):
    # Bazel 9.3.1 GenRuleBase for these short Linux shell rules adds only
    # the immutable setup artifact to the explicitly resolved sources.
    # Neither rule sets tools/toolchains/stamp. Bind the full exact shell,
    # input union and strict-action PATH; never accept extra hidden inputs.
    expected = ["/bin/bash", "-c", "source " + GENRULE_SETUP + "; " + command]
    setup_id = ctx.declared(action, GENRULE_SETUP, source=True)
    require(ctx.graph.command(action) == expected, "wrong exact source projection command")
    require(ctx.graph.inputs(action) == set(sources) | {setup_id},
            "wrong exact complete Genrule input closure")
    require_environment(action, GENRULE_ENV, "wrong exact Genrule environment")
    return setup_id


def recursive_closure(role, graph):
    seen = set()
    for child in graph[role]:
        seen.add(child)
        seen |= recursive_closure(child, graph)
    return seen

class Witness:
    def __init__(self, value, target, head, fang_sources):
        self.graph = Graph(value)
        self.head, self.target = head, target
        self.variant, fixture = TARGETS[target]
        self.harness = fixture is None
        self.own = target + ".crate"
        self.package = "h2/" if self.variant == "h2" else ""
        self.local = "//h2:" if self.package else "//:"
        self.selected = "fang_https_openssl.tests" if self.harness else "fang_https_openssl"
        self.roles = set(STD_CRATES) | {"fang", self.selected, self.own}
        self.direct = {**STD_DIRECT, "fang": ("core", "std"),
                       self.selected: ("core", "fang", "std"),
                       self.own: ("core", self.selected, "std") if self.harness else
                                 ("core", self.selected, "fang", "std")}
        self.axioms = sorted("fang_https_openssl::ffi::fang_https_" + row[0] for row in
                             (ledger.OLD if self.variant == "h1" else ledger.OLD + ledger.STEPS))
        self.output_producers, self.path_ids = {}, collections.defaultdict(list)
        for i in self.graph.artifacts:
            self.path_ids[self.graph.path(i)].append(i)
        for action in self.graph.actions:
            for i in action.get("outputIds", []):
                self.output_producers.setdefault(int(i), []).append(action)
        self.records, self.logic_chain, self.memo = {}, {}, {}
        self.verdict, self.verdict_id = self.producer(target + ".verdict", self.local + target, "RattleVerdict")
        self.directory = Path(self.graph.path(self.verdict_id))
        require(self.directory.name == target + ".verdict", "wrong verdict leaf")
        self.directory = self.directory.parent.parent if self.package else self.directory.parent
        require(re.fullmatch(r"bazel-out/[A-Za-z0-9._+~-]+/bin", str(self.directory)) is not None
                and self.graph.path(self.verdict_id) == str(self.directory / self.package / (target + ".verdict")),
                "wrong selected verdict directory")

        argv = self.graph.command(self.verdict)
        compiler = argv[0]
        self.repository = Path(compiler).parent.name
        require(re.fullmatch(r"rattle(?:[+~][^/]*)?", self.repository) is not None
                and compiler == str(self.directory / "external" / self.repository / "rattle"),
                "wrong canonical compiler")
        cid = self.declared(self.verdict, compiler)
        maker = self.only_producer(cid)
        self.compiler = compiler, cid
        source = "external/" + self.repository + "/build/rattle"
        require(self.graph.owner(maker) == "@@" + self.repository + "//:bootstrapped"
                and maker["mnemonic"] == "Genrule" and self.outputs(maker) == {cid},
                "wrong bootstrapped compiler source maker")
        source_id = self.declared(maker, source, source=True)
        setup_id = genrule_command(self, maker, "cp " + source + " " + compiler, {source_id})
        self.records["compiler"] = self.record(maker, cid, {"source": source,
            "source_id": source_id, "setup_id": setup_id})

        self.logic = {}
        self.hash_stages = {}
        for stage, rule in (("compiler", "compiler_logic"), ("stated", "stated_logic"),
                            ("core", "logic"), ("linux", "linux_logic")):
            action, i = self.producer(rule + ".hashes", "@@" + self.repository + "//bazel:" + rule, "Action")
            self.records[stage + "_hash"] = self.record(action, i)
            self.hash_stages[stage] = action, i
        for stage, rule in (("core", "checked_logic"), ("linux", "checked_linux_logic")):
            action, i = self.producer(rule, "@@" + self.repository + "//bazel:" + rule, "RattleLogic")
            self.records[stage + "_logic"] = self.record(action, i)
            self.logic[stage] = action, i, *self.hash_stages[stage]
        logic_witness.validate_logic_chain(self, shared)

        # Fang is a local-path Bzlmod override of the current checked repo.
        fang, fi = self.graph.producer("fang.contracts", r"@@?fang(?:[+~][^/]*)?//:fang", "RattleContracts")
        owner = self.graph.owner(fang)
        self.fang_repo = owner.split("//", 1)[0].lstrip("@")
        require(self.graph.path(fi) == str(self.directory / "external" / self.fang_repo / "fang.contracts"),
                "wrong exact Fang repository")
        self.fang_src, self.fang_proofs, self.fang_specs = fang_sources

        self.projected = {}
        if self.package:
            self.projection()
        self.own_root = fixture or "external/" + self.repository + "/bazel/harness/plain.rt"

    def only_producer(self, i):
        makers = self.output_producers.get(i, [])
        require(len(makers) == 1, "missing or competing producer")
        return makers[0]

    def outputs(self, action):
        values = [int(i) for i in action.get("outputIds", [])]
        require(len(values) == len(set(values)), "duplicate action output")
        return set(values)

    def exact(self, path):
        ids = self.path_ids.get(path, [])
        require(len(ids) == 1, "missing or ambiguous exact artifact")
        return ids[0]

    def producer(self, filename, owner, mnemonic):
        action, i = self.graph.producer(filename, re.escape(owner), mnemonic)
        require(self.exact(self.graph.path(i)) == i and self.only_producer(i) is action,
                "wrong exact producer output")
        return action, i

    def declared(self, action, path, source=False):
        i = self.exact(path)
        require(i in self.graph.inputs(action) and (not source or not self.output_producers.get(i)),
                "detached or substituted declared source/artifact")
        return i

    def record(self, action, i, extra=None):
        require(self.exact(self.graph.path(i)) == i and self.only_producer(i) is action,
                "wrong unique artifact maker")
        return self.graph.describe(action, i) | {
            "arguments_sha256": command_digest(self.graph.command(action)), **(extra or {})}

    def projection(self):
        names = ("generated/lib.rt", "generated/ffi.rt", "generated/handshake.rt", "generated/ready.rt", "generated/h2.rt", "proofs/Lib.antt")
        paths = {name: str(self.directory / "h2" / name) for name in names}
        ids = {name: self.exact(path) for name, path in paths.items()}
        action = self.only_producer(ids[names[0]])
        expected = set(ids.values())
        require(self.graph.owner(action) == "//h2:h2_sources" and action["mnemonic"] == "Genrule"
                and self.outputs(action) == expected
                and all(self.only_producer(i) is action for i in expected),
                "split or wrong projection output maker")
        original = ("src/lib.rt", "src/ffi.rt", "src/handshake.rt", "src/ready.rt", "proofs/Lib.antt",
                    "h2/exports.inc", "h2/foreign.inc", "h2/transport.rt")
        source_ids = {self.declared(action, p, source=True) for p in original}
        require(source_ids == {i for i in self.graph.inputs(action)
                    if self.graph.path(i).endswith((".rt", ".inc", ".antt"))},
                "unselected or detached projection source")
        expected_command = (
            "cat src/lib.rt h2/exports.inc > " + paths["generated/lib.rt"] +
            " && cat src/ffi.rt h2/foreign.inc > " + paths["generated/ffi.rt"] +
            " && cp src/handshake.rt " + paths["generated/handshake.rt"] +
            " && cp src/ready.rt " + paths["generated/ready.rt"] +
            " && cp h2/transport.rt " + paths["generated/h2.rt"] +
            " && cp proofs/Lib.antt " + paths["proofs/Lib.antt"])
        setup_id = genrule_command(self, action, expected_command, source_ids)
        self.projected = {path: ids[name] for name, path in paths.items()}
        self.records["exact_projection"] = self.record(action, ids[names[0]],
            {"outputs": sorted(expected), "source_ids": sorted(source_ids), "setup_id": setup_id})

    def closure(self, role):
        return recursive_closure(role, self.direct)

    def location(self, role, extension, mnemonic):
        if role in STD_CRATES:
            owner = "@@" + self.repository + "//library/" + role + ":" + role
            output = self.directory / "external" / self.repository / "library" / role
        elif role == "fang":
            owner = "@@" + self.fang_repo + "//:fang"
            output = self.directory / "external" / self.fang_repo
        else:
            require(role in (self.selected, self.own), "unknown scoped proof role")
            owner, output = self.local + role, self.directory / self.package
        path = str(output / (role + extension))
        i = self.exact(path)
        maker = self.only_producer(i)
        require(self.graph.owner(maker) == owner and maker["mnemonic"] == mnemonic,
                "wrong scoped artifact producer role")
        return maker, i

    def root(self, role):
        if role in STD_CRATES:
            return "external/" + self.repository + "/library/" + role + "/src/lib.rt"
        if role == "fang":
            return "external/" + self.fang_repo + "/src/lib.rt"
        if role == self.own:
            return self.own_root
        return str(self.directory / "h2/generated/lib.rt") if self.package else "src/lib.rt"

    def sources(self, role, action):
        all_ids = {i for i in self.graph.inputs(action) if self.graph.path(i).endswith(".rt")}
        root = self.root(role)
        if role in STD_CRATES:
            # Independently pin every standard source path as well as bind
            # its identical artifact IDs across selected contract/interface/
            # theorem/body roles. Correlated source removal cannot redefine
            # the input inventory.
            prefix = str(Path(root).parent) + "/"
            require(all_ids and all(self.graph.path(i).startswith(prefix)
                       and not self.output_producers.get(i) for i in all_ids)
                    and self.declared(action, root, source=True) in all_ids,
                    "wrong exact pinned standard source root")
            std_inventory.check(role, "rt", ("src/" + self.graph.path(i).removeprefix(prefix) for i in all_ids))
        else:
            if role == "fang":
                paths = {"external/" + self.fang_repo + "/" + path for path in self.fang_src}
            elif role == self.own:
                paths = {root}
                if self.harness:
                    paths.add(str(Path(root).with_name("protocol.rt")))
            elif self.package:
                paths = {path for path in self.projected if path.endswith(".rt")}
            else:
                paths = {"src/lib.rt", "src/ffi.rt", "src/handshake.rt", "src/ready.rt"}
            require(all_ids == {self.declared(action, p, source=p not in self.projected) for p in paths},
                    "wrong exact scoped crate source inventory")
        old = self.memo.setdefault(("source", role), all_ids)
        require(old == all_ids, "selected source identity differs across proof/body roles")
        return sorted(all_ids)

    def inspect_flags(self, action, i, step, crate, tests, standard=False, verdict=False):
        argv = self.graph.command(action)
        require(len(argv) >= 3 and argv[:2] == [self.compiler[0], step]
                and self.declared(action, self.compiler[0]) == self.compiler[1]
                and flag_value(argv, "--output") == self.graph.path(i)
                and flag_value(argv, "--crate-name") == crate and argv.count("--tests") == int(tests)
                and not forbidden(argv, PROOF_SHORTCUTS)
                and not forbidden(argv, ["--fallback", "--unproved", "--if-io-tests", "--baseline"])
                and not any(w.startswith(("--tests=", "--sliced=", "--no-fallback=")) for w in argv),
                "wrong exact selected proof command")
        # Exact argument vocabulary from pinned rules/proofs/limits. A
        # new switch cannot covertly weaken this optional proof scope.
        common_flags = {"--crate-name", "--output", "--threads"}
        limits = {"--max-" + suffix for suffix in (
            "constant-steps", "copied-static-bytes", "expanded-bytes", "foreign-types",
            "guarded-alternatives", "implied-bounds", "interpreted-block-bytes",
            "interpreted-call-depth", "interpreted-elements", "interpreted-steps",
            "macro-depth", "macro-steps", "nested-screenings", "nested-solvers", "type-depth")} | {"--search-depth"}
        logic_flags = {"--checked-logic", "--logic-hashes", "--logic"}
        by_step = {
            "interface": {"--library-crates", "--tests", "--interface", "--codegen-interface", "--codegen-output"},
            "bodies": {"--library-crates", "--tests", "--interface", "--codegen-interface", "--export-output"},
            "contracts": logic_flags | {"--library-crates", "--tests", "--interface", "--codegen-interface",
                              "--contracts", "--antt", "--untracked"},
            "theorem": logic_flags | {"--library-crates", "--tests", "--interface", "--codegen-interface",
                              "--contracts", "--antt", "--spec", "--untracked", "--sliced", "--unproved-module"},
            "typing": logic_flags | {"--tests", "--contracts"},
            "verdict": logic_flags | {"--bodies", "--axiom", "--image", "--no-fallback",
                              "--stack-size", "--table-space", "--foreign-stack"},
        }
        no_value = {"--tests", "--sliced", "--no-fallback"}
        allowed = common_flags | limits | by_step[step]
        tail = iter(argv[2:])
        parsed, positional = [], []
        for word in tail:
            if word.startswith("-"):
                require(word in allowed, "unexpected exact compiler switch")
                arg = None if word in no_value else next(tail, None)
                require(word in no_value or (arg and not arg.startswith("-")), "missing exact switch argument")
                parsed.append((word, arg))
            else:
                positional.append(word)
        if step in ("contracts", "theorem"):
            # Pinned rules append a bare --untracked followed immediately
            # by the sole root. Treat only that final two-word pair as one
            # selector here; proof() binds the exact root path and input.
            require(not positional and argv.count("--untracked") == 1
                    and argv[-2] == "--untracked" and parsed[-1] == ("--untracked", argv[-1]),
                    "wrong proof root selection")
        elif step in ("interface", "bodies"):
            require(positional == [argv[-1]], "wrong compiled root selection")
        elif step == "typing":
            require(len(positional) == 1, "wrong positional typing theorem")
        else:
            require(all(word.endswith((".theorem", ".typing", ".linked-theorem")) for word in positional),
                    "wrong positional verdict artifact")
        if standard and step == "theorem":
            require(argv.count("--sliced") == 1 and sorted(values(argv, "--unproved-module")) ==
                    sorted(STD_UNPROVED.get(crate, ())), "wrong pinned standard scope")
        else:
            require(not forbidden(argv, ["--sliced", "--unproved-module"]), "weakened exact proof scope")
        if verdict:
            require(argv.count("--no-fallback") == 1 and sorted(values(argv, "--axiom")) == self.axioms,
                    "wrong exact optional foreign ledger or fallback")
        else:
            require(not forbidden(argv, ["--no-fallback", "--axiom"]), "unexpected foreign scope")
        if step in ("contracts", "theorem", "typing", "verdict"):
            stage = "linux" if verdict else "core"
            _, logic_id, _, hashes = self.logic[stage]
            require(self.graph.flag_input(action, argv, "--checked-logic", logic_id) == self.graph.path(logic_id)
                    and self.graph.flag_input(action, argv, "--logic-hashes", hashes) == self.graph.path(hashes)
                    and values(argv, "--logic") == self.logic_chain[verdict]["roots"]
                    and self.logic_chain[verdict]["sources"] <= self.graph.inputs(action),
                    "wrong exact proof logical closure")
        else:
            require(not forbidden(argv, ["--checked-logic", "--logic-hashes", "--logic", "--contracts",
                                         "--antt", "--spec", "--bodies", "--image", "--untracked"]),
                    "unexpected proof selector for compiled interface/body")
        return argv

    def selectors(self, action, argv, flag, suffix, expected, own=None):
        words = values(argv, flag)
        scanned = [(i, w) for i, w in enumerate(argv) if w.endswith(suffix) and w != own]
        require([w for _, w in scanned] == words and all(i and argv[i-1] == flag for i,w in scanned)
                and len(words) == len(set(words)) and words == [self.graph.path(i) for i in expected]
                and set(expected) == {i for i in self.graph.inputs(action) if self.graph.path(i).endswith(suffix)},
                "wrong exact selected dependency inventory")
        return expected

    def metadata(self, role, action, argv, for_code, own_interface=False):
        ids = [self.interface(r) for r in self.direct[role]]
        layouts = [self.exact(self.graph.path(i)[:-4] + ".rtc") for i in ids]
        if not for_code and role not in STD_CONST_EVAL:
            layouts = []
        self.selectors(action, argv, "--interface", ".rti", ids,
                       own=self.graph.path(self.location(role, ".rti", "RattleInterface")[1]) if own_interface else None)
        self.selectors(action, argv, "--codegen-interface", ".rtc", layouts,
                       own=self.graph.path(self.location(role, ".rti", "RattleInterface")[1])[:-4] + ".rtc"
                       if own_interface else None)
        return ids, layouts

    def interface(self, role):
        cached = self.memo.get(("interface", role))
        if cached is not None:
            return cached
        action, i = self.location(role, ".rti", "RattleInterface")
        argv = self.inspect_flags(action, i, "interface", role.split(".")[0], role.endswith(".tests"), role in STD_CRATES)
        pair = self.exact(self.graph.path(i)[:-4] + ".rtc")
        require(self.outputs(action) == {i, pair} and self.only_producer(pair) is action
                and flag_value(argv, "--codegen-output") == self.graph.path(pair)
                and argv[-1] == self.root(role) and argv.count(self.root(role)) == 1,
                "wrong interface/codegen pair or root")
        require((flag_value(argv, "--library-crates") == role) if role in STD_CRATES
                else not values(argv, "--library-crates"), "wrong interface library selector")
        inputs = self.sources(role, action)
        direct, codegen = self.metadata(role, action, argv, True, own_interface=True)
        self.records[role + ".rti"] = self.record(action, i,
                                {"sources": inputs, "direct_interfaces": direct, "codegen": codegen, "paired_id": pair})
        self.memo[("interface", role)] = i
        return i

    def contracts(self, role):
        cached = self.memo.get(("contracts", role))
        if cached is not None:
            return cached
        action, i = self.location(role, ".contracts", "RattleContracts")
        self.proof(role, "contracts", action, i)
        self.memo[("contracts", role)] = i
        return i

    def expected_contract_roles(self, role, step, linked):
        if step == "typing":
            return self.closure(role)
        if role in STD_CRATES:
            expected = self.closure(role)
        else:
            expected = set(STD_CRATES) | (set(self.direct[role]) - STD_CRATES)
        if step == "theorem" and (not role.endswith(".tests") or linked):
            expected.add(role)
        return expected

    def named_proofs(self, role, action, argv, step):
        # Distinguish exact named AnTT files from the exact selected
        # compiler logic IDs. Generated optional proofs use the same common
        # projection action checked above, not an arbitrary producer.
        actual = {i for i in self.graph.inputs(action) if self.graph.path(i).endswith(".antt")}
        actual -= self.logic_chain[False]["sources"]
        selected = {}
        for flag, paths in (("--antt", values(argv, "--antt")), ("--spec", values(argv, "--spec"))):
            for arg in paths:
                name, sep, path = arg.partition("=")
                require(sep and path.endswith(".antt"), "bad named proof")
                identifier = self.declared(action, path, source=path not in self.projected)
                require(identifier not in selected, "duplicate named proof selection")
                selected[identifier] = (flag, name, path)
        require(set(selected) == actual, "wrong exact named proof inventory")
        if role in STD_CRATES:
            base = str(Path(self.root(role)).parents[1]) + "/"
            if step == "contracts":
                def named_standard_contract(flag, name, path):
                    if flag != "--antt":
                        return False
                    if path.startswith(base + "specs/"):
                        return name == path.removeprefix(base + "specs/")
                    if path.startswith(base + "lemmas/"):
                        return name == "Lemmas/" + path.removeprefix(base + "lemmas/")
                    if path == base + "proofs/Impls.antt" or path.startswith(base + "proofs/Impls/"):
                        return name == "../" + path.removeprefix(base)
                    return False
                require(all(named_standard_contract(*row) for row in selected.values()),
                        "wrong standard contract proof root")
            elif step == "theorem":
                require(all(flag == "--antt" and path == base + "proofs/" + name
                            for flag, name, path in selected.values()), "wrong pinned standard proof root")
            else:
                require(not selected, "unexpected standard typing proof")
            if step in ("contracts", "theorem"):
                std_inventory.check(role, step, ("\t".join((flag, name, path.removeprefix(base)))
                                                for flag, name, path in selected.values()))
        else:
            if role == "fang":
                prefix = "external/" + self.fang_repo + "/"
                expected = ([("--antt", p[len("specs/"):], prefix + p) for p in self.fang_specs] if step == "contracts" else
                            [("--antt", p[len("proofs/"):], prefix + p) for p in self.fang_proofs])
            elif role == self.selected and step == "theorem":
                path = str(self.directory / "h2/proofs/Lib.antt") if self.package else "proofs/Lib.antt"
                expected = [("--antt", "Lib.antt", path)]
            else:
                expected = []
            if step not in ("contracts", "theorem"):
                expected = []
            require(sorted(selected.values()) == sorted(expected), "wrong scoped named theorem/spec paths")
        return sorted(actual)

    def proof(self, role, step, action, i, linked=False):
        argv = self.inspect_flags(action, i, step, role.split(".")[0],
                                  role.endswith(".tests"), role in STD_CRATES)
        path = self.graph.path(i)
        expected = {i, self.exact(path + ".cache")}
        if step == "contracts":
            expected |= {self.exact(path + suffix) for suffix in (".below", ".records", ".layouts")}
        require(self.outputs(action) == expected and all(self.only_producer(x) is action for x in expected),
                "wrong exact proof output/side makers")
        if step == "contracts":
            libraries = flag_value(argv, "--library-crates").split(",")
            names = (self.closure(role) | {role}) if role in STD_CRATES else set(STD_CRATES)
            require(set(libraries) == names and len(libraries) == len(names), "wrong pinned contract libraries")
        elif role in STD_CRATES:
            require(flag_value(argv, "--library-crates") == role, "wrong standard theorem library selector")
        else:
            require(not values(argv, "--library-crates"), "unexpected scoped libraries")
        expected_roles = self.expected_contract_roles(role, step, linked)
        words = values(argv, "--contracts")
        roles = [Path(w).name.removesuffix(".contracts") for w in words]
        require(set(roles) == expected_roles and len(roles) == len(expected_roles), "wrong exact contract role closure")
        contract_ids = [self.contracts(r) for r in roles]
        self.selectors(action, argv, "--contracts", ".contracts", contract_ids, own=path)
        sides = set()
        for r, cid in zip(roles, contract_ids):
            need = [".layouts"] if step == "typing" else [".below"]
            if step == "theorem" and r == role:
                need.append(".records")
            for suffix in need:
                sid = self.declared(action, self.graph.path(cid) + suffix)
                require(self.only_producer(sid) is self.only_producer(cid), "wrong contract side producer")
                sides.add(sid)
        require(sides == {x for x in self.graph.inputs(action) if ".contracts." in Path(self.graph.path(x)).name},
                "unselected contract side input")
        if step in ("contracts", "theorem"):
            require(argv[-2:] == ["--untracked", self.root(role)], "wrong proof root")
            source_ids = self.sources(role, action)
            direct, layouts = self.metadata(role, action, argv, False)
        else:
            require(not forbidden(argv, ["--untracked", "--interface", "--codegen-interface", "--bodies", "--image"]),
                    "unexpected typing selector")
            source_ids, direct, layouts = [], [], []
        named = self.named_proofs(role, action, argv, step)
        self.records[role + "." + ("linked-theorem" if linked else step)] = self.record(action, i,
            {"sources": source_ids, "contracts": contract_ids, "sides": sorted(sides), "interfaces": direct,
             "codegen": layouts, "named_proofs": named, "logical_source_count": len(self.logic_chain[False]["sources"])})

    def theorem(self, role, linked=False):
        extension = ".linked-theorem" if linked else ".theorem"
        cached = self.memo.get((extension, role))
        if cached is not None:
            return cached
        action, i = self.location(role, extension, "RattleTheorem")
        self.proof(role, "theorem", action, i, linked)
        self.memo[(extension, role)] = i
        return i

    def typed(self, role):
        if role in STD_CRATES:
            return self.theorem(role)
        if role.endswith(".tests"):
            self.theorem(role)
            return self.theorem(role, linked=True)
        t = self.theorem(role)
        action, i = self.location(role, ".typing", "RattleTyping")
        self.proof(role, "typing", action, i)
        argv = self.graph.command(action)
        self.graph.input_for_argument(action, argv, t)
        require(argv[-1] == self.graph.path(t)
                and {x for x in self.graph.inputs(action) if self.graph.path(x).endswith((".theorem", ".typing"))} == {t},
                "typing detached from exact theorem")
        return i

    def body(self, role):
        action, i = self.location(role, ".rtb", "RattleBodies")
        argv = self.inspect_flags(action, i, "bodies", role.split(".")[0], role.endswith(".tests"), role in STD_CRATES)
        export = self.exact(self.graph.path(i)[:-4] + ".rtg")
        require(self.outputs(action) == {i, export} and self.only_producer(export) is action
                and flag_value(argv, "--export-output") == self.graph.path(export)
                and argv[-1] == self.root(role) and argv.count(self.root(role)) == 1,
                "wrong exact body/export pair")
        require((flag_value(argv, "--library-crates") == role) if role in STD_CRATES
                else not values(argv, "--library-crates"), "wrong body library selector")
        ids = self.sources(role, action)
        direct, layouts = self.metadata(role, action, argv, True)
        require(not any(self.graph.path(x).endswith((".contracts", ".theorem", ".typing", ".linked-theorem", ".rtb"))
                        for x in self.graph.inputs(action)), "wrong body proof dependencies")
        self.records[role + ".rtb"] = self.record(action, i,
                          {"sources": ids, "interfaces": direct, "layouts": layouts, "export_id": export})
        return i

    def verify(self):
        action, i = self.verdict, self.verdict_id
        path = self.graph.path(i)
        argv = self.inspect_flags(action, i, "verdict", self.target, False, verdict=True)
        proof_ids = {self.typed(role) for role in sorted(self.roles)}
        body_ids = {self.body(role) for role in sorted(self.roles)}
        selected = [w for w in argv if w.endswith((".theorem", ".linked-theorem", ".typing"))]
        require(len(selected) == len(set(selected)) and {self.declared(action, w) for w in selected} == proof_ids
                and proof_ids == {x for x in self.graph.inputs(action) if self.graph.path(x).endswith(
                    (".theorem", ".linked-theorem", ".typing"))}, "wrong complete conditional theorem closure")
        self.selectors(action, argv, "--bodies", ".rtb", [self.exact(w) for w in values(argv, "--bodies")])
        require(body_ids == {self.declared(action, w) for w in values(argv, "--bodies")}, "wrong full body closure")
        require(not forbidden(argv, ["--contracts", "--interface", "--codegen-interface", "--antt", "--spec", "--untracked"]),
                "unexpected conditional proof selector")
        ledger_id = self.exact(path + ".axioms")
        cache_id = self.exact(path + ".cache")
        require(self.outputs(action) == {i, ledger_id, cache_id}
                and self.only_producer(ledger_id) is action and self.only_producer(cache_id) is action,
                "wrong conditional verdict/ledger/cache producer")
        image_path = str(self.directory / self.package / (self.target + "_image"))
        image = self.declared(action, image_path)
        maker = self.only_producer(image)
        require(flag_value(argv, "--image") == image_path and self.graph.owner(maker) == self.local + self.target + "_image"
                and maker["mnemonic"] == "Rustc", "wrong exact conditional image maker")
        self.records["image"] = self.record(maker, image)
        self.records["verdict"] = self.record(action, i,
            {"bodies": sorted(body_ids), "proofs": sorted(proof_ids), "image_id": image, "ledger_id": ledger_id,
             "cache_id": cache_id})
        publish_path = str(self.directory / self.package / self.target)
        publication = self.exact(publish_path)
        publisher = self.only_producer(publication)
        words = self.graph.command(publisher)
        require(self.graph.owner(publisher) == self.local + self.target and publisher["mnemonic"] == "RattlePublish"
                and self.outputs(publisher) == {publication} and self.declared(publisher, path) == i
                and self.graph.inputs(publisher) == {i}
                and not publisher.get("environmentVariables", [])
                and words == ["/bin/bash", "-c", 'cp "$1" "$2"', "", path, publish_path],
                "wrong exact verdict publication copy")
        self.records["publication"] = self.record(publisher, publication, {"verdict_id": i})
        self.records["ledger"] = self.record(action, ledger_id)
        shim_rule = self.local + ("https_shim" if not self.package else "https_h2_shim")
        compiles = [a for a in self.graph.actions if self.graph.owner(a) == shim_rule and a["mnemonic"] == "CppCompile"]
        require(compiles, "missing exact optional native shim producer")
        compile_outputs = set()
        for a in compiles:
            self.declared(a, "shim.c", source=True)
            flags = self.graph.command(a)
            require(("-DFANG_HTTPS_H2=1" in flags) == bool(self.package) and "-Werror" in flags,
                    "wrong selected H1/H2 shim")
            objects = {oid for oid in self.outputs(a) if self.graph.path(oid).endswith(".o")}
            require(len(objects) == 1, "wrong exact native shim object")
            compile_outputs |= objects
        image_inputs = self.graph.inputs(maker)
        shim_name = "https_h2_shim" if self.package else "https_shim"
        selected_archives = {x for x in image_inputs if Path(self.graph.path(x)).name in
                              ("lib" + shim_name + ".a", "lib" + shim_name + ".pic.a")}
        require(selected_archives, "selected image missing native shim archive")
        for aid in selected_archives:
            archive = self.only_producer(aid)
            archive_inputs = {x for x in self.graph.inputs(archive) if self.graph.path(x).endswith(".o")}
            require(self.graph.owner(archive) == shim_rule and archive["mnemonic"] == "CppArchive"
                    and len(archive_inputs) == 1 and archive_inputs <= compile_outputs,
                    "native archive detached from exact optional shim compile")
            self.records[Path(self.graph.path(aid)).name] = self.record(archive, aid,
                                    {"object_ids": sorted(archive_inputs)})
        self.records["image"]["shim_archive_ids"] = sorted(selected_archives)
        return {"head": self.head, "variant": self.variant, "target": self.target,
                "exact_imports": [item.split("::")[-1] for item in self.axioms],
                "records": self.records}


def verify(value, target, head, sources):
    require(target in TARGETS and re.fullmatch(r"[a-f0-9]{40}", head) is not None, "wrong target/head")
    return Witness(value, target, head, sources).verify()



def read_regular(path):
    require(not path.is_symlink() and path.is_file() and stat.S_ISREG(path.stat().st_mode)
            and path.stat().st_size > 0, "missing, empty or non-regular materialized artifact")
    return path.read_bytes()


def file_digest(path):
    require(not path.is_symlink() and path.is_file() and stat.S_ISREG(path.stat().st_mode)
            and path.stat().st_size > 0, "missing materialized executable")
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while part := stream.read(1024 * 1024):
            h.update(part)
    return {"size": path.stat().st_size, "sha256": h.hexdigest()}


def equal_executables(a, b):
    require(file_digest(a) == file_digest(b), "materialized verdict/publication identity mismatch")
    with a.open("rb") as x, b.open("rb") as y:
        while True:
            left, right = x.read(1024 * 1024), y.read(1024 * 1024)
            require(left == right, "materialized verdict/publication byte mismatch")
            if not left:
                break


def projection_bytes(directory):
    actual = directory / "h2"
    pairs = {
        "generated/lib.rt": ["src/lib.rt", "h2/exports.inc"],
        "generated/ffi.rt": ["src/ffi.rt", "h2/foreign.inc"],
        "generated/handshake.rt": ["src/handshake.rt"],
        "generated/ready.rt": ["src/ready.rt"],
        "generated/h2.rt": ["h2/transport.rt"],
        "proofs/Lib.antt": ["proofs/Lib.antt"],
    }
    result = {}
    for path, inputs in pairs.items():
        expected = b"".join(read_regular(PACKAGE / p) for p in inputs)
        produced = read_regular(actual / path)
        require(produced == expected, "wrong materialized generated prefix/suffix/proof")
        result["h2/" + path] = {"size": len(produced), "sha256": digest(produced)}
    return result


def materialized(target, directory):
    variant, _ = TARGETS[target]
    folder = directory / "h2" if variant == "h2" else directory
    verdict = folder / (target + ".verdict")
    publication = folder / target
    image = folder / (target + "_image")
    axioms = folder / (target + ".verdict.axioms")
    equal_executables(verdict, publication)
    raw = read_regular(axioms)
    rows = ledger.OLD if variant == "h1" else ledger.OLD + ledger.STEPS
    ledger.verify(raw, rows)
    ledger.controls(raw, rows)
    return {"verdict": file_digest(verdict), "publication": file_digest(publication),
            "image": file_digest(image), "ledger": {"size": len(raw), "sha256": digest(raw)},
            "projected": projection_bytes(directory) if variant == "h2" else {}}


def materialization_controls():
    # Controls exercise the exact file comparator and missing-file gate, in a
    # temporary CI directory, never by tampering with the proved executable.
    import tempfile
    with tempfile.TemporaryDirectory(prefix="fang-https-evidence-controls-") as tmp:
        tmp = Path(tmp)
        a, b = tmp / "verdict", tmp / "published"
        a.write_bytes(b"proved")
        b.write_bytes(b"copied")
        try:
            equal_executables(a, b)
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted different materialized publication")
        b.write_bytes(b"proved")
        equal_executables(a, b)
        try:
            file_digest(tmp / "missing")
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted missing materialized artifact")
    return ["changed-publication", "missing-artifact", "equal-publication"]


def sanitize(value):
    # All records are actual selected producer identities, names, relative
    # paths, artifact IDs, or hashes. Never publish raw argv/env/aquery.
    if value is None or isinstance(value, (int, bool)):
        return value
    if isinstance(value, str):
        require(len(value) <= 300 and ".." not in value.split("/") and
                (KNOWN.fullmatch(value) or OWNER.fullmatch(value)), "unsafe sanitized evidence field")
        return value
    if isinstance(value, (tuple, list)):
        return [sanitize(v) for v in value]
    require(isinstance(value, dict), "unexpected evidence field type")
    return {sanitize(key): sanitize(item) for key, item in value.items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=TARGETS)
    parser.add_argument("head")
    parser.add_argument("graph", type=Path)
    parser.add_argument("summary", type=Path)
    parser.add_argument("provider", choices=("system", "isolated"))
    args = parser.parse_args()
    require(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, timeout=30).decode().strip() == args.head,
            "graph head differs from exact checkout")
    raw = args.graph.read_bytes()
    value = json.loads(raw)
    sources = git_sources()
    report = verify(value, args.target, args.head, sources)
    report["graph_sha256"] = digest(raw)
    baseline = {k: v for k, v in report.items() if k != "graph_sha256"}
    report["controls"] = negative_controls.controls(value, args.target, args.head, sources, baseline,
                                                    Witness, verify, Graph, require) + materialization_controls()
    report["materialized"] = materialized(args.target, PACKAGE / "bazel-bin")
    report["provider"] = args.provider
    report["rattle_pin"] = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
    report["bazel_pin"] = "9.3.1"
    result = sanitize(report)
    args.summary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print("Exact HTTPS source/proof/logic/image/publication roles and finite graph/materialization controls checked")


if __name__ == "__main__":
    main()
