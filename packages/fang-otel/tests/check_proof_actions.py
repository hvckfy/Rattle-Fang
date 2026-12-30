"""Fail-closed, redacted analysis evidence for the pinned native trace codec.

The full dependency aquery is temporary. Only ten exact native proof roles,
their actual input IDs and scoped contract producers are attested here. This
is not an independent proof of a dependency, the queue, or collector delivery.
"""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys

LIB = "fang_otel"
TEST = LIB + ".tests"
HARNESSES = {"codec_test_harness": "plain.rt",
             "codec_test_io_harness": "with_io.rt"}
PROGRAMS = {**HARNESSES, "example": "example.rt"}
IO_HARNESS = "codec_test_io_harness"
PLAIN_HARNESS = "codec_test_harness"
TEST_LIST = TEST + ".test-list"
PLAIN_TEST_GROUPS = {"fang_otel::tests::" + name for name in (
    "parent_roundtrip_children_and_future_version", "ordered_tracestate_validation_and_boundaries",
    "span_shape_time_limits_and_restrictions", "bounded_admission_fifo_close_and_drop_counts",
)}
PROOF_ROLES = {
    LIB + ".theorem": (LIB, "RattleTheorem", "theorem"),
    LIB + ".typing": (LIB, "RattleTyping", "typing"),
    TEST + ".theorem": (TEST, "RattleTheorem", "theorem"),
    TEST + ".linked-theorem": (TEST, "RattleTheorem", "theorem"),
}
for name in PROGRAMS:
    PROOF_ROLES[name + ".theorem"] = (name, "RattleTheorem", "theorem")
    PROOF_ROLES[name + ".verdict"] = (name, "RattleVerdict", "verdict")
SUPPORT = {name + ".contracts": (name, "RattleContracts", "contracts")
           for name in (LIB, TEST)}
SCOPED = PROOF_ROLES | SUPPORT
SIDE = (".below", ".layouts", ".records", ".cache")
STD_CONTRACTS = {"core", "access", "alloc", "global", "heap", "os", "std"}
SOURCE_FILES = {"src/" + name + ".rt" for name in
                ("lib", "cap", "propagation", "queue", "span", "tests")}
FORBIDDEN = {"--axiom", "--unproved", "--unproved-module", "--fallback",
             "--baseline", "--sliced", "--processor", "--feature", "--env",
             "--no-debug-assertions", "--edition", "--library-crates",
             "--only", "--trial", "--no-callees", "--records", "--mir"}
# The pinned contract producer may have --library-crates for standard library
# dependencies. This flag is checked separately for the two scoped contracts.


# Exact source and selected proof path inventories from the pinned standard
# library Git trees and rules.bzl src/specs/proofs globs; separate source,
# theorem and contracts selections. Each digest seals sorted relative paths.
STD_PATH_DIGESTS = {
    "core": {
        "src": (394, "1a5c4af2448aef779d599eb877e2d894bfd16cce77711927a5e4e348606d4964"),
        "proof": (641, "6bc149f45a39207c34398dd213c695b8d23e3fe6a51505d63ef46461e96a4b8c"),
        "contract": (335, "ca0a524bf6207fa3b2bd49f2923be4bc985982e1bc8705f298cc6768aa88129b"),
    },
    "access": {
        "src": (1, "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"),
        "proof": (0, "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"),
        "contract": (8, "783f44977afc16c91a52d3d3e29b4bf91730e55e37f0e0a01026ec547fc45fb1"),
    },
    "alloc": {
        "src": (40, "0a2159ff7872904908a03d6c53488fe6232e993414d95c932570b4a615903c3e"),
        "proof": (75, "28554ae1234aec77f428a3300e761a713bf9b57fafbc6778b1e286f5ddae5c63"),
        "contract": (37, "b5fc10acce3f97f1d9f47b4828c59b9871462e9cf1fb0acaee8a10062c6ca561"),
    },
    "global": {
        "src": (1, "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"),
        "proof": (1, "499556ef78a6f28553e0061e5edd676fdfb1dcf3e576af4cf4cea47f5d89058b"),
        "contract": (3, "3b0b9f1f60da1d9edfa559c90e7048784af9a96a74c867b032e41ae7216f3729"),
    },
    "heap": {
        "src": (28, "192dcfa0a0a6253b522a98014b689081cfe7002789affd5a3ef6f8aafd35afcd"),
        "proof": (125, "115111163a139afbba1511e64aea76b521d8d52d48a5495c6d4f15c6e2833641"),
        "contract": (28, "2718d734d2864117b1d7f93e625dac649af8afd8f970227fa8fdd0e96bc7d971"),
    },
    "os": {
        "src": (8, "e46001ec422319e0f891aec4975f5b7175f0a5f31b1a954c7dc99cc4f1fe17b6"),
        "proof": (33, "2d5263276104197340b5b1ec9f5b274cf3b7e31d67a0ae9abb5eea8fffc63030"),
        "contract": (32, "91338f2319b1305fccb71fca83e4cce5c18d59177c48aadf5947a9710fed60a7"),
    },
    "std": {
        "src": (336, "9e8fd30a0c112e75990e92c195b63b4024a4fb0bbfb25f13ce7ef271eb83a580"),
        "proof": (401, "37ff72e63d92e465e60118427e7bc0dcb3efd6ff3a536c75a546ee29fe45cac1"),
        "contract": (137, "715b8fc4e47694de728307fde0d63a7e5c84f6be60b48b67a622132f73298615"),
    },
}


def require_std_paths(crate, selection, paths):
    count, digest = STD_PATH_DIGESTS[crate][selection]
    require(len(paths) == len(set(paths)) == count
            and hashlib.sha256(json.dumps(sorted(paths), separators=(",", ":"), ensure_ascii=False).encode()).hexdigest() == digest,
            "wrong exact pinned standard " + selection + " path inventory")


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


# Exact immutable pinned Rattle/Bazel action environments. Never include
# environment values or arbitrary keys in public proof evidence.
MALLOC_ENV = {"GLIBC_TUNABLES": "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"}
GENRULE_ENV = {"PATH": "/bin:/usr/bin:/usr/local/bin"}


def require_environment(action, expected, reason):
    items = action.get("environmentVariables", [])
    require(isinstance(items, list) and all(isinstance(item, dict)
            and set(item) == {"key", "value"}
            and isinstance(item["key"], str) and isinstance(item["value"], str)
            for item in items), reason)
    keys = [item["key"] for item in items]
    require(len(keys) == len(set(keys)) and
            {item["key"]: item["value"] for item in items} == expected, reason)


def index(items):
    result = {}
    for item in items:
        number = int(item["id"])
        require(number > 0 and number not in result, "duplicate graph identifier")
        result[number] = item
    return result


def leaf(path):
    return PurePosixPath(path).name


def scoped_external(owner, module):
    """Canonical Bzlmod labels and their corresponding external path component."""
    repo, sep, label = owner.lstrip("@").partition("//")
    require(bool(sep) and re.fullmatch(re.escape(module) + r"(?:[+~][A-Za-z0-9._+~-]*)?", repo),
            "unexpected external repository")
    return repo, "//" + label


class Graph:
    def __init__(self, value):
        self.actions = value["actions"]
        self.targets = index(value["targets"])
        self.fragments = index(value["pathFragments"])
        self.artifacts = index(value["artifacts"])
        self.depsets = index(value["depSetOfFiles"])
        self.paths, self.inputs = {}, {}
        self.action_input_cache, self.action_path_cache = {}, {}
        self.path_ids = None
        self.producers, self.claims = {}, {}
        for action in self.actions:
            for number in action.get("outputIds", []):
                number = int(number)
                path = self.path(number)
                self.claims.setdefault(path, []).append((number, action))
                self.producers.setdefault(number, []).append(action)

    def path(self, number):
        number = int(number)
        if number in self.paths:
            return self.paths[number]
        parts, seen = [], set()
        fragment = int(self.artifacts[number]["pathFragmentId"])
        while fragment:
            require(fragment not in seen, "cyclic artifact path")
            seen.add(fragment)
            item = self.fragments[fragment]
            part = item["label"]
            require(part not in ("", ".", "..") and "/" not in part,
                    "invalid artifact path fragment")
            parts.append(part)
            fragment = int(item.get("parentId", 0))
        result = "/".join(reversed(parts))
        self.paths[number] = result
        return result

    def dep_ids(self, number, ancestors):
        number = int(number)
        require(number not in ancestors, "cyclic analysis input depset")
        if number not in self.inputs:
            entry = self.depsets[number]
            ids = {int(item) for item in entry.get("directArtifactIds", [])}
            for child in entry.get("transitiveDepSetIds", []):
                ids.update(self.dep_ids(child, ancestors | {number}))
            self.inputs[number] = ids
        return self.inputs[number]

    def action_inputs(self, action):
        key = id(action)
        if key not in self.action_input_cache:
            result = set()
            for number in action.get("inputDepSetIds", []):
                result.update(self.dep_ids(number, set()))
            self.action_input_cache[key] = result
        return self.action_input_cache[key]

    def inputs_named(self, action, path):
        key = id(action)
        if key not in self.action_path_cache:
            indexed_paths = {}
            for number in self.action_inputs(action):
                indexed_paths.setdefault(self.path(number), set()).add(number)
            self.action_path_cache[key] = indexed_paths
        return self.action_path_cache[key].get(path, set())

    def declared(self, action, path):
        ids = self.inputs_named(action, path)
        require(len(ids) == 1, "missing or competing exact declared input")
        return next(iter(ids))

    def producer(self, number):
        claims = self.claims.get(self.path(number), [])
        require(len(claims) == 1 and claims[0][0] == number
                and len(self.producers.get(number, [])) == 1,
                "missing or competing exact producer ID")
        return claims[0][1]

    def source(self, action, path):
        number = self.declared(action, path)
        if self.path_ids is None:
            self.path_ids = {}
            for i in self.artifacts:
                self.path_ids.setdefault(self.path(i), set()).add(i)
        require(self.path_ids.get(path) == {number} and not self.claims.get(path),
                "source input unexpectedly generated or detached")
        return number

    def owner(self, action):
        return self.targets[int(action["targetId"])]["label"]


def expanded_args(action):
    params = {}
    for item in action.get("paramFiles", []):
        name = item["execPath"]
        require(name not in params, "duplicate parameter file")
        params[name] = item["arguments"]
    used = set()

    def expand(arguments, seen):
        for arg in arguments:
            if arg.startswith("@"):
                name = arg[1:]
                require(name in params and name not in seen and name not in used,
                        "unresolved, cyclic or repeated parameter file")
                used.add(name)
                yield from expand(params[name], seen | {name})
            else:
                yield arg

    arguments = list(expand(action["arguments"], set()))
    require(used == set(params), "unexpanded action parameter file")
    return arguments


def values(arguments, flag):
    require(not any(arg.startswith(flag + "=") for arg in arguments),
            "unexpected flag syntax")
    result = []
    for i, arg in enumerate(arguments):
        if arg == flag:
            require(i + 1 < len(arguments) and not arguments[i + 1].startswith("--"),
                    "missing flag value")
            result.append(arguments[i + 1])
    require(len(result) == len(set(result)), "repeated flag value")
    return result


def one(arguments, flag):
    result = values(arguments, flag)
    require(len(result) == 1, "missing or repeated required flag")
    return result[0]


def paths_of(graph, ids, suffix):
    return {i for i in ids if graph.path(i).endswith(suffix)}


def bind_arg(graph, action, arguments, number):
    path = graph.path(number)
    require(graph.declared(action, path) == number and arguments.count(path) == 1,
            "detached or repeated exact producer input")


def require_shared_typing_words(arguments, own_output, theorem):
    # The pinned unsliced shared step declares its own .typing output
    # with --output, and one positional final untyped theorem (proofs.bzl
    # _prover_action + prove_crate). Exempt only that validated argument
    # position: a second occurrence or declared self input is not a proof.
    require(own_output.endswith(".typing") and theorem.endswith(".theorem")
            and own_output != theorem and one(arguments, "--output") == own_output
            and arguments.count(own_output) == 1,
            "wrong exact shared typing output selector")
    output_index = arguments.index("--output") + 1
    proof_words = [word for index, word in enumerate(arguments)
                   if word.endswith((".theorem", ".linked-theorem", ".typing")) and index != output_index]
    require(proof_words == [theorem] and len(arguments) >= 2
            and arguments[-1] == theorem and not arguments[-2].startswith("--"),
            "wrong shared typing theorem selection")


def check_ledger(root):
    for name in PROGRAMS:
        path = root / (name + ".verdict.axioms")
        require(not path.is_symlink() and (not path.exists()
                or (path.is_file() and path.stat().st_size == 0)),
                "unexpected native axiom ledger")


# Exact pinned Rattle checked_logic library map from //bazel:BUILD.bazel,
# with source roots checked by logic.bzl. Only RattleCallTable is an
# alias into a repository generated by Rattle's own use_repo_rule.
LOGIC_ROOTS = (
    ("std", "antt/lib/src"),
    ("native", "antt/lib/native/src"),
    ("collections", "antt/port/collections/src"),
    ("seplogic", "antt/port/seplogic/src"),
    ("RattleIntegers", "logic/semantics/integers/src"),
    ("RattleTrees", "logic/semantics/trees/src"),
    ("RattleIeee", "logic/semantics/ieee/src"),
    ("RattleLanguage", "logic/semantics/language/src"),
    ("RattleTypeCheck", "logic/guarantees/typecheck/src"),
    ("RattleMemory", "logic/semantics/memory/src"),
    ("RattleDenotation", "logic/semantics/denotation/src"),
    ("RattleMachine", "logic/semantics/machine/src"),
    ("RattleGuarantees", "logic/guarantees/src"),
    ("RattleLinuxInputs", "logic/linux/inputs/src"),
    ("RattleAssembly", "logic/assembly/src"),
    ("RattleRoutines", "logic/routines/src"),
    ("RattleCallTable", None),
    ("RattleLinux", "logic/linux/calls/src"),
    ("RattleAssertions", "logic/assertions/src"),
    ("RattleTriples", "logic/triples/src"),
    ("RattleOwnership", "logic/ownership/src"),
    ("RattleSpecs", "logic/specs/src"),
    ("RattleLinuxSignatures", "logic/linux/signatures/src"),
    ("RattleDescriptions", "logic/descriptions/src"),
    ("RattleGenerated", "logic/generated/src"),
    ("RattleSep", "logic/sep/src"),
    ("RattleTypes", "logic/types/src"),
    ("RattleContracts", "logic/contracts/src"),
    ("RattleStatements", "logic/statements/src"),
    ("RattleCoroutines", "logic/coroutines/src"),
    ("RattleTyping", "logic/typing/src"),
    ("RattleFutures", "logic/futures/src"),
    ("RattleGlue", "logic/glue/src"),
    ("reals", "antt/lib/reals/src"),
    ("RattleFloats", "logic/floats/src"),
    ("RattleForeign", "logic/foreign/src"),
    ("RattleSwapping", "logic/swapping/src"),
    ("text", "antt/lib/native-text/src"),
    ("RattleChecker", "logic/checker/src"),
    ("RattleLinuxDescriptors", "logic/linux/descriptors/src"),
    ("RattleReordering", "logic/reordering/src"),
    ("RattleLinuxHost", "logic/linux/host/src"),
)


