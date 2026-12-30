"""Strict hosted graph and byte witnesses for the scoped HTTP/2 field scalars.

Reuse the already merged readiness checker unchanged. Add the complete
local source inventory and the pinned compiler/test-list maker, then bind
the generated test-list and real published verdict bytes to the actual
configured graph. All graph mutations are in memory, never build actions.
"""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
SOURCES = (
    "src/app.rt",
    "src/body_budget.rt",
    "src/body_reader.rt",
    "src/buffered_body.rt",
    "src/buffered_transport_tests.rt",
    "src/chunk_size.rt",
    "src/content_length.rt",
    "src/context.rt",
    "src/context/slots.rt",
    "src/context/tests.rt",
    "src/cors.rt",
    "src/cors/allow_origin.rt",
    "src/cors/field_list.rt",
    "src/cors/lists.rt",
    "src/cors/origins.rt",
    "src/hpack.rt",
    "src/hpack_context.rt",
    "src/hpack_integer.rt",
    "src/hpack_table.rt",
    "src/html.rt",
    "src/html/escaping.rt",
    "src/http2_credit.rt",
    "src/http2_fields.rt",
    "src/http2_fields/bounds.rt",
    "src/http2_frame.rt",
    "src/http2_server.rt",
    "src/http2_server/closing.rt",
    "src/http2_session.rt",
    "src/http2_state.rt",
    "src/input_error.rt",
    "src/input_error/report.rt",
    "src/json.rt",
    "src/json_bounds.rt",
    "src/json_record.rt",
    "src/json_record/summary.rt",
    "src/json_tree.rt",
    "src/lib.rt",
    "src/mime.rt",
    "src/mime/lookup.rt",
    "src/pool.rt",
    "src/pool/completion.rt",
    "src/pool/extra_budget.rt",
    "src/pool/extra_budget/extra_policy.rt",
    "src/pool/extra_tests.rt",
    "src/pool/identity.rt",
    "src/protocol.rt",
    "src/protocol/chunk_data.rt",
    "src/protocol/framing.rt",
    "src/protocol/head_lines.rt",
    "src/protocol/multipart.rt",
    "src/protocol/unsigned.rt",
    "src/protocol/whitespace.rt",
    "src/readiness.rt",
    "src/referrer_policy.rt",
    "src/request_log.rt",
    "src/routing.rt",
    "src/server.rt",
    "src/stream.rt",
    "src/stream_tests.rt",
    "src/suspend.rt",
    "src/text_input.rt",
    "src/text_input/values.rt",
    "src/trusted_proxies.rt",
    "src/trusted_proxies/policy.rt",
    "src/websocket.rt",
    "src/worker_policy.rt",
)
FIELD_SOURCES = ("src/http2_fields.rt", "src/http2_fields/bounds.rt", "src/hpack_context.rt")
MAKERS = ("fang.contracts", "fang.tests.contracts", "fang.theorem", "fang.tests.theorem",
          "fang.tests.linked-theorem")
SETUP = "external/bazel_tools/tools/genrule/genrule-setup.sh"
COMPILER_ENV = {"PATH": "/bin:/usr/bin:/usr/local/bin"}
MALLOC_ENV = {
    "GLIBC_TUNABLES": "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"
}
LIST_ROW = re.compile(r"([0-9a-f]{16}) (fang::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*)")
DOWNLOAD = r"--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict([.]axioms)?)?|fang[.]tests[.]test-list)$"


def load(name, path):
    loader = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    return module


shared = load("field_readiness_graph", ROOT / "tests/readiness_identity/check_proofs.py")
native = load("field_native_chains", ROOT / "tests/check_proof_graph.py")


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def inventory(directory):
    actual = tuple(sorted(p.relative_to(directory).as_posix()
                          for p in (directory / "src").rglob("*.rt")
                          if p.is_file()))
    require(actual == SOURCES, "unexpected complete mapped-field crate source inventory")
    for folder, expected in (("specs", shared.CONTRACT_SPEC_PATHS), ("proofs", shared.LOCAL_PROOF_PATHS)):
        found = {p.relative_to(directory).as_posix() for p in (directory / folder).rglob("*.antt")
                 if p.is_file()}
        require(found == set(expected), "unexpected complete local AnTT source inventory")
    return actual


