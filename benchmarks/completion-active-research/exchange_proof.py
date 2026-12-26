"""Exact selected exchange proof and native execution association, hosted only."""
import re
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import dual_image as dual
import strict_graph as sg
from strict_build_inputs import canonical_json, exact_json, digest, require, write_new

COMPILER="f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
sha=dual.sha

def bounded(path, upper=16*1024*1024):
    require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=upper,
            "missing or unbounded exchange evidence")
    return path.read_bytes()

def exchange_roles(g):
    owner = r"//tests:exchange_loopback"
    verdict, vid = g.producer("exchange_loopback.verdict", owner, "RattleVerdict")
    publisher, pid = g.producer("exchange_loopback", owner, "RattlePublish")
    path, published = g.path(vid), g.path(pid)
    require(re.fullmatch(r"bazel-out/[^/]+/bin/tests/exchange_loopback\.verdict", path)
            and published == path.removesuffix(".verdict")
            and verdict["targetId"] == publisher["targetId"] and vid != pid,
            "wrong exact exchange configured verdict and publication")
    words = g.command(verdict)
    require(len(words) > 4 and words[1] == "verdict"
            and words.count("--no-fallback") == 1
            and not any(w == "--fallback" or w == "--axiom" or w.startswith("--axiom=")
                        or w == "--unproved" for w in words)
            and sg.flag_value(words, "--crate-name") == "exchange_loopback"
            and sg.flag_value(words, "--output") == path,
            "weakened or wrong actual exchange verdict")
    require(set(g.path(int(i)) for i in verdict["outputIds"]) == {path, path + ".cache"}
            and all(not g.path(int(i)).endswith(".axioms") for i in verdict["outputIds"]),
            "wrong exchange declared verdict outputs")
    selected = {}
    for name, target, mnemonic in (("exchange_loopback.rtb", owner, "RattleBodies"),
                                   ("exchange_loopback.theorem", owner, "RattleTheorem"),
                                   ("fang.rtb", r"//:fang", "RattleBodies"),
                                   ("fang.typing", r"//:fang", "RattleTyping")):
        action, ident = g.producer(name, target, mnemonic)
        p = g.input_for_argument(verdict, words, ident)
        if name.endswith(".rtb"):
            require(words[words.index(p) - 1] == "--bodies", "wrong exchange body selector")
        if name.startswith("exchange_loopback."):
            source = g.source_input(action, r"tests/exchange\.rt")
            args = g.command(action)
            require(args[-1] == source, "detached exact exchange fixture root")
        selected[name] = {"artifact_id": ident, "path": p, "mnemonic": mnemonic}
    compiler = words[0]
    require(re.fullmatch(r"bazel-out/[^/]+/bin/external/rattle[^/]*/rattle", compiler)
            and sum(g.path(i) == compiler for i in g.inputs(verdict)) == 1,
            "detached actual exchange compiler")
    require({int(i) for i in publisher["outputIds"]} == {pid}
            and g.inputs(publisher) == {vid}
            and g.command(publisher) == ["/bin/bash", "-c", 'cp "$1" "$2"', "", path, published],
            "detached exchange publication")
    wrapper, wid = g.producer("exchange_loopback_test.sh", r"//tests:exchange_loopback_test", "FileWrite")
    wrapper_path = g.path(wid)
    require(wrapper_path == published.removesuffix("exchange_loopback") + "exchange_loopback_test.sh"
            and {int(i) for i in wrapper["outputIds"]} == {wid} and not g.inputs(wrapper),
            "detached exchange wrapper producer")
    return {"verdict": verdict, "verdict_id": vid, "publisher": publisher, "published_id": pid,
            "path": path, "published": published, "selected": selected, "compiler": compiler,
            "wrapper": wrapper, "wrapper_id": wid, "wrapper_path": wrapper_path}


def exchange_graph_controls(g, accepted):
    # Corrupt the actual graph only in memory. Every negative uses
    # exchange_roles, then restore and verify the same accepted result.
    verdict, publisher, wrapper = (accepted[name] for name in ("verdict", "publisher", "wrapper"))
    controls = []
    def reject(action, patch, name):
        saved = dict(action)
        action.update(patch)
        try:
            exchange_roles(g)
        except ValueError:
            controls.append(name)
        else:
            raise ValueError("corrupt actual exchange role accepted: " + name)
        finally:
            action.clear()
            action.update(saved)
    words = g.command(verdict)
    for name, bad in (
        ("missing-no-fallback", [w for w in words if w != "--no-fallback"]),
        ("duplicate-no-fallback", words + ["--no-fallback"]),
        ("unexpected-axiom", words + ["--axiom", "synthetic-control"]),
        ("wrong-root-body", [w for w in words if w != accepted["selected"]["exchange_loopback.rtb"]["path"]]),
    ):
        reject(verdict, {"arguments": bad, "paramFiles": []}, name)
    reject(publisher, {"inputDepSetIds": []}, "detached-publication")
    reject(wrapper, {"mnemonic": "WrongSyntheticControl"}, "wrong-wrapper-producer")
    require(exchange_roles(g) == accepted and len(controls) == 6, "exchange graph controls did not restore")
    return controls