# Exact immutable pinned source inventories; digest is SHA-256 of
# compact JSON of sorted relative source names. Independently rehashed
# upstream source trees and the generated pinned call-table inventory.
# The complete path sequences in the pinned compiler's actual #526
# provider graph (both modes) match these 42 existing digests in exact
# Bazel order, not merely as sets of filenames (1,759 paths in total).
PINNED_LOGIC_SOURCE_DIGESTS = {
    "std": [
        85,
        "ee5ac2b4b9c87323de9dce782653220801cb445e6c0ade25c49d4511337f8aea"
    ],
    "native": [
        36,
        "6d02a4c3f116d422e58e57ac3de37fcd6e367f1b17aa0f22292bb776d6e65308"
    ],
    "collections": [
        24,
        "bbc480cb1d449d7d14add827762b0a0b8b050dd4a09cf795eb7f1c28857d25a3"
    ],
    "seplogic": [
        194,
        "c61668273eebbf4e0657e8464c5e90a6ddef5f30a095078a8e558b3cb41b765f"
    ],
    "RattleIntegers": [
        5,
        "26f84b69a2f642325b8ea7668b64a028fce23852dc780ff38b33254425ac0a94"
    ],
    "RattleTrees": [
        6,
        "2c496982bb3133a47db0657c0633e643bc6c4a0a5ae84534fd535d70598ece13"
    ],
    "RattleIeee": [
        7,
        "cda9c708f3807577080f78b346f6a3703f170c50097499dc9e8226ce38a344c7"
    ],
    "RattleLanguage": [
        45,
        "d55407af674ac51d7318f4eeb22d714cfadc34960c412ff96ea38ba576c19860"
    ],
    "RattleTypeCheck": [
        10,
        "baf52b1ea7d81c2681ef5f123a3864dd792019e67f3efbc57ebb4f4c01d52dbe"
    ],
    "RattleMemory": [
        6,
        "cb58247752ab198152835901d77bc88ea8e87e3ae15a36e69de46e5dab40fd9c"
    ],
    "RattleDenotation": [
        14,
        "31b8cfac34ea3fa45c3ab4cbf67bae2c6cce98ab4bb05bbed0155d279db993bf"
    ],
    "RattleMachine": [
        12,
        "7d46e67a286dd39c03d1604f9dbfbf9feeca31efddf9f0d3dba569f0cb29eaa6"
    ],
    "RattleGuarantees": [
        12,
        "4eb244602ea4568942e68a8eade21b4652660f7b9fa3f75fabd905d046e19af4"
    ],
    "RattleLinuxInputs": [
        2,
        "39fa8413f9ffd671ca8b9c017fff2504b4b91d8d7b0ac02eb645125aa2b56902"
    ],
    "RattleAssembly": [
        32,
        "b35c99555587ece600b2f24aab0d872edce2d2f513cc94ad32fb1e71ef99ef5a"
    ],
    "RattleRoutines": [
        4,
        "ab9817e5f14f659c7122f997a43aaa31b64453d807f66c558ed12903efabfce3"
    ],
    "RattleCallTable": [
        27,
        "13e1875d70c9f5b384d5c74178070d31f75283a384dbdab8c1b36d079173bcf4"
    ],
    "RattleLinux": [
        10,
        "87bf7e8a3fe96c7f9c2aaae9bc9e0e20e53cc069df3bba9e7d596b55323eb457"
    ],
    "RattleAssertions": [
        8,
        "6e76fb42ceb601ce92ab07db9dd1acb130481a0c98e3f42c5ed7eccf990e90d4"
    ],
    "RattleTriples": [
        24,
        "f6d9ee10eb2494cb2394c8af804c096545e27df72d586bb6ef49fc5dae0c2fb8"
    ],
    "RattleOwnership": [
        44,
        "a067ce44ccee432c351ac28e4ef1cc88496f9391457743a9002171c8ffb082a0"
    ],
    "RattleSpecs": [
        54,
        "2d07e186544265c0365411f65355bbfc0bfb9cd084ee83f4e1e0373873961f76"
    ],
    "RattleLinuxSignatures": [
        4,
        "5980997fe28ee24498c9008336d4a62abd1cc081bda63e317d42da2e426b8699"
    ],
    "RattleDescriptions": [
        60,
        "cf1754a895ad61c8296298a0e26bde748f70bdb179956f167ddafd0a86065d3d"
    ],
    "RattleGenerated": [
        74,
        "627a0c1b58e7599c74188879507944e1e9d4de8684931e4cb41c82e9229301c6"
    ],
    "RattleSep": [
        190,
        "7bd824e2d7cbe2b236f0b064f4bfb4eaa0697b833c3eacdf3764290e08b45161"
    ],
    "RattleTypes": [
        66,
        "1a6985371f8d955500092cf19f750412556a80ed911650bb5c8e5048ac206231"
    ],
    "RattleContracts": [
        67,
        "0497a91b18e38f1d0c6a4675188c3f26f38da2a8ba713ba78ab73fa901206fa1"
    ],
    "RattleStatements": [
        95,
        "fa1438727709c28032602699677ca8faaa80da073d8f865877b92d2f27391b87"
    ],
    "RattleCoroutines": [
        12,
        "223ba2a603bcc4e8adf3ddfd8dda82028475dfbfc688b171cf0bf26b8bb9cb29"
    ],
    "RattleTyping": [
        95,
        "da1a1149b7c05e21f799f028ee60372e8b3b9393a2aa69d7562b56c4d9672b4b"
    ],
    "RattleFutures": [
        10,
        "d0f3c56b874ed8209e3852ee35bd793b942ff57b7164c49d075da56f658b5c68"
    ],
    "RattleGlue": [
        29,
        "d18f4ce94c86b2f7b1ca57bb12b9677e025f7b7f05f87b63af3f2ea77e91cd7e"
    ],
    "reals": [
        74,
        "b6b4b90c577e0a8f0c78f1ac074d56c5b1bb3fc93c713b0f5022a489eb82f2e6"
    ],
    "RattleFloats": [
        52,
        "58f26a870952f0c92f16722e9c4e284247747e0c5df09ed4f43610b0ff330e1a"
    ],
    "RattleForeign": [
        4,
        "1fc35f04ccfb3c45a71b1e643b1778a023cd2d886c262e276f130040b2368b6e"
    ],
    "RattleSwapping": [
        18,
        "f39008fdfff503d0a4e9d09b97918624dc1a766c0441f1d4e8d5aa1935c967d7"
    ],
    "text": [
        11,
        "7dc5274eb5666b2c282705a9ceadbd2db1fd1d0620c33970bff5483559b067c2"
    ],
    "RattleChecker": [
        206,
        "e36c26c6f13d8b4a650b99896345781b16e6ced8051063f137fd608fd5df5285"
    ],
    "RattleLinuxDescriptors": [
        9,
        "e0daf0fc6af21d8cab07154baae52ccecd7ef7767ccf5c9b3f6f91ad0d7b449d"
    ],
    "RattleReordering": [
        12,
        "bfe6d2e2b45c43921352ac13108e6350866b9ad60a718a617a8edb8a26675416"
    ],
    "RattleLinuxHost": [
        10,
        "9258d42514844e6b597124cce5df7977a8d768d5bf46272752c04c14658b5a17"
    ]
}

STD_DIRECT = {"core": (), "access": ("core", "os"), "alloc": ("core", "global"),
    "global": ("core",), "heap": ("core", "access", "os"), "os": ("core",),
    "std": ("core", "access", "alloc", "global", "heap", "os")}
STD_CONST_EVAL = {"alloc", "heap", "std"}
STD_UNPROVED = {
    "core": ("any-outline-unproved", "mem-unproved", "object-unproved", "slice-disjoint-unproved"),
    "alloc": ("alloc-unproved", "object-unproved", "vec-unproved"),
    "std": ("error-unproved", "object-unproved", "rc-object-counts-unproved",
            "string-unproved", "sync-arc-object-counts-unproved"),
}
PROTOBUF_SOURCES = {"src/lib.rt", "src/bounds.rt"}


def logic_root_specs(repo, verdict):
    return {name: ("external/" + repo + "+call_table+call_table/src" if place is None
                   else "external/" + repo + "/" + place)
            for name, place in LOGIC_ROOTS if verdict or name != "RattleLinuxHost"}




def require_scoped_record_bindings(graph, records, output_dir):
    # The redacted role records are also inputs to the real negative
    # controls and materialized verdict checks. Bind their primary IDs
    # independently of interface IDs or any nested loop variable.
    require(len(output_dir.parts) == 3 and output_dir.parts[0] == "bazel-out"
            and output_dir.parts[-1] == "bin" and set(records) == set(SCOPED),
            "wrong exact scoped record inventory or directory")
    primary_ids = [record["output_id"] for record in records.values()]
    require(len(primary_ids) == len(set(primary_ids)) == len(SCOPED),
            "competing exact scoped record output IDs")
    for name, (target, mnemonic, step) in SCOPED.items():
        record = records[name]
        output_id = record["output_id"]
        expected_path = str(output_dir / name)
        require(record["role"] == name and graph.path(output_id) == expected_path,
                "wrong exact scoped record primary output path")
        action = graph.producer(output_id)
        require(graph.owner(action) == "//:" + target and action["mnemonic"] == mnemonic,
                "wrong exact scoped record primary producer")
        sides = record["side_ids"]
        expected_paths = {expected_path + suffix for suffix in (SIDE if step == "contracts" else (".cache",))}
        require(len(sides) == len(set(sides)) == len(expected_paths)
                and {graph.path(i) for i in sides} == expected_paths
                and all(graph.producer(i) is action for i in sides)
                and {int(i) for i in action["outputIds"]} == {output_id, *sides},
                "wrong exact scoped record primary/side artifact association")