def graph_records(raw):
    # The original checker and its finite fixtures keep their original code
    # and grammar. Only this process extends the already reviewed, selected
    # source subset to the exact full Fang crate inventory for this lane.
    require(set(shared.FANG_SOURCE_PATHS) <= set(SOURCES), "shared proof source inventory changed")
    old = shared.FANG_SOURCE_PATHS
    try:
        shared.FANG_SOURCE_PATHS = SOURCES
        return shared.check_graph_data(raw)
    finally:
        shared.FANG_SOURCE_PATHS = old


def environment(action, expected):
    rows = action.get("environmentVariables", [])
    require(isinstance(rows, list) and all(isinstance(row, dict) and set(row) == {"key", "value"}
            for row in rows), "malformed exact action environment")
    require(len(rows) == len(expected) and {row["key"]: row["value"] for row in rows} == expected,
            "wrong exact action environment")


def exact_makers(raw, records):
    graph = native.Graph(raw)
    lookup = {Path(row["output"]).name: row for row in records}
    verdict = lookup["protocol_test_harness.verdict"]
    directory = Path(verdict["output"]).parent
    require(len(directory.parts) == 3 and directory.parts[0] == "bazel-out" and directory.parts[2] == "bin"
            and re.fullmatch(r"[A-Za-z0-9._+~-]+", directory.parts[1]) is not None,
            "wrong exact native configured output directory")
    compiler = str(directory / "external/rattle+/rattle")

    def exact(path, source=False):
        identifier = graph.only_artifact(path, "exact field evidence")
        require(not source or not graph.producers.get(identifier),
                "manufactured exact source artifact")
        return identifier

    def role(path, owner, mnemonic):
        identifier = exact(path)
        action = graph.only_producer(identifier, "exact field evidence")
        require(graph.owner(action) == owner and action["mnemonic"] == mnemonic,
                "wrong exact field artifact producer")
        return action, identifier

    def outputs(action):
        return {int(i) for i in action["outputIds"]}

    maker, cid = role(compiler, "@@rattle+//:bootstrapped", "Genrule")
    source = "external/rattle+/build/rattle"
    sid, setup = exact(source, True), exact(SETUP, True)
    command = ["/bin/bash", "-c", "source " + SETUP + "; cp " + source + " " + compiler]
    require(graph.arguments(maker) == command and graph.inputs(maker) == {sid, setup}
            and outputs(maker) == {cid}, "wrong exact pinned compiler Genrule")
    environment(maker, COMPILER_ENV)

    sources = {path: exact(path, True) for path in SOURCES}
    specs = set(shared.CONTRACT_SPEC_PATHS)
    proofs = set(shared.LOCAL_PROOF_PATHS)
    for name in MAKERS:
        owner, mnemonic, step, _, _ = shared.CLAIMS[name]
        action, identifier = role(str(directory / name), owner, mnemonic)
        record = lookup[name]
        require(record["output_id"] == identifier and
                record["actual_checked_input_paths_and_ids"].get(compiler) == cid,
                "detached field graph compiler or theorem output")
        require(all(record["actual_checked_input_paths_and_ids"].get(p) == i for p, i in sources.items()),
                "detached exact mapped-field source from shared graph")
        expected = set(SOURCES) | (specs if step == "contracts" else
                                   proofs | (specs if name == "fang.tests.theorem" else set()))
        local = {graph.paths[i] for i in graph.inputs(action)
                 if graph.paths[i].startswith(("src/", "proofs/", "specs/"))}
        require(local == expected and all(exact(path, True) in graph.inputs(action) for path in expected),
                "wrong complete local Fang proof source scope")
        argv = graph.arguments(action)
        require(argv[-2:] == ["--untracked", "src/lib.rt"] and argv.count("--untracked") == 1
                and argv.count("src/lib.rt") == 1, "wrong exact local Fang proof root")

    # The pinned _compile/_run_source_step uses the same with-tests root
    # and full src glob; test-list takes both interfaces and both layouts.
    listing, lid = role(str(directory / "fang.tests.test-list"), "//:fang.tests", "RattleTestList")
    interfaces, codegen = [], []
    for name in ("core", "std"):
        prefix = str(directory / "external/rattle+/library" / name / name)
        interface, ii = role(prefix + ".rti", "@@rattle+//library/" + name + ":" + name, "RattleInterface")
        ci = exact(prefix + ".rtc")
        require(outputs(interface) == {ii, ci} and graph.only_producer(ci, "codegen interface") is interface,
                "wrong exact native list interface/codegen pair")
        interfaces.append(ii)
        codegen.append(ci)
    expected = [compiler, "test-list", "--crate-name", "fang", "--tests",
                "--threads", "1", "--output", graph.paths[lid]]
    for flag, ids in (("--interface", interfaces), ("--codegen-interface", codegen)):
        for identifier in ids:
            expected.extend([flag, graph.paths[identifier]])
    expected.append("src/lib.rt")
    require(graph.arguments(listing) == expected and outputs(listing) == {lid}
            and graph.inputs(listing) == set(sources.values()) | set(interfaces) | set(codegen) | {cid},
            "wrong exact generated native test-list command or scope")
    environment(listing, MALLOC_ENV)

    return {"directory": directory.as_posix(),
            "compiler": {"id": cid, "source_id": sid, "setup_id": setup},
            "source_ids": sources, "test_list": {"id": lid, "interfaces": interfaces, "codegen": codegen},
            "field_source_ids": {p: sources[p] for p in FIELD_SOURCES}}