def exchange_graph(root, exec_root, graph_path, output, console_raw, ctx, kind):
    # Pinned program_test explicitly disables fallback for this nonbaseline
    # program. Also bind actual graph, compiler, verdict, publication and
    # generated test wrapper, not that source attribute alone. Full core
    # and O3 proof closure remains a separate required gate.
    raw = bounded(graph_path, 256 * 1024 * 1024)
    g = sg.Graph(exact_json(raw))
    roles = exchange_roles(g)
    controls = exchange_graph_controls(g, roles)
    path, published = roles["path"], roles["published"]
    vid, pid = roles["verdict_id"], roles["published_id"]
    selected, compiler = roles["selected"], roles["compiler"]
    source=root/"tests"/"exchange.rt"
    actual_source=exec_root/"tests"/"exchange.rt"
    source_raw=bounded(source)
    require(actual_source.is_file() and actual_source.samefile(source)
            and source_raw==dual.source_bytes(kind,"tests/exchange.rt"),
            "detached actual exact exchange root source")
    require(sha(bounded(exec_root / compiler, 512 * 1024 * 1024)) == COMPILER,
            "wrong actual exchange compiler bytes")
    original, image = root / path, root / published
    alias = root / "bazel-bin" / "tests" / "exchange_loopback"
    require(alias.is_file() and not alias.is_symlink() and alias.samefile(image),
            "detached physical exchange publication")
    ledger = root / (path + ".axioms")
    require(not ledger.exists() and not ledger.is_symlink(), "unexpected actual exchange axiom ledger")
    proof, native = bounded(original, 128 * 1024 * 1024), bounded(image, 128 * 1024 * 1024)
    require(proof == native and native.startswith(b"\x7fELF") and image.stat().st_mode & 0o111,
            "exchange actual publication differs from checked native verdict")
    wrapper = root / roles["wrapper_path"]
    expected_wrapper = (b"#!/bin/sh\n\nulimit -s 8192 || exit\n"
                        b"tests/exchange_loopback $TEST_TMPDIR < /dev/null > $TEST_TMPDIR/output\n"
                        b"status=$?\necho \"exited with $status\"\n"
                        b"[ $status = 0 ] && cmp /dev/null $TEST_TMPDIR/output\n")
    wrapper_bytes = bounded(wrapper, 4096)
    require(wrapper_bytes == expected_wrapper and wrapper.stat().st_mode & 0o111,
            "actual exchange test wrapper differs from pinned program_test recipe")
    runfile = Path(str(wrapper) + ".runfiles") / "_main/tests/exchange_loopback"
    require(runfile.is_file() and runfile.samefile(image),
            "actual exchange test runfile detached from proved publication")
    testlog = bounded(root / "bazel-testlogs/tests/exchange_loopback_test/test.log")
    test_log_receipt=test_log_association(console_raw,testlog)
    write_new(output / "exchange-wrapper.sh.txt", wrapper_bytes)
    write_new(output / "exchange-test.log", testlog)
    write_new(output / "exchange-verdict.elf", proof)
    write_new(output / "exchange-published.elf", native)
    receipt={
        "schema": "fang-553-exchange-proof-v1", **ctx, "kind":kind, "raw_graph_sha256": sha(raw),
        "verdict": path, "verdict_id": vid, "published": published, "published_id": pid,
        "explicit_no_fallback": True, "explicit_axioms": [], "declared_axiom_ledger": False,
        "compiler_sha256": COMPILER, "selected_root_and_fang_roles": selected,
        "physical_verdict_publication": digest(native), "byte_equal": True,
        "wrapper_id": roles["wrapper_id"], "wrapper": digest(wrapper_bytes),
        "test_log": test_log_receipt, "source":digest(source_raw), "runfile_same_as_publication": True,
        "actual_graph_rejection_controls": controls,
        "head": dual.rev(root,"HEAD"), "tree":dual.rev(root,"HEAD^{tree}"),
        "scope": "exact selected exchange proof root, Fang roles and wrapper; full core/O3 closure separate"}
    write_new(output / "exchange-proof.json",canonical_json(receipt))
    return receipt