def check(value):
    graph = Graph(value)
    by_name = {}
    for path, claims in graph.claims.items():
        name = leaf(path)
        # A detached or duplicate basename anywhere in the graph cannot
        # substitute for one of our ten native outputs or two support roles.
        require(not any(name == prog + ".verdict.axioms" for prog in PROGRAMS),
                "declared native verdict axiom ledger")
        if name in SCOPED:
            require(name not in by_name and len(claims) == 1,
                    "competing scoped output")
            by_name[name] = claims[0]
    require(set(by_name) == set(SCOPED), "missing scoped proof action")
    output_dir = PurePosixPath(graph.path(by_name[LIB + ".theorem"][0])).parent
    require(len(output_dir.parts) == 3 and output_dir.parts[0] == "bazel-out"
            and output_dir.parts[-1] == "bin", "unexpected root output directory")

    compiler_id, rattle_repo, compiler_record = None, None, None
    logic_ids, logic_sources, logic_records = {}, {}, {}
    records = {}
    contract_producers = {}
    external_contract_records, external_proof_records, actual_interface_records = {}, {}, {}
    protobuf_repo = None

    def exact_action(path, mnemonic, owner):
        claims = graph.claims.get(path, [])
        require(len(claims) == 1, "missing or competing exact logic producer")
        number, action = claims[0]
        require(graph.producer(number) is action and graph.owner(action).lstrip("@") == owner.lstrip("@")
                and action["mnemonic"] == mnemonic, "wrong exact logic producer owner or mnemonic")
        return number, action

    def validate_logic_chain(repo):
        # Actual pinned bazel/BUILD.bazel has four hash stages; each
        # consumes just its immediate base hash and its own added sources.
        script = "external/" + repo + "/bazel/hash_library.sh"
        roots = logic_root_specs(repo, True)
        root_names = tuple(roots)
        require(len(root_names) == 42 and root_names[15] == "RattleRoutines"
                and root_names[16] == "RattleCallTable" and root_names[36] == "RattleSwapping"
                and root_names[37] == "text" and root_names[40] == "RattleReordering"
                and root_names[41] == "RattleLinuxHost", "wrong pinned logic stage partitions")
        stages = (("compiler_logic", root_names[:16], 494, 494),
                  ("stated_logic", root_names[16:37], 1017, 1511),
                  ("logic", root_names[37:41], 238, 1749),
                  ("linux_logic", root_names[41:], 10, 1759))
        prefix = output_dir / "external" / repo / "bazel"
        inherited, by_root, cumulative = set(), {}, []
        final_hashes = {}
        predecessor = None
        for stage, names, added_count, total_count in stages:
            path = str(prefix / (stage + ".hashes"))
            hid, action = exact_action(path, "Action", "@@" + repo + "//bazel:" + stage)
            inputs = graph.action_inputs(action)
            require({int(i) for i in action["outputIds"]} == {hid} and hid not in inputs,
                    "wrong exact logical hash output role")
            script_id = graph.source(action, script)
            words = expanded_args(action)
            header = "set -e\nexec > " + path + "\n"
            # Pinned Bazel 9.3.1 run_shell without arguments emits
            # exactly Bash -c command. The pinned command is below 64k.
            require(len(words) == 3 and words[:2] == ["/bin/bash", "-c"]
                    and words[2].startswith(header) and len(words[2]) <= 64000,
                    "wrong exact logical hash action shell")
            require_environment(action, {}, "wrong exact logical hash action environment")
            commands = words[2][len(header):].split("\n")
            predecessors = {i for i in inputs if graph.path(i).endswith(".hashes")}
            if predecessor is None:
                require(not predecessors, "unexpected compiler logical hash predecessor")
            else:
                require(predecessors == {predecessor} and commands
                        and commands[0] == "cat " + graph.path(predecessor),
                        "detached exact logical hash predecessor")
                commands = commands[1:]
            require(len(commands) == len(names), "wrong exact logical hash root count")
            staged, stage_roots = set(), {}
            for command, name in zip(commands, names):
                place = roots[name]
                command_prefix = "bash " + script + " " + name + " '" + place + "' "
                require(command.startswith(command_prefix), "wrong exact named logical hash root")
                relpaths = command[len(command_prefix):].split(" ")
                count, digest = PINNED_LOGIC_SOURCE_DIGESTS[name]
                require(len(relpaths) == len(set(relpaths)) == count
                        and hashlib.sha256(json.dumps(relpaths, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest() == digest
                        and all(rel.endswith(".antt") and all(part.replace("_", "").isalnum()
                                for part in rel[:-5].split("/")) for rel in relpaths)
                        and any("/" not in rel for rel in relpaths),
                        "wrong exact pinned logical root source inventory")
                ids = {graph.source(action, place + "/" + rel) for rel in relpaths}
                require(len(ids) == count and not staged.intersection(ids), "competing exact logical hash source IDs")
                staged.update(ids); stage_roots[name] = sorted(ids)
            require(staged == paths_of(graph, inputs, ".antt") and not inherited.intersection(staged)
                    and len(staged) == added_count, "wrong exact stage logical hash source inputs")
            require(inputs == staged | {script_id} | ({predecessor} if predecessor is not None else set()),
                    "wrong complete logical hash input closure")
            inherited.update(staged); by_root.update(stage_roots)
            cumulative.extend(name + "=" + roots[name] for name in names)
            require(len(inherited) == total_count, "wrong exact pinned logical source count")
            logic_records[stage] = {"output_id": hid, "script_id": script_id,
                                    "predecessor_id": predecessor, "added_source_count": added_count,
                                    "cumulative_source_count": total_count, "source_ids_by_root": stage_roots,
                                    "arguments_sha256": hashlib.sha256(json.dumps(words, separators=(",", ":")).encode()).hexdigest()}
            if stage in ("logic", "linux_logic"):
                final_hashes[stage] = (hid, set(inherited), list(cumulative), dict(by_root))
            predecessor = hid
        for linux, stage, checked in ((False, "logic", "checked_logic"),
                                     (True, "linux_logic", "checked_linux_logic")):
            hid, sources, selected_roots, root_ids = final_hashes[stage]
            path = str(prefix / checked)
            lid, action = exact_action(path, "RattleLogic", "@@" + repo + "//bazel:" + checked)
            inputs = graph.action_inputs(action); argv = expanded_args(action)
            expect_base = {logic_ids[False][0]} if linux else set()
            require({int(i) for i in action["outputIds"]} == {lid} and lid not in inputs
                    and one(argv, "--output") == path
                    and graph.declared(action, one(argv, "--logic-hashes")) == hid
                    and {i for i in inputs if graph.path(i).endswith(".hashes")} == {hid}
                    and values(argv, "--logic") == selected_roots
                    and paths_of(graph, inputs, ".antt") == sources
                    and {i for i in inputs if leaf(graph.path(i)) in ("checked_logic", "checked_linux_logic")}
                    == expect_base, "wrong exact checked logic roots/source inputs or predecessor")
            # Exact pinned proofs.bzl _checked_logic_impl and
            # _prover_action, with Bazel 9.3.1's empty $0 padding.
            # Do not accept substrings, comments or no-op launchers.
            exec_line = 'exec ' + graph.path(compiler_id) + ' "$@"'
            expected_lines = ["set -e"]
            if linux:
                core_path = graph.path(logic_ids[False][0])
                expected_lines += ["cp -RL " + core_path + "/. " + path,
                                   "chmod -R u+w " + path]
            expected_shell = "\n".join(expected_lines + [exec_line])
            require(len(argv) >= 5 and argv[:2] == ["/bin/bash", "-c"] and argv[3] == ""
                    and graph.declared(action, graph.path(compiler_id)) == compiler_id
                    and argv[2].split("\n")[-1] == exec_line,
                    "checked logic does not consume/invoke exact compiler")
            require(argv[2] == expected_shell, "checked Linux logic does not copy exact checked base"
                    if linux else "checked logic does not consume/invoke exact compiler")
            expected_args = ["logic", "--crate-name", checked, "--output", path,
                             "--threads", "12", "--logic-hashes", graph.path(hid)]
            expected_args += [word for root in selected_roots for word in ("--logic", root)]
            require(argv[4:] == expected_args, "wrong exact checked logic compiler arguments")
            require(inputs == sources | {compiler_id, hid} | expect_base,
                    "wrong complete checked logic input closure")
            require_environment(action, MALLOC_ENV, "wrong exact checked logic environment")
            logic_ids[linux] = lid, hid
            logic_sources[linux] = sources, selected_roots
            logic_records[checked] = {"output_id": lid, "hash_id": hid,
                "compiler_id": compiler_id, "predecessor_ids": sorted(expect_base),
                "root_count": len(selected_roots), "source_count": len(sources),
                "source_ids_by_root": root_ids,
                "arguments_sha256": hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest()}

    def bind_logic(action, arguments, linux=False):
        lid, hid = logic_ids[linux]
        sources, roots = logic_sources[linux]
        require(graph.declared(action, one(arguments, "--checked-logic")) == lid
                and graph.declared(action, one(arguments, "--logic-hashes")) == hid
                and values(arguments, "--logic") == roots
                and sources <= graph.action_inputs(action),
                "wrong exact scoped checked logic selectors or sources")
        return sources

    def interface_spec(crate, repo):
        if crate in (LIB, TEST):
            return "//:" + crate, str(output_dir / (crate + ".rti"))
        if crate == "fang_protobuf":
            # The canonical external repository name is fixed by the
            # actual RattleInterface producer and module pin.
            require(protobuf_repo is not None, "missing canonical protobuf module")
            return "@@" + protobuf_repo + "//:fang_protobuf", str(
                output_dir / "external" / protobuf_repo / "fang_protobuf.rti")
        require(crate in STD_CONTRACTS, "unexpected scoped interface crate")
        return "@@" + repo + "//library/" + crate + ":" + crate, str(
            output_dir / "external" / repo / "library" / crate / (crate + ".rti"))

    def std_below(crate):
        result = set(STD_DIRECT[crate])
        for direct in STD_DIRECT[crate]:
            result.update(std_below(direct))
        return result

    def direct_crates(crate):
        if crate in STD_CONTRACTS:
            return STD_DIRECT[crate]
        if crate == "fang_protobuf":
            return ("core", "std")
        if crate in (LIB, TEST):
            return ("core", "fang_protobuf", "std")
        if crate in HARNESSES:
            return ("core", TEST, "std")
        require(crate == "example", "unexpected actual crate role")
        return ("core", LIB, "std")

    def crate_sources(crate):
        if crate in STD_CONTRACTS:
            return "external/" + rattle_repo + "/library/" + crate + "/src/lib.rt", None
        if crate == "fang_protobuf":
            require(protobuf_repo is not None, "missing canonical protobuf module")
            prefix = "external/" + protobuf_repo + "/"
            return prefix + "src/lib.rt", {prefix + path for path in PROTOBUF_SOURCES}
        if crate in (LIB, TEST):
            return "src/lib.rt", SOURCE_FILES
        if crate == "example":
            return "tests/example.rt", {"tests/example.rt"}
        require(crate in HARNESSES, "unexpected scoped program crate")
        folder = "external/" + rattle_repo + "/bazel/harness/"
        root = folder + HARNESSES[crate]
        return root, {root, folder + "protocol.rt"}

    def source_inventory(crate, action, arguments, proof_step=False):
        root, sources = crate_sources(crate)
        require(arguments[-1] == root and arguments.count(root) == 1
                and (not proof_step or (one(arguments, "--untracked") == root
                                        and arguments[-2:] == ["--untracked", root])),
                "wrong exact crate root or final source selector")
        actual = paths_of(graph, graph.action_inputs(action), ".rt")
        if sources is None:
            prefix = str(PurePosixPath(root).parent) + "/"
            require(actual and graph.source(action, root) in actual
                    and all(graph.path(i).startswith(prefix)
                            and graph.source(action, graph.path(i)) == i for i in actual),
                    "wrong exact pinned standard source root")
            package = str(PurePosixPath(root).parents[1]) + "/"
            require_std_paths(crate, "src", [graph.path(i).removeprefix(package) for i in actual])
        else:
            require(actual == {graph.source(action, path) for path in sources},
                    "wrong exact original scoped crate source inventory")
        return sorted(actual)

    def verify_selected_interfaces(action, arguments, crate, include_codegen, own_paths=()):
        declared = graph.action_inputs(action)
        expected = direct_crates(crate)
        words = values(arguments, "--interface")
        require([leaf(path).removesuffix(".rti") for path in words] == list(expected),
                "wrong actual ordered direct crate interfaces")
        selected, codegen = [], []
        for dependency, path in zip(expected, words):
            i = graph.declared(action, path)
            selected.append(i)
            codegen.append(verify_interface(dependency, i)["codegen_id"])
        if not include_codegen:
            codegen = []
        codegen_paths = [graph.path(i) for i in codegen]
        for flag, extension, paths, ids in (("--interface", ".rti", words, selected),
                                            ("--codegen-interface", ".rtc", codegen_paths, codegen)):
            scanned = [(i, word) for i, word in enumerate(arguments)
                       if word.endswith(extension) and word not in own_paths]
            require(values(arguments, flag) == paths and [word for _, word in scanned] == paths
                    and all(i and arguments[i-1] == flag for i, _ in scanned)
                    and paths_of(graph, declared, extension) == set(ids)
                    and len(ids) == len(set(ids)), "detached or wrong actual interface/codegen IDs")
        return selected, codegen

    def verify_interface(crate, number):
        if number in actual_interface_records:
            entry = actual_interface_records[number]
            require(entry["crate"] == crate, "competing exact interface role")
            return entry
        owner, path = interface_spec(crate, rattle_repo)
        require(graph.path(number) == path, "wrong canonical interface path")
        action = graph.producer(number); args = expanded_args(action)
        side_path = path.removesuffix(".rti") + ".rtc"
        sides = [int(i) for i in action["outputIds"] if graph.path(i) == side_path]
        require(graph.owner(action).lstrip("@") == owner.lstrip("@")
                and action["mnemonic"] == "RattleInterface" and len(sides) == 1
                and graph.producer(sides[0]) is action
                and {int(i) for i in action["outputIds"]} == {number, sides[0]}
                and args[1] == "interface" and graph.declared(action, args[0]) == compiler_id
                and one(args, "--crate-name") == crate.split(".")[0]
                and one(args, "--output") == path and one(args, "--codegen-output") == side_path
                and args.count(path) == args.count(side_path) == 1
                and not graph.inputs_named(action, path) and not graph.inputs_named(action, side_path)
                and args.count("--tests") == int(crate == TEST)
                and not any(a.startswith("--tests=") or a.split("=", 1)[0] in
                    (FORBIDDEN-({"--library-crates"} if crate in STD_CONTRACTS else set())) |
                    {"--no-fallback", "--if-io-tests", "--checked-logic", "--logic-hashes", "--logic",
                     "--contracts", "--bodies", "--antt", "--spec", "--untracked"} for a in args),
                "wrong exact actual scoped interface producer")
        require_environment(action, MALLOC_ENV, "wrong exact interface environment")
        if crate in STD_CONTRACTS:
            require(one(args, "--library-crates") == crate, "wrong pinned standard interface library name")
        src_ids = source_inventory(crate, action, args)
        iface_ids, codegen_ids = verify_selected_interfaces(action, args, crate, True, (path, side_path))
        entry = {"crate": crate, "interface_id": number, "codegen_id": sides[0],
                 "source_ids": src_ids, "direct_iface_ids": iface_ids, "direct_codegen_ids": codegen_ids}
        actual_interface_records[number] = entry
        return entry

    def local_antt_path(word, repo):
        path = word.split("=", 1)[-1]
        if path.endswith(".antt") and (not path.startswith("external/")
                or path.startswith("external/" + repo + "/bazel/harness/")):
            return path
        return None

    def bind_antt(action, arguments, repo, proof_paths):
        expected = {"Lib.antt=" + path for path in proof_paths}
        require(set(values(arguments, "--antt")) == expected
                and not values(arguments, "--spec"), "wrong exact proof inputs")
        scanned = [(i, arg, local_antt_path(arg, repo)) for i, arg in enumerate(arguments)
                   if local_antt_path(arg, repo)]
        require(len(scanned) == len(expected) and {arg for _, arg, _ in scanned} == expected
                and all(i > 0 and arguments[i-1] == "--antt" for i, _, _ in scanned),
                "bare, repeated or wrong-selector local AnTT word")
        named = {graph.source(action, path) for _, _, path in scanned}
        declared = {i for i in graph.action_inputs(action) if local_antt_path(graph.path(i), repo)}
        require(len(named) == len(scanned) and declared == named,
                "unselected or detached declared local AnTT source")
        return named

    def output_side(action, number, suffix):
        path = graph.path(number) + suffix
        outputs = [int(i) for i in action["outputIds"] if graph.path(i) == path]
        require(len(outputs) == 1 and graph.producer(outputs[0]) is action,
                "missing or detached same-producer side artifact")
        return outputs[0]

    def output_set(action, number, suffixes):
        sides = {suffix: output_side(action, number, suffix) for suffix in suffixes}
        require({int(i) for i in action["outputIds"]} == {number, *sides.values()},
                "unexpected scoped action outputs")
        return sides

    def named_external_antt(crate, action, arguments, step):
        named = values(arguments, "--antt")
        require(not values(arguments, "--spec"), "unexpected external proof spec selector")
        root, _ = crate_sources(crate)
        prefix = str(PurePosixPath(root).parents[1]) + "/"
        if crate == "fang_protobuf":
            require(named == ([("Lib.antt=" + prefix + "proofs/Lib.antt")]
                              if step == "theorem" else []), "wrong exact Protobuf proof source")
        else:
            allowed = (prefix + "proofs/",) if step == "theorem" else (
                prefix + "specs/", prefix + "lemmas/", prefix + "proofs/")
            require(all("=" in word and word.split("=", 1)[1].startswith(allowed)
                        and word.split("=", 1)[1].endswith(".antt") for word in named),
                    "wrong pinned standard named proof source")
            relative = [word.split("=", 1)[1].removeprefix(prefix) for word in named]
            require_std_paths(crate, "proof" if step == "theorem" else "contract", relative)
            def expected_name(path):
                if step == "theorem":
                    return path.removeprefix("proofs/")
                if path.startswith("lemmas/"):
                    return "Lemmas/" + path.removeprefix("lemmas/")
                if path.startswith("proofs/"):
                    return "../" + path
                return path.removeprefix("specs/")
            require(all(word.split("=", 1)[0] == expected_name(path)
                        for word, path in zip(named, relative)), "wrong pinned standard proof selector name")
        scanned = [(i, word) for i, word in enumerate(arguments) if word.endswith(".antt")]
        require([word for _, word in scanned] == named
                and all(i and arguments[i-1] == "--antt" for i, _ in scanned),
                "bare, repeated or wrong external proof source selector")
        ids = {graph.source(action, word.split("=", 1)[1]) for word in named}
        require(len(ids) == len(named) and paths_of(graph, graph.action_inputs(action), ".antt")
                == logic_sources[False][0] | ids, "unexpected declared external proof or logical source")
        return sorted(ids)

    def verify_contract_selection(action, arguments, crate, step, expected, own_output=None):
        named = values(arguments, "--contracts")
        own_index = None
        if own_output is not None:
            require(one(arguments, "--output") == own_output and arguments.count(own_output) == 1
                    and not graph.inputs_named(action, own_output), "wrong external own contract output role")
            own_index = arguments.index("--output") + 1
        scanned = [(i, word) for i, word in enumerate(arguments)
                   if word.endswith(".contracts") and i != own_index]
        require([word for _, word in scanned] == named
                and all(i and arguments[i-1] == "--contracts" for i, _ in scanned)
                and {leaf(word).removesuffix(".contracts") for word in named} == expected
                and len(named) == len(expected), "wrong exact external contract role closure")
        ids, side_ids = set(), set()
        for word in named:
            i = graph.declared(action, word)
            actual, sides = bind_contract(i)
            require(actual == leaf(word).removesuffix(".contracts"), "wrong exact external contract producer role")
            ids.add(i)
            needed = ((".layouts",) if step == "typing" else
                      (".below", ".records") if step == "theorem" and actual == crate else (".below",))
            for suffix in needed:
                sid = sides[suffix]
                require(graph.declared(action, word + suffix) == sid, "detached exact external contract side producer")
                side_ids.add(sid)
        inputs = graph.action_inputs(action)
        require(ids == paths_of(graph, inputs, ".contracts")
                and side_ids == {i for i in inputs if ".contracts." in leaf(graph.path(i))}
                and not any(".contracts." in leaf(value) for value in arguments),
                "wrong external contract primary or private side input set")
        return sorted(ids), sorted(side_ids)

    def checked_external_proof(crate, action, arguments, step):
        require(not any(a.split("=", 1)[0] in
                    (FORBIDDEN-({"--library-crates", "--unproved-module", "--sliced"}
                                if crate in STD_CONTRACTS and step == "theorem" else
                                {"--library-crates"} if step == "contracts" else set())) |
                    {"--no-fallback", "--if-io-tests", "--tests", "--bodies", "--image"}
                    for a in arguments), "forbidden external proof selection")
        require_environment(action, MALLOC_ENV, "wrong exact external proof or contract environment")
        bind_logic(action, arguments, False)
        if step == "contracts":
            selection = one(arguments, "--library-crates").split(",")
            expected = std_below(crate) | {crate} if crate in STD_CONTRACTS else STD_CONTRACTS
            require(set(selection) == expected and len(selection) == len(expected),
                    "wrong exact external library contract selection")
        elif crate in STD_CONTRACTS:
            require(one(arguments, "--library-crates") == crate and arguments.count("--sliced") == 1
                    and not any(a.startswith("--sliced=") for a in arguments)
                    and sorted(values(arguments, "--unproved-module")) == sorted(STD_UNPROVED.get(crate, ())),
                    "wrong exact existing pinned standard theorem selection")

    def bind_contract(number):
        if number in contract_producers:
            return contract_producers[number]
        action = graph.producer(number)
        output = graph.path(number)
        owner = graph.owner(action)
        filename = leaf(output)
        require(action["mnemonic"] == "RattleContracts" and filename.endswith(".contracts"),
                "wrong contract producer mnemonic")
        crate = filename.removesuffix(".contracts")
        if crate in (LIB, TEST):
            require(owner == "//:" + crate and by_name[filename][0] == number,
                    "wrong local contract producer")
        elif crate == "fang_protobuf":
            repo, label = scoped_external(owner, "fang_protobuf")
            require(label == "//:fang_protobuf" and repo == protobuf_repo and output ==
                    str(output_dir / "external" / repo / filename),
                    "wrong protobuf contract producer")
        else:
            repo, label = scoped_external(owner, "rattle")
            require(repo == rattle_repo and label == "//library/" + crate + ":" + crate
                    and output == str(output_dir / "external" / repo / "library" / crate / filename),
                    "wrong standard library contract producer")
        arguments = expanded_args(action)
        require(len(arguments) >= 3 and arguments[1] == "contracts"
                and one(arguments, "--output") == output
                and one(arguments, "--crate-name") == crate.split(".")[0]
                and graph.declared(action, arguments[0]) == compiler_id
                and graph.declared(action, one(arguments, "--checked-logic")) == logic_ids[False][0]
                and graph.declared(action, one(arguments, "--logic-hashes")) == logic_ids[False][1],
                "detached contract producer command, compiler or logic")
        sides = output_set(action, number, SIDE)
        if crate in STD_CONTRACTS | {"fang_protobuf"}:
            checked_external_proof(crate, action, arguments, "contracts")
            src = source_inventory(crate, action, arguments, True)
            iface, layout = verify_selected_interfaces(action, arguments, crate, crate in STD_CONST_EVAL)
            ant = named_external_antt(crate, action, arguments, "contracts")
            expected = std_below(crate) if crate in STD_CONTRACTS else STD_CONTRACTS
            ids, side_ids = verify_contract_selection(action, arguments, crate, "contracts", expected, output)
            iface_record = next((entry for entry in actual_interface_records.values() if entry["crate"] == crate), None)
            require(iface_record is not None and src == iface_record["source_ids"]
                    and iface == iface_record["direct_iface_ids"], "external contract differs from actual interface sources")
            external_contract_records[crate] = {"output_id": number, "source_ids": src, "proof_source_ids": ant,
                "direct_iface_ids": iface, "codegen_ids": layout, "contract_ids": ids, "side_ids": side_ids}
        contract_producers[number] = (crate, sides)
        return contract_producers[number]

    # Validate the ten proof roles and two local contract support actions
    # before traversing their actual declared contract dependencies.
    for name, (target, mnemonic, step) in SCOPED.items():
        role_output_id, action = by_name[name]
        output = graph.path(role_output_id)
        require(graph.producer(role_output_id) is action and graph.owner(action) == "//:" + target
                and action["mnemonic"] == mnemonic and output == str(output_dir / name),
                "wrong scoped producer/owner/directory")
        sides = output_set(action, role_output_id, SIDE if step == "contracts" else (".cache",))
        arguments = expanded_args(action)
        require(len(arguments) >= 3 and arguments[1] == step
                and one(arguments, "--output") == output
                and one(arguments, "--crate-name") == target.split(".")[0],
                "unexpected scoped compiler command")
        forbidden = FORBIDDEN - ({"--library-crates"} if step == "contracts" else set())
        require(not any(arg.split("=", 1)[0] in forbidden
                        or arg.startswith(("--no-fallback=", "--tests="))
                        for arg in arguments), "forbidden scoped proof flag")
        if step == "contracts":
            library_names = one(arguments, "--library-crates").split(",")
            require(len(library_names) == len(STD_CONTRACTS)
                    and set(library_names) == STD_CONTRACTS,
                    "wrong pinned standard contract selection")
        require(arguments.count("--tests") == (1 if target == TEST else 0)
                and arguments.count("--no-fallback") == (1 if step == "verdict" else 0),
                "wrong test or fallback selection")
        require_environment(action, MALLOC_ENV, "wrong exact scoped proof environment")
        compiler = graph.declared(action, arguments[0])
        compiler_action = graph.producer(compiler)
        repo, label = scoped_external(graph.owner(compiler_action), "rattle")
        require(label == "//:bootstrapped" and compiler_action["mnemonic"] == "Genrule"
                and arguments[0] == str(output_dir / "external" / repo / "rattle"),
                "wrong bootstrapped compiler producer")
        if compiler_id is None:
            compiler_id, rattle_repo = compiler, repo
            build_source = "external/" + repo + "/build/rattle"
            setup = "external/bazel_tools/tools/genrule/genrule-setup.sh"
            source_id = graph.source(compiler_action, build_source)
            setup_id = graph.source(compiler_action, setup)
            exact_copy = ["/bin/bash", "-c", "source " + setup + "; cp " + build_source + " " + arguments[0]]
            require(expanded_args(compiler_action) == exact_copy, "wrong exact bootstrapped compiler copy command")
            require(graph.action_inputs(compiler_action) == {source_id, setup_id}
                    and [int(i) for i in compiler_action["outputIds"]] == [compiler_id]
                    and graph.path_ids[arguments[0]] == {compiler_id}
                    and compiler_id not in graph.action_inputs(compiler_action),
                    "wrong complete bootstrapped compiler input/output closure")
            require_environment(compiler_action, GENRULE_ENV, "wrong exact bootstrapped compiler environment")
            compiler_record = {"output_id": compiler_id, "source_id": source_id, "setup_id": setup_id,
                "arguments_sha256": hashlib.sha256(json.dumps(exact_copy, separators=(",", ":")).encode()).hexdigest()}
            validate_logic_chain(repo)
        require(compiler_id == compiler and rattle_repo == repo,
                "different scoped compiler artifact IDs")
        compiler_source_id = compiler_record["source_id"]
        linux = step == "verdict"
        exact_logic_sources = bind_logic(action, arguments, linux)
        logic_id, hash_id = logic_ids[linux]
        expected_roots = logic_sources[linux][1]
        declared = graph.action_inputs(action)

        source_step = step in ("contracts", "theorem")
        io = target == "codec_test_io_harness"
        if target in (LIB, TEST):
            crates = ["core", "fang_protobuf", "std"]
        elif target in HARNESSES:
            crates = ["core", TEST, "std"]
        else:
            crates = ["core", LIB, "std"]
        source_ifaces = values(arguments, "--interface")
        io_paths = values(arguments, "--if-io-tests")
        actual_iface_paths = source_ifaces if source_step else io_paths
        if source_step or io:
            require([leaf(path).removesuffix(".rti") for path in actual_iface_paths] == crates,
                    "wrong ordered direct interfaces")
        else:
            require(not actual_iface_paths, "unexpected non-source interfaces")
        if "fang_protobuf" in crates and source_step:
            proto_path = source_ifaces[1]
            proto = graph.producer(graph.declared(action, proto_path))
            canonical, label = scoped_external(graph.owner(proto), "fang_protobuf")
            require(label == "//:fang_protobuf", "wrong protobuf interface owner")
            if protobuf_repo is None:
                protobuf_repo = canonical
            require(protobuf_repo == canonical, "different protobuf interface module")
        expected = [interface_spec(crate, repo) for crate in crates] if source_step or io else []
        expected_paths = [path for _, path in expected]
        require(source_ifaces == (expected_paths if source_step else [])
                and io_paths == (expected_paths if io else []), "wrong exact interface selectors")
        iface_words = [(i, a) for i, a in enumerate(arguments) if a.endswith(".rti")]
        require([a for _, a in iface_words] == source_ifaces + io_paths
                and all(i > 0 and arguments[i-1] == ("--interface" if j < len(source_ifaces) else "--if-io-tests")
                        for j, (i, _) in enumerate(iface_words)), "bare or wrong-selector interface argument")
        interface_ids, codegen_ids = [], []
        for crate, (expected_owner, path) in zip(crates, expected):
            interface_id = graph.declared(action, path)
            interface = graph.producer(interface_id)
            args = expanded_args(interface)
            side_path = path.removesuffix(".rti") + ".rtc"
            side = [int(i) for i in interface["outputIds"] if graph.path(i) == side_path]
            require(graph.owner(interface).lstrip("@") == expected_owner.lstrip("@")
                    and interface["mnemonic"] == "RattleInterface" and len(side) == 1
                    and graph.producer(side[0]) is interface
                    and {int(i) for i in interface["outputIds"]} == {interface_id, side[0]}
                    and len(args) >= 3 and args[1] == "interface"
                    and graph.declared(interface, args[0]) == compiler_id
                    and one(args, "--crate-name") == crate.split(".")[0]
                    and one(args, "--output") == path
                    and one(args, "--codegen-output") == side_path
                    and args.count("--tests") == int(crate == TEST)
                    and not any(a.startswith("--tests=") for a in args),
                    "detached or wrong actual scoped interface producer")
            verify_interface(crate, interface_id)
            interface_ids.append(interface_id)
            if source_step and target in (LIB, TEST):
                codegen_ids.append(side[0])
        require(paths_of(graph, declared, ".rti") == set(interface_ids),
                "unselected or detached declared interface input")
        codegen_paths = [graph.path(i) for i in codegen_ids]
        codegen_words = [(i, a) for i, a in enumerate(arguments) if a.endswith(".rtc")]
        require(values(arguments, "--codegen-interface") == codegen_paths
                and [a for _, a in codegen_words] == codegen_paths
                and all(i > 0 and arguments[i-1] == "--codegen-interface" for i, _ in codegen_words)
                and paths_of(graph, declared, ".rtc") == set(codegen_ids),
                "wrong selected codegen-interface IDs")
        for identifier in codegen_ids:
            require(graph.declared(action, graph.path(identifier)) == identifier, "detached codegen-interface side")
        io_interface_ids = interface_ids if io else []
        source_ids = []
        if step in ("contracts", "theorem"):
            if target in (LIB, TEST):
                root, sources = "src/lib.rt", SOURCE_FILES
                proof_paths = {"proofs/Lib.antt"} if step == "theorem" else set()
            elif target == "example":
                root, sources, proof_paths = "tests/example.rt", {"tests/example.rt"}, set()
            else:
                harness = "external/" + repo + "/bazel/harness/"
                root = harness + HARNESSES[target]
                sources = {root, harness + "protocol.rt"}
                proof_paths = {harness + "proofs/Lib.antt"} if target == "codec_test_io_harness" else set()
            require(arguments.count(root) == 1 and one(arguments, "--untracked") == root
                    and arguments[arguments.index("--untracked") + 1:] == [root],
                    "wrong native crate root or untracked selector position")
            source_ids = sorted(graph.source(action, path) for path in sources | proof_paths)
            require(paths_of(graph, declared, ".rt") == {graph.source(action, path) for path in sources},
                    "unexpected declared crate source")
            local_antt_ids = sorted(bind_antt(action, arguments, repo, proof_paths))
        else:
            local_antt_ids = sorted(bind_antt(action, arguments, repo, set()))
            require(not paths_of(graph, declared, ".rt") and not values(arguments, "--untracked"),
                    "unexpected detached proof source argument")
        require(paths_of(graph, declared, ".antt") == exact_logic_sources | set(local_antt_ids),
                "unexpected declared scoped proof or logical source")
        records[name] = {"role": name, "output_id": role_output_id,
                         "side_ids": list(sides.values()), "source_ids": source_ids,
                         "io_interface_ids": io_interface_ids,
                         "interface_ids": interface_ids, "codegen_interface_ids": codegen_ids,
                         "local_antt_ids": local_antt_ids,
                         "pinned_logic_root_count": len(expected_roots),
                         "pinned_logic_source_count": len(exact_logic_sources),
                         "logic_source_id_binding_sha256": hashlib.sha256(json.dumps(sorted(exact_logic_sources)).encode()).hexdigest(),
                         "compiler_id": compiler, "compiler_source_id": compiler_source_id,
                         "checked_logic_id": logic_id,
                         "logic_hash_id": hash_id}

    require_scoped_record_bindings(graph, records, output_dir)
    require(all(records[name]["output_id"] == by_name[name][0] for name in SCOPED),
            "detached exact configured scoped record ID")

    def role_id(name):
        return by_name[name][0]

    for name, (target, mnemonic, step) in SCOPED.items():
        _, action = by_name[name]
        arguments = expanded_args(action)
        ids = graph.action_inputs(action)
        # Each --contracts argument must be exactly one actual declared input
        # and vice versa. Side IDs must originate at that same producer.
        declared = paths_of(graph, ids, ".contracts")
        named_paths = values(arguments, "--contracts")
        # Every contract path in argv must be the value of an immediately
        # preceding exact --contracts selector, exactly once and in the
        # same order. No bare or other-selector contract arguments.
        own_output_index = None
        if step == "contracts":
            # The pinned producer's one validated --output is not an
            # input. Exempt precisely that argument index, never a path
            # globally, and never its declared input identity.
            output = graph.path(role_id(name))
            require(one(arguments, "--output") == output and arguments.count(output) == 1
                    and not graph.inputs_named(action, output), "repeated or detached own contracts output")
            own_output_index = arguments.index("--output") + 1
        argv_paths = [(i, arg) for i, arg in enumerate(arguments)
                      if arg.endswith(".contracts") and i != own_output_index]
        require([arg for _, arg in argv_paths] == named_paths and
                all(i > 0 and arguments[i-1] == "--contracts" for i, _ in argv_paths),
                "unselected, repeated or wrong-selector contract argv value")
        named = {graph.declared(action, path) for path in named_paths}
        require(named == declared and len(named) == len(named_paths),
                "detached or unreferenced contract input")
        sides = {".below": set(), ".layouts": set(), ".records": set()}
        local, contract_names = set(), set()
        for number in named:
            crate, output_sides = bind_contract(number)
            require(crate not in contract_names, "competing contract crate")
            contract_names.add(crate)
            if crate in (LIB, TEST):
                local.add(crate)
            if step in ("contracts", "theorem"):
                sides[".below"].add(output_sides[".below"])
                if crate == target:
                    sides[".records"].add(output_sides[".records"])
            elif step == "typing":
                sides[".layouts"].add(output_sides[".layouts"])
        for suffix, expected in sides.items():
            require(paths_of(graph, ids, ".contracts" + suffix) == expected,
                    "wrong same-producer contract side inputs")
        require({i for i in ids if ".contracts." in leaf(graph.path(i))} == set().union(*sides.values())
                and not any(".contracts." in leaf(arg) for arg in arguments),
                "unexpected private contract side input or selector")
        expected_local = (
            {LIB} if name == LIB + ".theorem" or target == "example" and step == "theorem"
            else {TEST} if name == TEST + ".linked-theorem" or target in HARNESSES and step == "theorem"
            else set()
        )
        expected_external = (
            set() if step == "verdict" else STD_CONTRACTS | (
                {"fang_protobuf"} if target in (LIB, TEST) else set()
            )
        )
        require(local == expected_local and contract_names == expected_external | expected_local,
                "wrong pinned native/external contract producer selection")
        records[name]["contract_ids"] = sorted(named)
        records[name]["contract_side_ids"] = sorted(set().union(*sides.values()))
        if step == "typing":
            expected = role_id(LIB + ".theorem")
            own_output = graph.path(role_id(name))
            bind_arg(graph, action, arguments, expected)
            require_shared_typing_words(arguments, own_output, graph.path(expected))
            proof_inputs = {i for i in ids if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))}
            require(proof_inputs == {expected} and not graph.inputs_named(action, own_output),
                    "wrong exact shared typing theorem input IDs")
            records[name]["proof_input_ids"] = [expected]
        elif step == "verdict":
            library = LIB + ".typing" if target == "example" else TEST + ".linked-theorem"
            expected = [role_id(target + ".theorem"), role_id(library)]
            for number in expected:
                bind_arg(graph, action, arguments, number)
            declared_local = {i for i in ids if leaf(graph.path(i)) in PROOF_ROLES}
            require(declared_local == set(expected), "wrong local verdict theorem inputs")
            positional = [(i, a) for i, a in enumerate(arguments)
                          if a.endswith((".theorem", ".linked-theorem", ".typing"))]
            words = [a for _, a in positional]
            proof_ids = {graph.declared(action, a) for a in words}
            require(len(proof_ids) == len(words)
                    and all(i and not arguments[i-1].startswith("--") for i, _ in positional)
                    and proof_ids == {i for i in ids if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))},
                    "unselected or detached declared verdict proof input")
            external_names = set()
            for identifier in proof_ids - set(expected):
                path = graph.path(identifier)
                crate = leaf(path).rsplit(".", 1)[0]
                require(crate not in external_names and crate in STD_CONTRACTS | {"fang_protobuf"},
                        "unexpected external verdict proof crate")
                owner, interface_path = interface_spec(crate, rattle_repo)
                folder = PurePosixPath(interface_path).parent
                extension = ".theorem" if crate in STD_CONTRACTS else ".typing"
                require(path == str(folder / (crate + extension)), "wrong external verdict proof selection")
                producer = graph.producer(identifier)
                command = expanded_args(producer)
                require(graph.owner(producer).lstrip("@") == owner.lstrip("@")
                        and producer["mnemonic"] == ("RattleTheorem" if crate in STD_CONTRACTS else "RattleTyping")
                        and command[1] == extension[1:] and one(command, "--output") == path
                        and one(command, "--crate-name") == crate
                        and graph.declared(producer, command[0]) == compiler_id
                        and graph.declared(producer, one(command, "--checked-logic")) == logic_ids[False][0]
                        and graph.declared(producer, one(command, "--logic-hashes")) == logic_ids[False][1],
                        "wrong external verdict proof producer")
                if crate in STD_CONTRACTS:
                    checked_external_proof(crate, producer, command, "theorem")
                    require({graph.path(i) for i in producer["outputIds"]} == {path, path + ".cache"},
                            "wrong pinned standard theorem output roles")
                    src = source_inventory(crate, producer, command, True)
                    direct, codegen = verify_selected_interfaces(producer, command, crate, crate in STD_CONST_EVAL)
                    ant = named_external_antt(crate, producer, command, "theorem")
                    cids, sids = verify_contract_selection(producer, command, crate, "theorem", std_below(crate) | {crate})
                    standard_contract = external_contract_records[crate]
                    require(src == standard_contract["source_ids"]
                            and direct == standard_contract["direct_iface_ids"],
                            "pinned standard theorem differs from actual contract source/interface")
                    external_proof_records[crate] = {"output_id": identifier, "source_ids": src,
                        "direct_iface_ids": direct, "codegen_ids": codegen, "proof_source_ids": ant,
                        "contract_ids": cids, "side_ids": sids, "pinned_sliced": True,
                        "existing_unproved_modules": sorted(STD_UNPROVED.get(crate, ()))}
                else:
                    # Protobuf is unsliced. Its actual shared typing must
                    # read its own theorem from the same package and compiler.
                    require(not any(a.split("=", 1)[0] in FORBIDDEN |
                                    {"--no-fallback", "--tests"} for a in command), "forbidden protobuf proof selection")
                    theorem_path = str(folder / (crate + ".theorem"))
                    theorem_id = graph.declared(producer, theorem_path)
                    bind_arg(graph, producer, command, theorem_id)
                    require_shared_typing_words(command, path, theorem_path)
                    require(not graph.inputs_named(producer, path) and
                            {i for i in graph.action_inputs(producer) if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))}
                            == {theorem_id}, "detached protobuf shared theorem")
                    theorem = graph.producer(theorem_id)
                    args = expanded_args(theorem)
                    require(graph.owner(theorem).lstrip("@") == owner.lstrip("@")
                            and theorem["mnemonic"] == "RattleTheorem"
                            and args[1] == "theorem" and one(args, "--output") == theorem_path
                            and one(args, "--crate-name") == crate
                            and graph.declared(theorem, args[0]) == compiler_id
                            and graph.declared(theorem, one(args, "--checked-logic")) == logic_ids[False][0]
                            and graph.declared(theorem, one(args, "--logic-hashes")) == logic_ids[False][1]
                            and not any(a.split("=", 1)[0] in FORBIDDEN |
                                        {"--no-fallback", "--tests"} for a in args), "wrong protobuf shared theorem")
                    checked_external_proof(crate, producer, command, "typing")
                    checked_external_proof(crate, theorem, args, "theorem")
                    require({graph.path(i) for i in producer["outputIds"]} == {path, path + ".cache"}
                            and {graph.path(i) for i in theorem["outputIds"]} == {theorem_path, theorem_path + ".cache"},
                            "wrong exact Protobuf proof output roles")
                    src = source_inventory(crate, theorem, args, True)
                    direct, codegen = verify_selected_interfaces(theorem, args, crate, False)
                    ant = named_external_antt(crate, theorem, args, "theorem")
                    cids, sides = verify_contract_selection(theorem, args, crate, "theorem", STD_CONTRACTS | {crate})
                    typed_ids, typed_sides = verify_contract_selection(producer, command, crate, "typing", STD_CONTRACTS)
                    typed_inputs = graph.action_inputs(producer)
                    require(not any(paths_of(graph, typed_inputs, suffix) for suffix in (".rt", ".rti", ".rtc"))
                            and not any(values(command, flag) for flag in ("--untracked", "--interface", "--codegen-interface"))
                            and not named_external_antt(crate, producer, command, "typing")
                            and src == external_contract_records[crate]["source_ids"]
                            and direct == external_contract_records[crate]["direct_iface_ids"],
                            "detached Protobuf proof source or typing boundary")
                    external_proof_records[crate] = {"output_id": identifier, "theorem_id": theorem_id,
                        "source_ids": src, "direct_iface_ids": direct, "codegen_ids": codegen,
                        "proof_source_ids": ant, "contract_ids": cids, "side_ids": sides,
                        "typed_contract_ids": typed_ids, "typed_side_ids": typed_sides}
                    records[name]["protobuf_shared_theorem_id"] = theorem_id
                external_names.add(crate)
            require(external_names == STD_CONTRACTS | {"fang_protobuf"},
                    "wrong external verdict proof closure")
            records[name]["proof_input_ids"] = expected
            records[name]["external_proof_input_ids"] = sorted(proof_ids - set(expected))

            # The pinned unsliced program's verdict takes the full body
            # hints plus theorems. Bind exact declared IDs and their actual
            # compiler producers; this does not prove external bodies.
            body_paths = values(arguments, "--bodies")
            body_words = [(i, a) for i, a in enumerate(arguments) if a.endswith(".rtb")]
            require([a for _, a in body_words] == body_paths and
                    all(i > 0 and arguments[i-1] == "--bodies" for i, _ in body_words),
                    "bare or wrong-selector bodies argument")
            body_ids = {graph.declared(action, p) for p in body_paths}
            require(len(body_ids) == len(body_paths) and body_ids == paths_of(graph, ids, ".rtb"),
                    "unselected or detached declared bodies input")
            library_body = LIB if target == "example" else TEST
            body_crates = set()
            for identifier in body_ids:
                path = graph.path(identifier)
                crate = leaf(path).removesuffix(".rtb")
                require(crate not in body_crates, "competing verdict body crate")
                body_crates.add(crate)
                if crate == target:
                    expected_owner, folder = "//:" + target, output_dir
                else:
                    expected_owner, interface_path = interface_spec(crate, rattle_repo)
                    folder = PurePosixPath(interface_path).parent
                body = graph.producer(identifier)
                body_args = expanded_args(body)
                rtg = str(PurePosixPath(path).with_suffix(".rtg"))
                export = [int(i) for i in body["outputIds"] if graph.path(i) == rtg]
                require(path == str(folder / (crate + ".rtb"))
                        and graph.owner(body).lstrip("@") == expected_owner.lstrip("@")
                        and body["mnemonic"] == "RattleBodies"
                        and len(export) == 1 and graph.producer(export[0]) is body
                        and {int(i) for i in body["outputIds"]} == {identifier, export[0]}
                        and body_args[1] == "bodies" and one(body_args, "--output") == path
                        and one(body_args, "--export-output") == rtg
                        and one(body_args, "--crate-name") == crate.split(".")[0]
                        and graph.declared(body, body_args[0]) == compiler_id
                        and body_args.count("--tests") == int(crate == TEST)
                        and not any(a.startswith("--tests=") for a in body_args),
                        "detached or wrong actual verdict body producer")
                require_environment(body, MALLOC_ENV, "wrong exact body environment")
                if crate in STD_CONTRACTS | {"fang_protobuf"}:
                    require(not any(a.split("=", 1)[0] in
                                (FORBIDDEN-({"--library-crates"} if crate in STD_CONTRACTS else set())) |
                                {"--no-fallback", "--if-io-tests", "--tests", "--checked-logic", "--logic-hashes",
                                 "--logic", "--contracts", "--antt", "--spec", "--untracked", "--bodies", "--image"}
                                for a in body_args), "forbidden actual external body selection")
                    if crate in STD_CONTRACTS:
                        require(one(body_args, "--library-crates") == crate, "wrong pinned standard body library name")
                    src = source_inventory(crate, body, body_args)
                    direct, codegen = verify_selected_interfaces(body, body_args, crate, True)
                    known = external_proof_records[crate]
                    require(src == known["source_ids"] and direct == known["direct_iface_ids"]
                            and not any(".contracts" in leaf(graph.path(i)) or
                                        graph.path(i).endswith((".theorem", ".typing", ".linked-theorem", ".rtb"))
                                        for i in graph.action_inputs(body)),
                            "external body differs from exact established proof source/interface")
                    known["body_id"] = identifier
                    known["body_codegen_ids"] = codegen
                if crate in (LIB, TEST, target):
                    if crate in (LIB, TEST):
                        body_root, body_sources = "src/lib.rt", SOURCE_FILES
                        theorem_role = LIB + ".theorem" if crate == LIB else TEST + ".linked-theorem"
                    elif target == "example":
                        body_root, body_sources = "tests/example.rt", {"tests/example.rt"}
                        theorem_role = target + ".theorem"
                    else:
                        prefix = "external/" + rattle_repo + "/bazel/harness/"
                        body_root = prefix + HARNESSES[target]
                        body_sources = {body_root, prefix + "protocol.rt"}
                        theorem_role = target + ".theorem"
                    declared_body = graph.action_inputs(body)
                    require(body_args[-1] == body_root and body_args.count(body_root) == 1
                            and paths_of(graph, declared_body, ".rt") ==
                                {graph.source(body, path) for path in body_sources}
                            and not any(a.split("=", 1)[0] in FORBIDDEN |
                                        {"--no-fallback"} for a in body_args),
                            "detached or selected scoped bodies source")
                    selected_interfaces = records[theorem_role]["interface_ids"]
                    body_interfaces = values(body_args, "--interface")
                    body_codegen = values(body_args, "--codegen-interface")
                    selected_codegen = [str(PurePosixPath(graph.path(i)).with_suffix(".rtc"))
                                        for i in selected_interfaces]
                    require(body_interfaces == [graph.path(i) for i in selected_interfaces]
                            and body_codegen == selected_codegen
                            and paths_of(graph, declared_body, ".rti") == set(selected_interfaces)
                            and paths_of(graph, declared_body, ".rtc") ==
                                {graph.declared(body, path) for path in selected_codegen},
                            "detached scoped bodies interface IDs")
                    for i, path in zip(selected_interfaces, selected_codegen):
                        require(graph.producer(graph.declared(body, path)) is graph.producer(i),
                                "wrong actual bodies codegen-interface producer")
                    body_scope_sources = source_inventory(crate, body, body_args)
                    exact_ifaces, exact_codegen = verify_selected_interfaces(body, body_args, crate, True)
                    require(set(body_scope_sources) ==
                               {i for i in records[theorem_role]["source_ids"] if graph.path(i).endswith(".rt")}
                            and exact_ifaces == selected_interfaces
                            and not any(".contracts" in leaf(graph.path(i)) or
                                        graph.path(i).endswith((".theorem", ".typing", ".linked-theorem", ".rtb"))
                                        for i in graph.action_inputs(body)),
                            "scoped body differs from exact source-proved root/interface")
            require(body_crates == STD_CONTRACTS | {"fang_protobuf", library_body, target},
                    "wrong exact verdict bodies closure")
            records[name]["body_input_ids"] = sorted(body_ids)

            # RattlePublish's exact copy edge is distinct from the proof;
            # only the actual watched verdict ID may supply the executable.
            published_path = str(output_dir / target)
            publications = graph.claims.get(published_path, [])
            require(len(publications) == 1, "missing or competing published native file")
            published_id, publish = publications[0]
            verdict_id = role_id(name)
            publish_args = expanded_args(publish)
            require(graph.producer(published_id) is publish
                    and graph.owner(publish) == "//:" + target and publish["mnemonic"] == "RattlePublish"
                    and {int(i) for i in publish["outputIds"]} == {published_id}
                    and graph.declared(publish, graph.path(verdict_id)) == verdict_id
                    and graph.action_inputs(publish) == {verdict_id}
                    and publish_args == ["/bin/bash", "-c", 'cp "$1" "$2"', "", graph.path(verdict_id), published_path],
                    "published native file detached from actual verdict")
            require_environment(publish, {}, "wrong exact publisher environment")
            records[name]["published_output_id"] = published_id
            records[name]["published_verdict_input_id"] = verdict_id
            records[name]["published_arguments_sha256"] = hashlib.sha256(
                json.dumps(publish_args, separators=(",", ":")).encode()).hexdigest()

    # Bind the actual Rattle-generated inventory needed to establish that
    # the exact codec slice contains only plain tests. Pinned rules.bzl
    # _compile/_run_source_step/_run_step use the full with-tests crate,
    # direct interface+codegen pairs and no --untracked on test-list.
    list_path = str(output_dir / TEST_LIST)
    list_claims = [(path, claim) for path, claims in graph.claims.items()
                   if leaf(path) == TEST_LIST for claim in claims]
    require(len(list_claims) == 1 and list_claims[0][0] == list_path,
            "missing or competing exact generated test list")
    list_id, list_action = list_claims[0][1]
    require(graph.producer(list_id) is list_action and graph.owner(list_action) == "//:" + TEST
            and list_action["mnemonic"] == "RattleTestList"
            and {int(i) for i in list_action["outputIds"]} == {list_id}
            and len(list_action["outputIds"]) == 1,
            "wrong exact generated test-list producer")
    list_source_ids = {graph.source(list_action, path) for path in SOURCE_FILES}
    list_interfaces, list_codegen = [], []
    for crate in direct_crates(TEST):
        _, path = interface_spec(crate, rattle_repo)
        interface_id = graph.declared(list_action, path)
        interface = verify_interface(crate, interface_id)
        codegen_id = graph.declared(list_action, path.removesuffix(".rti") + ".rtc")
        require(interface["codegen_id"] == codegen_id
                and graph.producer(codegen_id) is graph.producer(interface_id),
                "wrong exact test-list interface side")
        list_interfaces.append(interface_id)
        list_codegen.append(codegen_id)
    require(list_interfaces == records[TEST + ".theorem"]["interface_ids"]
            and list_codegen == records[TEST + ".theorem"]["codegen_interface_ids"]
            and list_source_ids == {i for i in records[TEST + ".theorem"]["source_ids"]
                                    if graph.path(i).endswith(".rt")},
            "generated test list detached from actual test theorem source/interface closure")
    list_words = [graph.path(compiler_id), "test-list", "--crate-name", LIB, "--tests",
                  "--threads", "1", "--output", list_path]
    for flag, ids in (("--interface", list_interfaces), ("--codegen-interface", list_codegen)):
        for identifier in ids:
            list_words.extend([flag, graph.path(identifier)])
    list_words.append("src/lib.rt")
    require(expanded_args(list_action) == list_words
            and graph.action_inputs(list_action) == list_source_ids | set(list_interfaces) | set(list_codegen) | {compiler_id},
            "wrong exact generated test-list command or input closure")
    require_environment(list_action, MALLOC_ENV, "wrong exact generated test-list environment")
    native_test_list = {"output_id": list_id, "compiler_id": compiler_id,
                        "source_ids": sorted(list_source_ids), "interface_ids": list_interfaces,
                        "codegen_interface_ids": list_codegen,
                        "arguments_sha256": hashlib.sha256(json.dumps(list_words, separators=(",", ":")).encode()).hexdigest()}

    # Only IDs, fixed role names and counts are retained, never paths, raw
    # arguments, graph contents or action environment. Actual checks above
    # still bind the exact resolved input and producer IDs.
    return {"proof_roles": len(PROOF_ROLES), "support_roles": len(SUPPORT),
            "contract_producers": len(contract_producers),
            "contract_artifact_ids": [
                {"crate": crate, "contract_id": number,
                 "below_id": sides[".below"], "layouts_id": sides[".layouts"],
                 "records_id": sides[".records"], "cache_id": sides[".cache"]}
                for number, (crate, sides) in sorted(contract_producers.items())
            ],
            "scoped": [records[name] for name in sorted(records)],
            "bootstrapped_compiler": compiler_record,
            "native_test_list": native_test_list,
            "logic_stage_records": logic_records,
            "actual_interface_producers": [actual_interface_records[i] for i in sorted(actual_interface_records)],
            "external_contract_records": external_contract_records,
            "external_proof_records": external_proof_records,
            "no_added_axioms": True, "no_fallback": True}