def check(raw):
    records = graph_records(raw)
    # The independently merged native checker has a closed per-step flag
    # grammar. Restrict its selection to the test chain; the shared proof
    # graph above binds production theorem and typing as well.
    wanted = native.chains(SOURCES, shared.CONTRACT_SPEC_PATHS, shared.LOCAL_PROOF_PATHS)
    native_record = native.check(raw, {"tests": wanted["tests"]})
    return {"shared": records, "native_test_chain": native_record, "exact_makers": exact_makers(raw, records)}


def regular(path):
    if path.is_symlink() or not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise AssertionError("missing or nonregular exact native proof artifact")
    return path.read_bytes()


def require_list(raw, expected):
    require(raw.endswith(b"\n") and b"\r" not in raw, "wrong exact native list LF envelope")
    ids, names = set(), set()
    for row in raw[:-1].decode("utf-8").split("\n"):
        m = LIST_ROW.fullmatch(row)
        require(m is not None and m[1] not in ids and m[2] not in names,
                "wrong, repeated or noncanonical generated native test-list row")
        ids.add(m[1])
        names.add(m[2])
    require(names == set(expected) and len(expected) == len(names), "incorrect complete native test-list names")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "count": len(names), "bytes": len(raw)}


def materialized_list(directory, configured):
    out = directory / "bazel-bin"
    require(out.is_dir() and configured.is_dir()
            and out.resolve(strict=True) == configured.resolve(strict=True), "wrong exact native configured alias")
    listing = out / "fang.tests.test-list"
    declared = configured / listing.name
    require(not listing.is_symlink() and not declared.is_symlink() and listing.is_file()
            and declared.is_file() and listing.samefile(declared), "wrong configured native list identity")
    return regular(listing)


def materialized(directory, checked, expected):
    configured = directory / checked["exact_makers"]["directory"]
    list_record = require_list(materialized_list(directory, configured), expected)
    verdict, = (r for r in checked["shared"] if r["step"] == "verdict")
    publication = shared.require_published_bytes(directory, verdict)
    ledger = configured / "protocol_test_harness.verdict.axioms"
    require(not ledger.is_symlink() and (not ledger.exists() or
            (ledger.is_file() and ledger.stat().st_size == 0)), "nonempty/unexpected native axiom ledger")
    return {"test_list": list_record, "publication": publication, "axiom_ledger_bytes": 0}


def list_alias_controls():
    # Finite checker controls only, never actual build directory writes.
    with tempfile.TemporaryDirectory(prefix="fang-fields-alias-fixture-") as temp:
        root = Path(temp)
        selected = root / "bazel-out/candidate/bin"
        decoy = root / "bazel-out/other/bin"
        for folder in (selected, decoy):
            folder.mkdir(parents=True)
            (folder / "fang.tests.test-list").write_bytes(b"0011223344556677 fang::fixture\n")
        alias = root / "bazel-bin"
        alias.symlink_to(selected, target_is_directory=True)
        baseline = materialized_list(root, selected)
        def refused(label):
            try:
                materialized_list(root, selected)
            except AssertionError:
                return label
            raise AssertionError("accepted wrong generated list materialization: " + label)
        alias.unlink()
        alias.symlink_to(decoy, target_is_directory=True)
        result = [refused("identical-list-wrong-configured-directory")]
        alias.unlink()
        alias.symlink_to(selected, target_is_directory=True)
        listing = selected / "fang.tests.test-list"
        listing.unlink()
        result.append(refused("missing-configured-test-list"))
        listing.symlink_to(decoy / listing.name)
        result.append(refused("leaf-symlink-to-identical-list"))
        listing.unlink()
        listing.write_bytes(baseline)
        require(materialized_list(root, selected) == baseline, "restored generated list alias changed")
        return result + ["restored-exact-alias"]