def test_log_association(console, testlog):
    # Same pinned Bazel TestLogHelper header boundary and exact console
    # native output used by the independent positive harness.
    marker=b"-----------------------------------------------------------------------------\n"
    start=list(re.finditer(rb"^=+ Test output for //tests:exchange_loopback_test:$",console,re.MULTILINE))
    end=list(re.finditer(rb"^=+$",console,re.MULTILINE))
    require(len(start)==len(end)==1 and start[0].end()<end[0].start()
            and testlog.count(marker)==1
            and testlog.split(marker,1)[1]==console[start[0].end()+1:end[0].start()]==b"exited with 0\n",
            "wrong actual materialized exchange test log/console association")
    return {**digest(testlog),"exact_console_body":True}


def replay(directory, console, expected, ctx, kind):
    p=dual.profile(kind)
    receipt=exact_json(bounded(directory/"exchange-proof.json"))
    require(receipt==expected and receipt["schema"]=="fang-553-exchange-proof-v1"
            and all(receipt[k]==v for k,v in ctx.items()) and receipt["kind"]==kind
            and receipt["head"]==p["head"] and receipt["tree"]==p["tree"]
            and re.fullmatch(r"[a-f0-9]{64}",receipt["raw_graph_sha256"]) is not None
            and receipt["explicit_no_fallback"] is True and receipt["explicit_axioms"]==[]
            and receipt["declared_axiom_ledger"] is False and receipt["compiler_sha256"]==COMPILER,
            "detached actual exchange proof receipt")
    # The actual full graph and six corruptions were checked in the
    # positive job. Never upload arbitrary aquery arguments or action
    # environments. Replay only the selected verified role receipt.
    controls=["missing-no-fallback","duplicate-no-fallback","unexpected-axiom",
              "wrong-root-body","detached-publication","wrong-wrapper-producer"]
    selected=receipt["selected_root_and_fang_roles"]
    expected={"exchange_loopback.rtb":"RattleBodies","exchange_loopback.theorem":"RattleTheorem",
              "fang.rtb":"RattleBodies","fang.typing":"RattleTyping"}
    path=receipt["verdict"]
    match=re.fullmatch(r"(bazel-out/[^/]+/bin)/tests/exchange_loopback\.verdict",path)
    require(match is not None and receipt["published"]==path.removesuffix(".verdict")
            and receipt["actual_graph_rejection_controls"]==controls and set(selected)==set(expected),
            "detached actual selected exchange role receipt")
    ids=[receipt[k] for k in ("verdict_id","published_id","wrapper_id")]
    for name,mnemonic in expected.items():
        row=selected[name]
        require(set(row)=={"artifact_id","path","mnemonic"} and row["mnemonic"]==mnemonic
                and row["path"]==match[1]+("/tests/" if name.startswith("exchange_loopback.") else "/")+name,
                "wrong selected exchange role receipt")
        ids.append(row["artifact_id"])
    require(all(type(i) is int and i>0 for i in ids) and len(ids)==len(set(ids)),
            "duplicated selected exchange artifact identity")
    v=bounded(directory/"exchange-verdict.elf",128*1024*1024)
    published=bounded(directory/"exchange-published.elf",128*1024*1024)
    wrapper=bounded(directory/"exchange-wrapper.sh.txt",4096)
    expected_wrapper=(b"#!/bin/sh\n\nulimit -s 8192 || exit\n"
                      b"tests/exchange_loopback $TEST_TMPDIR < /dev/null > $TEST_TMPDIR/output\n"
                      b"status=$?\necho \"exited with $status\"\n"
                      b"[ $status = 0 ] && cmp /dev/null $TEST_TMPDIR/output\n")
    require(v==published and v.startswith(b"\x7fELF") and receipt["physical_verdict_publication"]==digest(v)
            and receipt["byte_equal"] is True and wrapper==expected_wrapper and receipt["wrapper"]==digest(wrapper)
            and receipt["source"]==digest(dual.source_bytes(kind,"tests/exchange.rt"))
            and receipt["runfile_same_as_publication"] is True
            and receipt["test_log"]==test_log_association(console,bounded(directory/"exchange-test.log")),
            "detached actual exchange materialized bytes or native output")
    return receipt