def actual_graph_controls(value, baseline):
    """Corrupt copies of the actual configured graph, not a toy witness."""
    graph = Graph(value)
    records = {row["role"]: row for row in baseline["scoped"]}
    interfaces = {row["crate"]: row for row in baseline["actual_interface_producers"]}
    external_contracts = baseline["external_contract_records"]
    external_proofs = baseline["external_proof_records"]
    logic = baseline["logic_stage_records"]
    passed = []
    record_controls = []
    directory = PurePosixPath(graph.path(records[LIB + ".theorem"]["output_id"])).parent
    require_scoped_record_bindings(graph, records, directory)

    def reject_record(name, bad):
        require(bad != records, "non-mutating scoped record control")
        try:
            require_scoped_record_bindings(graph, bad, directory)
        except AssertionError:
            record_controls.append(name)
        else:
            raise AssertionError("accepted corrupt scoped record")

    # Use each actual role and the exact real interface ID that the
    # previous source-loop variable could have overwritten the output
    # record with. These are record integrity controls, not graph mutations.
    interface_id = interfaces["std"]["interface_id"]
    for role, record in records.items():
        bad = copy.deepcopy(records)
        bad[role]["output_id"] = interface_id
        reject_record("actual-interface-instead-of-role-output-" + role, bad)
        bad = copy.deepcopy(records)
        bad[role]["side_ids"][0] = interface_id
        reject_record("actual-interface-instead-of-role-side-" + role, bad)
    first, second = sorted(records)[:2]
    bad = copy.deepcopy(records)
    bad[first]["output_id"], bad[second]["output_id"] = bad[second]["output_id"], bad[first]["output_id"]
    reject_record("swapped-real-distinct-role-outputs", bad)
    bad = copy.deepcopy(records)
    bad[first]["output_id"] = bad[second]["output_id"]
    reject_record("duplicated-real-role-output-id", bad)
    bad = copy.deepcopy(records)
    del bad[first]
    reject_record("missing-real-role-record", bad)

    def action_index(number):
        action = graph.producer(number)
        return next(i for i, current in enumerate(graph.actions) if current is action)

    def rejected(name, bad, reason=None):
        require(bad != value, "non-mutating actual graph control")
        try:
            check(bad)
        except AssertionError as error:
            if reason is not None:
                require(str(error) == reason, "wrong actual negative reason: " + name)
            passed.append(name)
        else:
            raise AssertionError("accepted corrupt actual graph: " + name)

    def args_change(index, edit):
        bad = copy.deepcopy(value)
        action = bad["actions"][index]
        action["arguments"] = expanded_args(graph.actions[index])
        action["paramFiles"] = []
        edit(action["arguments"])
        return bad

    def inputs_change(index, edit):
        bad = copy.deepcopy(value)
        ids = set(graph.action_inputs(graph.actions[index]))
        edit(ids)
        dep_id = max(graph.depsets) + 1
        bad["depSetOfFiles"].append({"id": dep_id, "directArtifactIds": sorted(ids)})
        bad["actions"][index]["inputDepSetIds"] = [dep_id]
        return bad

    def both(index, edit_args, edit_ids):
        bad = inputs_change(index, edit_ids)
        action = bad["actions"][index]
        action["arguments"] = expanded_args(graph.actions[index])
        action["paramFiles"] = []
        edit_args(action["arguments"])
        return bad

    def delete_selector(words, flag, value):
        found = [i for i in range(len(words)-1) if words[i:i+2] == [flag, value]]
        require(len(found) == 1, "wrong real control selector")
        del words[found[0]:found[0]+2]

    def before_root(words, *extra):
        require(len(words) >= 2 and words[-2] == "--untracked", "wrong real final root control")
        words[-2:-2] = list(extra)

    def drop_producer(name, number):
        bad = copy.deepcopy(value)
        del bad["actions"][action_index(number)]
        rejected(name, bad)

    def extra_input(index, identifier):
        return inputs_change(index, lambda ids: ids.add(identifier))

    def remove_input(index, identifier):
        return inputs_change(index, lambda ids: ids.remove(identifier))

    normal = records[LIB + ".theorem"]
    compiler = baseline["bootstrapped_compiler"]
    compiler_index = action_index(compiler["output_id"])
    drop_producer("missing-real-compiler-maker", compiler["output_id"])
    rejected("detached-real-compiler-input", remove_input(compiler_index, compiler["source_id"]))
    rejected("detached-real-compiler-setup", remove_input(compiler_index, compiler["setup_id"]))
    test_list = baseline["native_test_list"]
    test_list_index = action_index(test_list["output_id"])
    drop_producer("missing-real-generated-test-list-maker", test_list["output_id"])
    for role, identifier in (("source", test_list["source_ids"][0]),
                             ("interface", test_list["interface_ids"][0]),
                             ("codegen", test_list["codegen_interface_ids"][0]),
                             ("compiler", test_list["compiler_id"])):
        rejected("detached-real-generated-test-list-" + role, remove_input(test_list_index, identifier))
    rejected("wrong-generated-test-list-positional-root", args_change(test_list_index,
             lambda a: a.__setitem__(-1, "src/other.rt")))
    rejected("wrong-generated-test-list-step", args_change(test_list_index,
             lambda a: a.__setitem__(1, "theorem")))
    rejected("generated-test-list-extra-input", extra_input(test_list_index, normal["output_id"]))
    bad = copy.deepcopy(value)
    bad["actions"][test_list_index].setdefault("environmentVariables", []).append(
        {"key": "TOKEN", "value": "synthetic-unsupported-environment"})
    rejected("unexpected-generated-test-list-environment", bad)
    bad = copy.deepcopy(value)
    bad["actions"][test_list_index]["targetId"] = graph.producer(normal["output_id"])["targetId"]
    rejected("wrong-generated-test-list-owner", bad)
    bad = copy.deepcopy(value)
    bad["actions"][test_list_index]["mnemonic"] = "FileWrite"
    rejected("wrong-generated-test-list-mnemonic", bad)
    bad = copy.deepcopy(value)
    bad["actions"].append(copy.deepcopy(bad["actions"][test_list_index]))
    rejected("competing-generated-test-list-producer", bad)
    native_index = action_index(normal["output_id"])
    names = expanded_args(graph.actions[native_index])
    io = records["codec_test_io_harness.theorem"]
    io_index = action_index(io["output_id"])
    verdict = records["example.verdict"]
    verdict_index = action_index(verdict["output_id"])
    scoped_contract = records[LIB + ".contracts"]
    contract_index = action_index(scoped_contract["output_id"])
    core_theorem = external_proofs["core"]
    core_index = action_index(core_theorem["output_id"])
    protobuf = external_proofs["fang_protobuf"]
    protobuf_theorem_index = action_index(protobuf["theorem_id"])
    protobuf_typing_index = action_index(protobuf["output_id"])
    for role, record in records.items():
        drop_producer("missing-real-role-" + role, record["output_id"])
    # The actual scoped and external shared typing roles each have one
    # legitimate .typing output in argv, and one exact final theorem input.
    # An additional output-looking word, proof-looking word, or self input
    # cannot hitchhike through the sole --output exemption.
    for role, output_id, theorem_id in (
            ("native", records[LIB + ".typing"]["output_id"], records[LIB + ".theorem"]["output_id"]),
            ("protobuf", protobuf["output_id"], protobuf["theorem_id"])):
        index = action_index(output_id)
        out, theorem_path = graph.path(output_id), graph.path(theorem_id)
        wrong_id = records[TEST + ".theorem"]["output_id"]
        wrong_path = graph.path(wrong_id)
        require(wrong_id not in graph.action_inputs(graph.actions[index]), "non-mutating shared typing control")
        require_shared_typing_words(expanded_args(graph.actions[index]), out, theorem_path)
        rejected("typing-own-output-as-input-" + role, extra_input(index, output_id))
        rejected("typing-duplicate-own-output-word-" + role, args_change(index,
                 lambda a, w=out: a.insert(-1, w)))
        rejected("typing-duplicate-final-theorem-" + role, args_change(index,
                 lambda a, w=theorem_path: a.append(w)))
        rejected("typing-extra-unselected-theorem-word-" + role, args_change(index,
                 lambda a, w=wrong_path: a.insert(-1, w)))
        rejected("typing-extra-unselected-theorem-input-" + role, extra_input(index, wrong_id))
        rejected("typing-wrong-correlated-theorem-source-" + role, both(index,
                 lambda a, w=wrong_path: a.__setitem__(-1, w),
                 lambda ids, expected=theorem_id, wrong=wrong_id: (ids.remove(expected), ids.add(wrong))))
        rejected("typing-theorem-nonterminal-" + role, args_change(index,
                 lambda a: a.append("decoy")))
        rejected("typing-theorem-wrong-selector-" + role, args_change(index,
                 lambda a: a.insert(-1, "--decoy")))
    bad = copy.deepcopy(value)
    bad["actions"].append(copy.deepcopy(bad["actions"][native_index]))
    rejected("competing-real-native-proof-role", bad, "competing scoped output")
    for option in ("--unproved", "--unproved-module", "--axiom", "--fallback", "--sliced",
                   "--only", "--trial", "--no-callees", "--records", "--mir"):
        for form in (option, option + "=decoy"):
            rejected("scoped-forbidden-" + form, args_change(native_index,
                     lambda a, f=form: before_root(a, f)), "forbidden scoped proof flag")
    for option in ("--only", "--trial", "--no-callees", "--records", "--mir"):
        for form in (option, option + "=decoy"):
            rejected("pinned-std-forbidden-" + form, args_change(core_index,
                     lambda a, f=form: before_root(a, f)), "forbidden external proof selection")
            # Existing explicit Protobuf theorem selector gate comes
            # before the new complete producer closure on this path.
            rejected("protobuf-forbidden-" + form, args_change(protobuf_theorem_index,
                     lambda a, f=form: before_root(a, f)), "wrong protobuf shared theorem")
    rejected("wrong-standard-theorem-library-name", args_change(core_index,
             lambda a: a.__setitem__(a.index("--library-crates")+1, "other")),
             "wrong exact existing pinned standard theorem selection")
    rejected("extra-standard-theorem-omission", args_change(core_index,
             lambda a: before_root(a, "--unproved-module", "decoy")),
             "wrong exact existing pinned standard theorem selection")
    rejected("missing-standard-sliced-selection", args_change(core_index, lambda a: a.remove("--sliced")),
             "wrong exact existing pinned standard theorem selection")
    core_interface = interfaces["core"]
    core_source = next(i for i in core_interface["source_ids"]
                       if not graph.path(i).endswith("/src/lib.rt"))
    rejected("detach-real-standard-interface-source", remove_input(action_index(core_interface["interface_id"]), core_source),
             "wrong exact pinned standard src path inventory")
    for mode, record in (("contract", external_contracts["core"]), ("proof", core_theorem)):
        ix = action_index(record["output_id"])
        proof_id = record["proof_source_ids"][0]
        proof_path = graph.path(proof_id)
        proof_word = next(word for word in values(expanded_args(graph.actions[ix]), "--antt")
                          if word.split("=", 1)[1] == proof_path)
        rejected("omit-real-standard-" + mode + "-source-and-selector", both(ix,
                 lambda a, w=proof_word: delete_selector(a, "--antt", w),
                 lambda ids, i=proof_id: ids.remove(i)), "wrong exact pinned standard " + mode + " path inventory")
        rejected("wrong-real-standard-" + mode + "-selector-name", args_change(ix,
                 lambda a, w=proof_word, p=proof_path: a.__setitem__(a.index(w), "decoy.antt=" + p)),
                 "wrong pinned standard proof selector name")
    primary = scoped_contract["output_id"]; own = graph.path(primary)
    rejected("own-contract-as-declared-input", extra_input(contract_index, primary))
    for label, edit in (("bare", lambda a: before_root(a, own)),
                        ("selected", lambda a: before_root(a, "--contracts", own)),
                        ("duplicated", lambda a: before_root(a, "--output", own))):
        rejected("own-contract-output-" + label, args_change(contract_index, edit))
    cache = next(i for i in scoped_contract["side_ids"] if graph.path(i).endswith(".cache"))
    rejected("extra-actual-private-contract-cache", extra_input(native_index, cache),
             "unexpected private contract side input or selector")
    rejected("bare-private-contract-cache", args_change(native_index, lambda a: before_root(a, graph.path(cache))),
             "unexpected private contract side input or selector")
    core_path = next(p for p in values(names, "--contracts") if leaf(p) == "core.contracts")
    core_id = graph.declared(graph.actions[native_index], core_path)
    core_side = graph.declared(graph.actions[native_index], core_path + ".below")
    rejected("omit-actual-scoped-standard-contract-and-side", both(native_index,
             lambda a: delete_selector(a, "--contracts", core_path),
             lambda ids: ids.difference_update((core_id, core_side))),
             "wrong pinned native/external contract producer selection")
    contract_cache = graph.artifacts[cache]
    parent_fragment = graph.fragments[int(contract_cache["pathFragmentId"])]
    fake_id, fake_fragment = max(graph.artifacts)+1, max(graph.fragments)+1
    bad = extra_input(native_index, fake_id)
    bad["artifacts"].append({"id": fake_id, "pathFragmentId": fake_fragment})
    bad["pathFragments"].append({**parent_fragment, "id": fake_fragment, "label": leaf(own + ".other")})
    bad["actions"][contract_index]["outputIds"].append(fake_id)
    rejected("invented-produced-private-contract-side", bad, "unexpected scoped action outputs")

    # Exact logical hash/source stage closure and actual per-stage
    # predecessor, not merely one immediate source under a named root.
    for stage in ("compiler_logic", "stated_logic", "logic", "linux_logic"):
        record = logic[stage]; index = action_index(record["output_id"])
        bad = copy.deepcopy(value); bad["actions"][index]["mnemonic"] = "DecoyHash"
        rejected("wrong-real-hash-producer-" + stage, bad, "wrong exact logic producer owner or mnemonic")
        rejected("hash-script-detached-" + stage, remove_input(index, record["script_id"]))
        rejected("hash-own-output-input-" + stage, extra_input(index, record["output_id"]), "wrong exact logical hash output role")
        for offset, replacement in ((0, "/bin/false"), (1, "-n")):
            rejected("hash-wrong-shell-launcher-" + stage + "-" + str(offset), args_change(index,
                     lambda a, i=offset, v=replacement: a.__setitem__(i, v)), "wrong exact logical hash action shell")
        rejected("hash-early-noop-command-" + stage, args_change(index,
                 lambda a: a.insert(2, "exit 0")), "wrong exact logical hash action shell")
        rejected("hash-extra-shell-argument-" + stage, args_change(index,
                 lambda a: a.append("ignored")), "wrong exact logical hash action shell")
        rejected("hash-with-ignored-command-errors-" + stage, args_change(index,
                 lambda a: a.__setitem__(2, a[2].replace("set -e", "set +e", 1))), "wrong exact logical hash action shell")
        rejected("hash-early-exit-before-real-command-" + stage, args_change(index,
                 lambda a: a.__setitem__(2, "exit 0\n" + a[2])), "wrong exact logical hash action shell")
        root_name = next(iter(record["source_ids_by_root"]))
        source_id = record["source_ids_by_root"][root_name][0]
        place = logic_root_specs(graph.path(normal["compiler_id"]).rsplit("/",2)[-2], True)[root_name]
        rel = graph.path(source_id).removeprefix(place + "/"); out = graph.path(record["output_id"])
        def drop_source(words, root=place, relpath=rel, output=out):
            i = next(i for i, word in enumerate(words) if word.startswith("set -e\nexec > " + output + "\n"))
            lines = words[i].splitlines()
            j = next(j for j, line in enumerate(lines) if " '" + root + "' " in line)
            prefix, rest = lines[j].split(" '" + root + "' ", 1)
            paths = rest.split(" ")
            require(paths.count(relpath) == 1, "wrong actual hash source mutation")
            paths.remove(relpath)
            lines[j] = prefix + " '" + root + "' " + " ".join(paths)
            words[i] = "\n".join(lines)
        rejected("detach-hash-source-" + stage, remove_input(index, source_id))
        rejected("omit-real-hash-source-and-selector-" + stage, both(index, drop_source,
                 lambda ids, i=source_id: ids.remove(i)), "wrong exact pinned logical root source inventory")
        # Reordering the same complete source set changes the combined
        # hash input bytes and must not be accepted as the pinned order.
        def swap_root_sources(words, root=place):
            lines = words[2].split("\n")
            j = next(j for j, line in enumerate(lines) if " '" + root + "' " in line)
            prefix, rest = lines[j].split(" '" + root + "' ", 1)
            paths = rest.split(" ")
            require(len(paths) >= 2 and paths[0] != paths[1], "wrong ordered root control")
            paths[0], paths[1] = paths[1], paths[0]
            lines[j] = prefix + " '" + root + "' " + " ".join(paths)
            words[2] = "\n".join(lines)
        rejected("reorder-real-logical-root-source-sequence-" + stage, args_change(index, swap_root_sources),
                 "wrong exact pinned logical root source inventory")
        # Coordinated omission across all real dependency sets, not just
        # one inconsistent edge. Also delete the same path from its shell.
        coordinated = args_change(index, drop_source)
        count = 0
        for group in coordinated["depSetOfFiles"]:
            original = list(group.get("directArtifactIds", []))
            remaining = [i for i in original if int(i) != source_id]
            count += len(original) - len(remaining)
            if original != remaining:
                group["directArtifactIds"] = remaining
        require(count > 0, "missing actual correlated logical source control")
        rejected("correlated-omit-real-logical-source-" + stage, coordinated,
                 "wrong exact pinned logical root source inventory")
        if record["predecessor_id"] is not None:
            predecessor = record["predecessor_id"]
            rejected("detach-real-hash-predecessor-" + stage, remove_input(index, predecessor),
                     "detached exact logical hash predecessor")
            def wrong_cat(words, path=out, prev=graph.path(predecessor)):
                i = next(i for i, word in enumerate(words) if word.startswith("set -e\nexec > " + path + "\n"))
                require(words[i].count("cat " + prev + "\n") == 1, "wrong real predecessor control")
                words[i] = words[i].replace("cat " + prev + "\n", "cat " + path + "\n", 1)
            rejected("wrong-real-hash-cat-" + stage, args_change(index, wrong_cat),
                     "detached exact logical hash predecessor")
    for role, rec in (("native", normal), ("verdict", verdict)):
        idx = action_index(rec["output_id"])
        logical = logic["checked_linux_logic" if role == "verdict" else "checked_logic"]
        first = next(iter(logical["source_ids_by_root"].values()))[0]
        rejected("detached-complete-check-logic-source-" + role, remove_input(idx, first),
                 "wrong exact scoped checked logic selectors or sources")
        root = values(expanded_args(graph.actions[idx]), "--logic")[0]
        rejected("omitted-real-logic-root-" + role, args_change(idx,
                 lambda a, r=root: delete_selector(a, "--logic", r)), "wrong exact scoped checked logic selectors or sources")
    for checked in ("checked_logic", "checked_linux_logic"):
        checked_record = logic[checked]
        checked_index = action_index(checked_record["output_id"])
        shell_reason = ("checked Linux logic does not copy exact checked base"
                        if checked == "checked_linux_logic" else "checked logic does not consume/invoke exact compiler")
        for offset, replacement in ((0, "/bin/false"), (1, "-n"), (3, "not-empty")):
            rejected("checked-wrong-real-launcher-" + checked + "-" + str(offset), args_change(checked_index,
                     lambda a, i=offset, v=replacement: a.__setitem__(i, v)),
                     "checked logic does not consume/invoke exact compiler")
        rejected("checked-commented-real-exec-" + checked, args_change(checked_index,
                 lambda a: a.__setitem__(2, a[2].replace("exec ", "# exec ", 1))),
                 "checked logic does not consume/invoke exact compiler")
        rejected("checked-substitute-real-exec-" + checked, args_change(checked_index,
                 lambda a: a.__setitem__(2, a[2].replace('exec ' + graph.path(normal["compiler_id"]) + ' "$@"', 'exec decoy "$@"', 1))),
                 "checked logic does not consume/invoke exact compiler")
        rejected("checked-early-exit-before-real-command-" + checked, args_change(checked_index,
                 lambda a: a.__setitem__(2, "exit 0\n" + a[2])), shell_reason)
        rejected("checked-ignore-real-errors-" + checked, args_change(checked_index,
                 lambda a: a.__setitem__(2, a[2].replace("set -e", "set +e", 1))), shell_reason)
        rejected("checked-wrong-real-compiler-command-" + checked, args_change(checked_index,
                 lambda a: a.__setitem__(4, "decoy")), "wrong exact checked logic compiler arguments")
        rejected("checked-wrong-real-thread-limit-" + checked, args_change(checked_index,
                 lambda a: a.__setitem__(a.index("--threads")+1, "1")), "wrong exact checked logic compiler arguments")
        rejected("checked-forbidden-extra-compiler-flag-" + checked, args_change(checked_index,
                 lambda a: a.append("--only")), "wrong exact checked logic compiler arguments")
    checked_linux = logic["checked_linux_logic"]
    linux_index = action_index(checked_linux["output_id"])
    rejected("detached-checked-linux-base", remove_input(linux_index, checked_linux["predecessor_ids"][0]),
             "wrong exact checked logic roots/source inputs or predecessor")
    def wrong_base_copy(words):
        old = "cp -RL " + graph.path(logic["checked_logic"]["output_id"]) + "/. " + graph.path(checked_linux["output_id"])
        i = next(i for i, word in enumerate(words) if old in word)
        words[i] = words[i].replace(old, "cp -RL decoy/. " + graph.path(checked_linux["output_id"]), 1)
    rejected("wrong-checked-linux-base-copy", args_change(linux_index, wrong_base_copy),
             "checked Linux logic does not copy exact checked base")
    # Real local proof and root, IO-specific selectors, const-eval
    # Protobuf codegen, and the optional package's own sources.
    src = next(i for i in normal["source_ids"] if graph.path(i) == "src/cap.rt")
    rejected("detached-native-cap-source", remove_input(native_index, src))
    source_proof = next(i for i in normal["source_ids"] if graph.path(i) == "proofs/Lib.antt")
    proof_word = "Lib.antt=" + graph.path(source_proof)
    rejected("omit-real-native-proof-selector", args_change(native_index,
             lambda a: delete_selector(a, "--antt", proof_word)), "wrong exact proof inputs")
    rejected("omit-real-native-proof-source-and-selector", both(native_index,
             lambda a: delete_selector(a, "--antt", proof_word), lambda ids: ids.remove(source_proof)))
    rejected("repeat-real-native-proof-selector", args_change(native_index,
             lambda a: before_root(a, "--antt", proof_word)))
    rejected("wrong-final-native-root", args_change(native_index,
             lambda a: a.__setitem__(-1, "src/cap.rt")), "wrong native crate root or untracked selector position")
    proto_if = interfaces["fang_protobuf"]
    proto_path, proto_layout = graph.path(proto_if["interface_id"]), graph.path(proto_if["codegen_id"])
    rejected("omit-real-otel-const-eval-codegen-selector-and-id", both(native_index,
             lambda a: delete_selector(a, "--codegen-interface", proto_layout),
             lambda ids: ids.remove(proto_if["codegen_id"])), "wrong selected codegen-interface IDs")
    rejected("detach-actual-protobuf-interface", remove_input(native_index, proto_if["interface_id"]))
    io_iface = graph.path(io["io_interface_ids"][0])
    rejected("omit-real-io-selection", args_change(io_index,
             lambda a: delete_selector(a, "--if-io-tests", io_iface)), "wrong exact interface selectors")
    rejected("io-selector-on-non-io-theorem", args_change(native_index,
             lambda a: before_root(a, "--if-io-tests", proto_path)), "wrong exact interface selectors")
    proto_interface_index = action_index(proto_if["interface_id"])
    core_iface, core_codegen = interfaces["core"]["interface_id"], interfaces["core"]["codegen_id"]
    def omit_proto_core(words):
        delete_selector(words, "--interface", graph.path(core_iface))
        delete_selector(words, "--codegen-interface", graph.path(core_codegen))
    rejected("omit-real-protobuf-direct-interface-pair", both(proto_interface_index, omit_proto_core,
             lambda ids: ids.difference_update((core_iface, core_codegen))), "wrong actual ordered direct crate interfaces")
    bounds = next(i for i in protobuf["source_ids"] if graph.path(i).endswith("/src/bounds.rt"))
    rejected("detached-real-protobuf-bounds-theorem", remove_input(protobuf_theorem_index, bounds))
    proto_ant = protobuf["proof_source_ids"][0]
    rejected("omitted-real-protobuf-proof-source-and-selector", both(protobuf_theorem_index,
             lambda a: delete_selector(a, "--antt", "Lib.antt=" + graph.path(proto_ant)),
             lambda ids: ids.remove(proto_ant)), "wrong exact Protobuf proof source")
    core_layout = next(i for i in protobuf["typed_side_ids"] if leaf(graph.path(i)) == "core.contracts.layouts")
    rejected("detached-protobuf-typing-core-layout", remove_input(protobuf_typing_index, core_layout))
    proto_contract = external_contracts["fang_protobuf"]
    proto_contract_index = action_index(proto_contract["output_id"])
    rejected("detached-protobuf-contract-bounds-source", remove_input(proto_contract_index, bounds))
    # Complete actual external proof/body and final publish copy.
    std_proof = core_theorem["output_id"]
    rejected("omit-real-standard-verdict-proof-and-id", both(verdict_index,
             lambda a: a.remove(graph.path(std_proof)), lambda ids: ids.remove(std_proof)),
             "wrong external verdict proof closure")
    rejected("add-real-but-unselected-protobuf-theorem", both(verdict_index,
             lambda a: a.append(graph.path(protobuf["theorem_id"])),
             lambda ids: ids.add(protobuf["theorem_id"])))
    body = protobuf["body_id"]
    rejected("omit-actual-protobuf-body-and-selector", both(verdict_index,
             lambda a: delete_selector(a, "--bodies", graph.path(body)), lambda ids: ids.remove(body)),
             "wrong exact verdict bodies closure")
    rejected("bare-actual-protobuf-body", args_change(verdict_index,
             lambda a: a.append(graph.path(body))), "bare or wrong-selector bodies argument")
    rejected("detached-real-protobuf-body-source", remove_input(action_index(body), bounds))
    publish = verdict["published_output_id"]; publish_index = action_index(publish)
    rejected("detached-exact-publish-verdict", remove_input(publish_index, verdict["output_id"]))
    rejected("reversed-exact-publish-copy", args_change(publish_index,
             lambda a: a.__setitem__(a.index('cp "$1" "$2"'), 'cp "$2" "$1"')),
             "published native file detached from actual verdict")
    # Exact whole producer argv, full input closure and environment are
    # tested on the actual compiler, four hashes, two checks and all
    # three separate publisher edges. A non-proof decoy input never
    # becomes acceptable merely because the intended input remains.
    makers = [("compiler", compiler_index)]
    makers += [(role, action_index(row["output_id"])) for role, row in logic.items()]
    makers += [(role + "-publish", action_index(row["published_output_id"]))
               for role, row in records.items() if role.endswith(".verdict")]
    for role, maker_index in makers:
        maker = graph.actions[maker_index]
        require(src not in graph.action_inputs(maker), "non-mutating maker input control")
        for form, change in (
                ("no-op-shell", lambda a: a.__setitem__(2, ":")),
                ("preserved-command-early-exit", lambda a: a.__setitem__(2, "exit 0; " + a[2])),
                ("preserved-command-extra-tail", lambda a: a.__setitem__(2, a[2] + "\n:")),
                ("extra-argv", lambda a: a.append("decoy"))):
            rejected("exact-maker-" + role + "-" + form, args_change(maker_index, change))
        rejected("extra-maker-input-" + role, extra_input(maker_index, src))
        bad = copy.deepcopy(value)
        bad["actions"][maker_index].setdefault("environmentVariables", []).append(
            {"key": "TOKEN", "value": "synthetic-unsupported-environment"})
        rejected("extra-maker-environment-" + role, bad)
        if maker.get("environmentVariables"):
            bad = copy.deepcopy(value)
            env = bad["actions"][maker_index]["environmentVariables"]
            env.append(copy.deepcopy(env[0]))
            rejected("duplicate-maker-environment-" + role, bad)
            bad = copy.deepcopy(value)
            bad["actions"][maker_index]["environmentVariables"][0]["value"] = "synthetic-wrong-value"
            rejected("wrong-maker-environment-value-" + role, bad)
    # Exact known input plus one extra output is rejected at its maker.
    bad = copy.deepcopy(value)
    compiler_fragment = graph.fragments[int(graph.artifacts[compiler["output_id"]]["pathFragmentId"])]
    fake_id, fake_fragment = max(graph.artifacts)+1, max(graph.fragments)+1
    bad["artifacts"].append({"id": fake_id, "pathFragmentId": fake_fragment})
    bad["pathFragments"].append({**compiler_fragment, "id": fake_fragment, "label": "rattle-extra"})
    bad["actions"][compiler_index]["outputIds"].append(fake_id)
    rejected("compiler-extra-output", bad, "wrong complete bootstrapped compiler input/output closure")
    # Selected scope, external contracts/theorems, interface, body and
    # shared typing environments do not admit arbitrary injected variables.
    environment_actions = {
        "scoped": native_index, "verdict": verdict_index,
        "scoped-contract": contract_index,
        "external-theorem": core_index, "external-contract": proto_contract_index,
        "external-interface": proto_interface_index,
        "external-typing": protobuf_typing_index,
        "external-body": action_index(body),
    }
    for role, selected_index in environment_actions.items():
        bad = copy.deepcopy(value)
        bad["actions"][selected_index].setdefault("environmentVariables", []).append(
            {"key": "TOKEN", "value": "synthetic-unsupported-environment"})
        rejected("extra-selected-proof-environment-" + role, bad)
    # No native conditional axiom ledger can appear even as a declared
    # empty output. Keep actual filesystem ledger check separately.
    bad = copy.deepcopy(value)
    output_id = verdict["output_id"]
    out_fragment = graph.fragments[int(graph.artifacts[output_id]["pathFragmentId"])]
    fake_id, fake_fragment = max(graph.artifacts)+1, max(graph.fragments)+1
    bad["artifacts"].append({"id": fake_id, "pathFragmentId": fake_fragment})
    bad["pathFragments"].append({**out_fragment, "id": fake_fragment, "label": "example.verdict.axioms"})
    bad["actions"][verdict_index]["outputIds"].append(fake_id)
    rejected("declared-native-axiom-ledger", bad, "declared native verdict axiom ledger")
    same = copy.deepcopy(value)
    selected = {row["output_id"] for row in baseline["scoped"]}
    selected |= {row["output_id"] for row in baseline["external_contract_records"].values()}
    selected |= {row["output_id"] for row in baseline["external_proof_records"].values()}
    selected |= {row["output_id"] for row in baseline["logic_stage_records"].values()}
    selected.add(compiler["output_id"])
    selected.add(protobuf["theorem_id"])
    selected.add(test_list["output_id"])
    selected |= {row["interface_id"] for row in baseline["actual_interface_producers"]}
    for row in records.values():
        selected.update(row.get("body_input_ids", []))
        if row.get("published_output_id"):
            selected.add(row["published_output_id"])
    for i, action in enumerate(same["actions"]):
        if selected.intersection(int(v) for v in action.get("outputIds", [])):
            action["arguments"] = expanded_args(graph.actions[i])
            action["paramFiles"] = []
    same["actions"].reverse()
    require(check(same) == baseline, "equivalent actual expanded graph changed redacted record")
    hidden = copy.deepcopy(value)
    marker = "finite-control-not-a-secret"
    # Execution environment is not metadata and any unknown variable
    # already fails above. Only a genuinely unselected, nonexecution
    # fixture field may be ignored under the redacted record policy.
    hidden["actions"][verdict_index]["unselectedFixtureMetadata"] = {"marker": marker}
    record = check(hidden)
    require(record == baseline and marker not in json.dumps(record),
            "unselected metadata escaped redacted exact record")
    return passed, record_controls