def fixtures():
    # Keep the existing shared exact logic/graph controls, with the
    # original and full source inventory, plus its publication fixtures.
    old = shared.FANG_SOURCE_PATHS
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            shared.check_graph_fixtures()
            shared.FANG_SOURCE_PATHS = SOURCES
            shared.check_graph_fixtures()
            shared.publication_byte_controls()
    finally:
        shared.FANG_SOURCE_PATHS = old
    return ["merged-graph-controls", "full-source-graph-controls", "publication-byte-controls"] + list_alias_controls()


def graph_controls(raw, baseline):
    checked = baseline["exact_makers"]
    role_ids = {Path(row["output"]).name: row["output_id"] for row in baseline["shared"]}
    source_ids = checked["source_ids"]
    compiler = checked["compiler"]
    listing = checked["test_list"]["id"]
    result = []

    def make(q, identity):
        graph = native.Graph(q)
        return graph, graph.only_producer(identity, "actual graph control")

    def args(q, identity, action):
        g, row = make(q, identity)
        row["arguments"] = action(g.arguments(row))
        row.pop("paramFiles", None)

    def inputs(q, identity, change):
        g, row = make(q, identity)
        ids = g.inputs(row)
        previous = set(ids)
        change(ids)
        require(ids != previous, "non-mutating actual graph input control")
        index = max(int(r["id"]) for r in q["depSetOfFiles"]) + 1
        q["depSetOfFiles"].append({"id": index, "directArtifactIds": sorted(ids)})
        row["inputDepSetIds"] = [index]

    def refused(label, change):
        q = copy.deepcopy(raw)
        change(q)
        require(q != raw, "non-mutating actual graph control")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                check(q)
        except (AssertionError, KeyError, ValueError):
            result.append(label)
        else:
            raise AssertionError("accepted corrupt actual field graph: " + label)

    for name in MAKERS:
        for path in FIELD_SOURCES:
            refused(name + "/detached/" + path, lambda q, i=role_ids[name], x=source_ids[path]:
                    inputs(q, i, lambda values: values.remove(x)))
    root = source_ids["src/lib.rt"]
    field = source_ids[FIELD_SOURCES[1]]
    theorem = role_ids["fang.theorem"]
    verdict = role_ids["protocol_test_harness.verdict"]
    for path in ("source_id", "setup_id"):
        refused("compiler/missing/" + path, lambda q, x=compiler[path]:
                inputs(q, compiler["id"], lambda values: values.remove(x)))
    refused("compiler/extra-source", lambda q: inputs(q, compiler["id"], lambda values: values.add(root)))
    refused("compiler/no-op", lambda q: args(q, compiler["id"], lambda w: w[:2] + ["true"]))
    refused("compiler/wrong-environment", lambda q: make(q, compiler["id"])[1].__setitem__(
            "environmentVariables", [{"key": "PATH", "value": "/tmp"}]))
    refused("list/missing-root", lambda q: inputs(q, listing, lambda values: values.remove(root)))
    refused("list/missing-field", lambda q: inputs(q, listing, lambda values: values.remove(field)))
    refused("list/missing-interface", lambda q: inputs(q, listing,
            lambda values: values.remove(checked["test_list"]["interfaces"][0])))
    refused("list/extra-input", lambda q: inputs(q, listing, lambda values: values.add(verdict)))
    refused("list/wrong-root", lambda q: args(q, listing, lambda w: w[:-1] + [FIELD_SOURCES[1]]))
    refused("list/wrong-command", lambda q: args(q, listing, lambda w: w[:1] + ["interface"] + w[2:]))
    refused("list/no-tests", lambda q: args(q, listing, lambda w: [v for v in w if v != "--tests"]))
    refused("list/wrong-environment", lambda q: make(q, listing)[1].__setitem__("environmentVariables", []))
    refused("list/wrong-producer-role", lambda q: make(q, listing)[1].__setitem__("mnemonic", "Genrule"))
    refused("theorem/root-omitted", lambda q: args(q, theorem, lambda w: w[:-1]))
    refused("theorem/root-wrong", lambda q: args(q, theorem, lambda w: w[:-1] + [FIELD_SOURCES[1]]))
    refused("theorem/root-flag-repeated", lambda q: args(q, theorem, lambda w: w[:-2] + ["--untracked"] + w[-2:]))
    refused("verdict/no-fallback-missing", lambda q: args(q, verdict, lambda w: [v for v in w if v != "--no-fallback"]))
    refused("verdict/no-fallback-repeated", lambda q: args(q, verdict, lambda w: w + ["--no-fallback"]))
    refused("verdict/foreign-axiom", lambda q: args(q, verdict, lambda w: w + ["--axiom", "unsafe::fixture"]))

    def duplicate_source(q):
        original, = (r for r in q["artifacts"] if int(r["id"]) == field)
        q["artifacts"].append(dict(original, id=max(int(r["id"]) for r in q["artifacts"]) + 1))

    refused("duplicate-source-path", duplicate_source)
    refused("manufactured-source", lambda q: make(q, listing)[1]["outputIds"].append(field))
    reversed_graph = copy.deepcopy(raw)
    reversed_graph["actions"].reverse()
    with contextlib.redirect_stdout(io.StringIO()):
        require(check(reversed_graph) == baseline, "reordered graph did not preserve actual evidence")
    expanded = copy.deepcopy(raw)
    g = native.Graph(expanded)
    selected = set(role_ids.values()) | {listing, compiler["id"]}
    for row in expanded["actions"]:
        if selected.intersection(map(int, row.get("outputIds", []))) and row.get("paramFiles"):
            row["arguments"] = g.arguments(row)
            row.pop("paramFiles")
    # Bazel Args may emit direct arguments instead of parameter files.
    # In either actual format check an independently re-parameterized
    # representation, as well as expansion back to the same words.
    reparam = copy.deepcopy(expanded)
    graph, row = make(reparam, theorem)
    words = graph.arguments(row)
    require(not row.get("paramFiles") and len(words) > 2,
            "unexpected expanded exact theorem command")
    row["arguments"] = words[:2] + ["@mapped_fields_equivalent.params"]
    row["paramFiles"] = [{"execPath": "mapped_fields_equivalent.params", "arguments": words[2:]}]
    require(reparam != raw and native.Graph(reparam).arguments(row) == words,
            "non-equivalent parameter-file control")
    with contextlib.redirect_stdout(io.StringIO()):
        require(check(expanded) == baseline, "expanded graph did not preserve actual evidence")
        require(check(reparam) == baseline, "re-parameterized graph did not preserve actual evidence")
        require(check(raw) == baseline, "restored graph did not preserve actual evidence")
    return result + ["reordered-actions",
                     "expanded-actual-parameter-files" if expanded != raw else "actual-direct-arguments",
                     "equivalent-parameter-file-encoding", "restored-actual"]