def configured_file(root, package, relative, name):
    rel = PurePosixPath(relative)
    require(len(rel.parts) == 4 and rel.parts[0] == "bazel-out"
            and re.fullmatch(r"[A-Za-z0-9._+~-]+", rel.parts[1]) is not None
            and rel.parts[1] not in (".", "..") and rel.parts[2] == "bin" and rel.name == name
            and all(part not in ("", ".", "..") for part in rel.parts),
            "unexpected configured native artifact path")
    declared, alias = package / rel, root / name
    require(root.resolve(strict=True) == declared.parent.resolve(strict=True),
            "native output alias not the actual configured artifact directory")
    require(declared.is_file() and alias.is_file(),
            "missing or detached configured native artifact")
    require(not declared.is_symlink() and not alias.is_symlink(),
            "missing or detached configured native artifact is linked")
    require(declared.samefile(alias), "missing or detached configured native physical alias")
    return declared, alias


def regular_handle(path):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise AssertionError("configured native artifact cannot be opened regularly") from None
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise AssertionError("configured native artifact is not regular")
    return os.fdopen(descriptor, "rb")


def file_witness(handle):
    info = os.fstat(handle.fileno())
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode)


def stable_alias(declared, alias, before):
    require(declared.is_file() and alias.is_file() and not declared.is_symlink()
            and not alias.is_symlink() and declared.samefile(alias),
            "configured native artifact alias changed")
    info = declared.stat()
    require((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode) == before,
            "configured native artifact was replaced or changed")


def materialized_digest(root, package, program, verdict_path, published_path, *, plain_only=False):
    require(program in PROGRAMS and (not plain_only or program == IO_HARNESS),
            "unexpected empty native role authorization")
    verdict_rel, published_rel = PurePosixPath(verdict_path), PurePosixPath(published_path)
    require(verdict_rel.parent == published_rel.parent,
            "different configured native output directories")
    verdict, verdict_alias = configured_file(root, package, verdict_rel, program + ".verdict")
    binary, binary_alias = configured_file(root, package, published_rel, program)
    digest, size = hashlib.sha256(), 0
    with regular_handle(verdict) as proved, regular_handle(binary) as published:
        before = (file_witness(proved), file_witness(published))
        stable_alias(verdict, verdict_alias, before[0])
        stable_alias(binary, binary_alias, before[1])
        if plain_only:
            # Pinned compiler/cli/rattle/src/main.rt returns disk::write
            # with [] for --if-io-tests when testing::has_io_test is false.
            # Only the actual no-IO witness authorizes these two empty files.
            require(before[0][2] == before[1][2] == 0,
                    "plain-only IO harness must contain the exact empty verdict and publication")
        else:
            require(before[0][2] > 4 and before[1][2] > 4,
                    "missing nonempty executable verdict or publication")
            require(before[1][4] & 0o111, "native published output is not executable")
        while True:
            left, right = proved.read(1024 * 1024), published.read(1024 * 1024)
            require(left == right, "published executable differs byte-for-byte from exact verdict")
            if not left:
                break
            if size == 0:
                require(left.startswith(b"\x7fELF") and not plain_only,
                        "native executable is not ELF or an empty IO role")
            digest.update(left)
            size += len(left)
        require((file_witness(proved), file_witness(published)) == before
                and size == before[0][2] == before[1][2],
                "configured native artifact changed during byte comparison")
        stable_alias(verdict, verdict_alias, before[0])
        stable_alias(binary, binary_alias, before[1])
    return digest.hexdigest()