def list_controls(raw, expected):
    rows = raw[:-1].decode().split("\n")
    first = rows[0]
    identifier, name = first.split(" ")
    used = {int(row.split(" ")[0], 16) for row in rows}
    extra = next(i for i in range(len(used) + 1) if i not in used)
    variants = [
        rows[1:], rows + [first], rows + [identifier + " fang::phantom"],
        rows + [f"{extra:016x} fang::phantom"],
        [first + " ignored"] + rows[1:], [first + " panics "] + rows[1:],
        [identifier[1:] + " " + name] + rows[1:], ["A" + identifier[1:] + " " + name] + rows[1:],
        [identifier + "  " + name] + rows[1:], [identifier + " fang::bad-name"] + rows[1:],
    ]
    baseline = require_list(raw, expected)
    for mutant in [("\n".join(items) + "\n").encode() for items in variants] + [raw[:-1], raw.replace(b"\n", b"\r\n")]:
        try:
            require_list(mutant, expected)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt actual generated native list")
    require(require_list(raw, expected) == baseline, "restored generated native list changed")
    return len(variants) + 2


def raw_graph(directory):
    # The actual configured protocol-test closure includes the generated
    # test-list producer, not only the native theorem/verdict harness.
    query = subprocess.run(
        ["bazel", "aquery", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
         "--output=jsonproto", "--include_commandline=true", "--include_artifacts=true",
         "--include_param_files=true", "deps(//:fang + //:protocol_test)"],
        cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, check=True)
    return query.stdout


def validate(directory, names, controls=False):
    inventory(directory)
    raw = raw_graph(directory)
    graph = json.loads(raw)
    checked = check(graph)
    actual = materialized(directory, checked, names)
    report = {"graph_sha256": hashlib.sha256(raw).hexdigest(), "checked": checked, "actual": actual}
    if controls:
        report["shared_fixtures"] = fixtures()
        report["actual_graph_controls"] = graph_controls(graph, checked)
        report["actual_list_controls"] = list_controls(regular(directory / "bazel-bin/fang.tests.test-list"), names)
    return report