def exact_test_list(raw):
    # Pinned compiler/cli/rattle/src/testing.rt list_of writes each
    # 16-hex ID, name and LF; ignored/panic rows have explicit suffixes.
    # This codec has exactly four returning, non-ignored groups.
    require(0 < len(raw) <= 16384 and raw.isascii() and raw.endswith(b"\n")
            and b"\r" not in raw and raw.count(b"\n") == len(PLAIN_TEST_GROUPS),
            "invalid exact generated test-list envelope")
    rows = raw.decode("ascii").split("\n")[:-1]
    require(len(rows) == len(PLAIN_TEST_GROUPS), "wrong exact generated test-list count")
    entries = []
    for row in rows:
        found = re.fullmatch(r"([0-9a-f]{16}) (fang_otel::tests::[A-Za-z_][A-Za-z0-9_]*)", row)
        require(found is not None, "invalid returning generated test-list row")
        entries.append((found[1], found[2]))
    require({name for _, name in entries} == PLAIN_TEST_GROUPS
            and len({identifier for identifier, _ in entries}) == len(PLAIN_TEST_GROUPS),
            "wrong exact generated test-list names or duplicate IDs")
    return entries


def read_test_list(graph, record, root, package):
    number = record["native_test_list"]["output_id"]
    selected = graph.path(number)
    action = graph.producer(number)
    directory = PurePosixPath(graph.path(next(row["output_id"] for row in record["scoped"]
                                       if row["role"] == TEST + ".theorem"))).parent
    require(selected == str(directory / TEST_LIST) and graph.owner(action) == "//:" + TEST
            and action["mnemonic"] == "RattleTestList" and len(action["outputIds"]) == 1
            and {int(i) for i in action["outputIds"]} == {number},
            "generated test-list record detached from actual producer")
    declared, alias = configured_file(root, package, selected, TEST_LIST)
    with regular_handle(declared) as handle:
        before = file_witness(handle)
        stable_alias(declared, alias, before)
        raw = handle.read(16385)
        require(file_witness(handle) == before and len(raw) == before[2],
                "generated test list changed during read")
        stable_alias(declared, alias, before)
    return exact_test_list(raw), hashlib.sha256(raw).hexdigest()


def require_plain_outcome(status, stdout, stderr, scan):
    # Pinned plain.rt only dispatches with_tests (no io clauses);
    # protocol.rt returns 50 after a real test, 52 for a missing ID.
    # Scan any actual diagnostics privately before requiring them empty.
    scan(stdout)
    scan(stderr)
    require(status == 50 and not stdout and not stderr,
            "actual plain harness did not return the exact successful test outcome")


def witness_plain_tests(entries, binary, package, list_digest):
    require(len(entries) == len(PLAIN_TEST_GROUPS)
            and {name for _, name in entries} == PLAIN_TEST_GROUPS
            and len({identifier for identifier, _ in entries}) == len(PLAIN_TEST_GROUPS)
            and all(re.fullmatch(r"[0-9a-f]{16}", identifier) for identifier, _ in entries),
            "wrong exact plain replay inventory")
    spec = importlib.util.spec_from_file_location("trace_publication_privacy",
                                                Path(__file__).with_name("check_privacy.py"))
    require(spec is not None and spec.loader is not None, "publication privacy scanner unavailable")
    privacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(privacy)
    for identifier, _ in entries:
        run = subprocess.run([str(binary.resolve(strict=True)), identifier], cwd=package,
                             env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"},
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=60)
        require_plain_outcome(run.returncode, run.stdout, run.stderr, privacy.scan)
    return {"test_list_sha256": list_digest, "groups": sorted(name for _, name in entries),
            "plain_return_status": 50, "io_tests_required": 0}


def verify_publications(value, record, root, package):
    graph = Graph(value)
    scoped = {entry["role"]: entry for entry in record["scoped"]}
    require_scoped_record_bindings(graph, scoped, PurePosixPath(graph.path(scoped[LIB + ".theorem"]["output_id"])).parent)
    check_ledger(root)
    verified = {}

    def pair(program, plain_only=False):
        role = scoped[program + ".verdict"]
        verdict_path = graph.path(role["output_id"])
        published_path = graph.path(role["published_output_id"])
        require(role["published_verdict_input_id"] == role["output_id"],
                "configured publication is detached from its verdict")
        verified[program] = materialized_digest(root, package, program, verdict_path, published_path,
                                                plain_only=plain_only)

    # Every name from the actual generated test list must return success
    # directly from the independently byte-checked plain executable. A
    # missing test (52) may not be satisfied by an IO fallback. The prior
    # full uncached native/terminal gate still runs independently.
    pair(PLAIN_HARNESS)
    pair("example")
    entries, list_digest = read_test_list(graph, record, root, package)
    original_plain = verified[PLAIN_HARNESS]
    witness = witness_plain_tests(entries, root / PLAIN_HARNESS, package, list_digest)
    pair(PLAIN_HARNESS)
    require(verified[PLAIN_HARNESS] == original_plain, "plain executable changed across direct test replay")
    require(witness["io_tests_required"] == 0 and set(witness["groups"]) == PLAIN_TEST_GROUPS,
            "missing actual plain-only native test witness")
    # Only now accept the two regular, physically aliased, exactly empty
    # IO harness files; this is not an executable or a proved IO run.
    pair(IO_HARNESS, plain_only=True)
    require(verified[IO_HARNESS] == hashlib.sha256(b"").hexdigest(), "wrong empty IO harness digest")
    record["plain_native_test_witness"] = witness | {"io_verdict_publication_empty": True}
    return {program: verified[program] for program in PROGRAMS}


# Safe diagnostic transport: only fixed stage/kind and a static checker
# source line from the actual traceback. Never echo the exception's text,
# any raw argument/environment/path or a native payload.
FAILURE_STAGES = {"event", "read", "check", "controls", "publication", "write",
                  "snapshot-check", "snapshot-publication"}


def safe_failure(stage, error):
    if stage not in FAILURE_STAGES:
        stage = "unknown"
    if isinstance(error, AssertionError):
        kind = "assertion"
    elif isinstance(error, OSError):
        kind = "io"
    elif isinstance(error, (KeyError, IndexError, TypeError, ValueError)):
        kind = "malformed"
    else:
        kind = "unexpected"
    line = 0
    trace = error.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        if (code.co_filename == __file__ and code.co_name not in ("require", "rejected", "reject_record")
                and 1 <= trace.tb_lineno <= 9999):
            line = trace.tb_lineno
        trace = trace.tb_next
    return "TRACE_GRAPH_FAILURE stage=" + stage + " kind=" + kind + " source_line=" + str(line)


def main():
    if len(sys.argv) != 6:
        raise SystemExit("usage: check_proof_actions.py ACTIONS.json BAZEL_BIN RECORD.json HEAD PR_BASE")
    stage = "event"
    try:
        head, base = sys.argv[4:6]
        require(re.fullmatch(r"[0-9a-f]{40}", head)
                and (not base or re.fullmatch(r"[0-9a-f]{40}", base)),
                "invalid exact event revision")
        pin = os.environ.get("RATTLE_COMMIT")
        require(pin == "3237c1496bb7566637d2bacf51c67d8c984d4e56", "wrong pinned compiler association")
        stage = "read"
        raw = Path(sys.argv[1]).read_bytes()
        value = json.loads(raw)
        stage = "check"
        record = check(value)
        stage = "controls"
        graph_controls, record_controls = actual_graph_controls(value, record)
        record["rejected_actual_graph_controls"] = graph_controls
        record["rejected_actual_record_controls"] = record_controls
        stage = "publication"
        root = Path(sys.argv[2])
        verified = verify_publications(value, record, root, Path.cwd())
        record.update(head=head, base=base or None, raw_graph_sha256=hashlib.sha256(raw).hexdigest(),
                      rattle_commit=pin, bazel_version="9.3.1", verified_native_publish_sha256=verified,
                      verified_native_publish_byte_exact=True)
        stage = "write"
        Path(sys.argv[3]).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    except Exception as error:
        print(safe_failure(stage, error), file=sys.stderr)
        return 1
    print("10 exact native proof roles, 2 support contract roles, actual input IDs, zero added axioms and no fallback verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
