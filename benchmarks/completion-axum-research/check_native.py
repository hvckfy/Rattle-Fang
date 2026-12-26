#!/usr/bin/env python3
"""Bind #528 strict source, replayable graph and actual images to each arm."""
import argparse
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import strict_graph as graph
from strict_build_inputs import canonical_json, digest, exact_json, regular, require, write_new, FIXTURE_PINS, RATTLE, RATTLE_COMPILER_SHA256

BASE = "fc496a7f169ca639ddc6504baed5336853015b64"
BASE_TREE = "8d8cdfe761bae0f9c159d08914b3f3b0d824e72c"
HEAD = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
HEAD_TREE = "f816f5654525a1aa260813c51e697e481501ec19"


def bounded(path, upper=128 * 1024 * 1024):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= upper,
            "missing or unbounded strict arm " + path.name)
    return regular(path)


def artifact_identity(source, report, image, projection_raw, source_raw, actual):
    """Check receipt envelopes, then the caller replays the actual graph."""
    needed = {"compiler", "verdict", "published", "installed"}
    require(source["schema"] == "strict-controlled-source-2"
            and report["schema"] == "strict-controlled-graph-2"
            and image["schema"] == "strict-controlled-image-2"
            and needed <= set(image) and image["no_axiom_ledger"] is True,
            "wrong exact strict source/graph/image receipt profile")
    require(source["revision"] == report["revision"] == image["revision"]
            and source["tree"] == report["tree"] == image["tree"]
            and source["fixture"] == image["fixture"]
            and source["fixture"]["kind"] in FIXTURE_PINS
            and source["overlay"]["fang_server.rt"] == FIXTURE_PINS[source["fixture"]["kind"]]
            and source["fixture"] == {"kind": source["fixture"]["kind"], **source["overlay"]["fang_server.rt"]},
            "strict arm source, fixture or revision identity differs")
    require(source["rattle"]["revision"] == RATTLE
            and source["rattle"]["compiler"] == image["compiler"]
            and image["compiler"]["sha256"] == RATTLE_COMPILER_SHA256,
            "strict arm configured compiler identity differs")
    require(report["explicit_no_fallback"] is True
            and report["negative_controls"] == list(graph.CONTROL_NAMES)
            and image["graph_sha256"] == report["raw_graph_sha256"]
            and re.fullmatch(r"[0-9a-f]{64}", report["raw_graph_sha256"]) is not None
            and image["source_manifest_sha256"] == digest(source_raw)["sha256"]
            and report["projection_sha256"] == digest(projection_raw)["sha256"],
            "missing actual strict graph provenance or complete 68-control roster")
    require(actual.startswith(b"\x7fELF") and image["installed"] == image["published"] == image["verdict"] == digest(actual),
            "strict actual executable is not the materialized proved ELF")


def exact_arm(revision, tree, role):
    return (re.fullmatch(r"[0-9a-f]{40}", revision) is not None
            and ((revision == BASE and tree == BASE_TREE and role == "ordinary")
                 or (revision == HEAD and tree == HEAD_TREE and role in ("owned", "owned-observed", "owned-allocator-postjoin"))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--role", choices=tuple(FIXTURE_PINS), required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--tree", required=True)
    parser.add_argument("--record", type=Path, required=True)
    args = parser.parse_args()
    require(exact_arm(args.revision, args.tree, args.role),
            "wrong exact strict arm Git revision/tree")
    source_raw = bounded(args.directory / "source.json")
    report_raw = bounded(args.directory / "graph.json")
    projection_raw = bounded(args.directory / "projection.json")
    image_raw = bounded(args.directory / "image.json")
    source, report, image = map(exact_json, (source_raw, report_raw, image_raw))
    projection = exact_json(projection_raw)
    require(source["revision"] == args.revision and source["tree"] == args.tree
            and source["fixture"]["kind"] == args.role,
            "strict arm identity differs from exact requested fixture/revision")
    actual = bounded(args.binary)
    verdict_path, published_path = args.directory / "verdict.elf", args.directory / "published.elf"
    require(not verdict_path.samefile(published_path)
            and bounded(verdict_path) == bounded(published_path) == actual,
            "strict retained verdict/publication or installed arm bytes differ")
    artifact_identity(source, report, image, projection_raw, source_raw, actual)
    replayed, used = graph.verify(projection, source)
    extra = {"raw_graph_sha256", "raw_graph_bytes", "projection_sha256", "negative_controls"}
    require(replayed == {name: value for name, value in report.items() if name not in extra}
            and sorted(used) == report["selected_action_indices"],
            "strict independent replay changed selected graph/source records")
    records, fixture = replayed["records"], source["fixture"]
    v = records["fang_server.verdict"]
    f = records["fang.typing"]
    body = records["fang.rtb"]
    required = ("fang.contracts", "fang.theorem", "fang.typing", "fang.rti", "fang.rtb",
                "fang_server.theorem", "fang_server.rtb", "publication", "bootstrapped_compiler", "linux_logic")
    require(all(role in records for role in required)
            and f["artifact_id"] in v["selected_proof_ids"] and body["artifact_id"] in v["selected_body_ids"]
            and records["publication"]["verdict_artifact_id"] == v["artifact_id"],
            "strict arm lacks actual linked Fang proof/body/publisher roles")
    result = {"schema": "strict-preboxed-native-1", "role": args.role, "revision": args.revision,
              "tree": args.tree, "fixture_sha256": fixture["sha256"],
              "graph_sha256": report["raw_graph_sha256"], "projection_sha256": report["projection_sha256"],
              "manifest_sha256": digest(source_raw)["sha256"], "exact_graph_report_sha256": digest(report_raw)["sha256"],
              "image_receipt_sha256": digest(image_raw)["sha256"],
              "native_sha256": image["installed"]["sha256"], "native_bytes": image["installed"]["bytes"],
              "verdict_sha256": image["verdict"]["sha256"], "no_fallback": True,
              "byte_equal": True, "declared_axiom_ledger": False, "fixture_root_to_verdict_bound": True,
              "full_fang_source_proof_bound": True, "full_pinned_std_logic_compiler_bound": True,
              "strict_graph_controls": list(graph.CONTROL_NAMES),
              "fang_typing_id": f["artifact_id"], "fang_body_id": body["artifact_id"],
              "verdict_id": v["artifact_id"], "published_id": records["publication"]["artifact_id"],
              "compiler_sha256": image["compiler"]["sha256"],
              "build_rule_sha256": source["overlay"]["BUILD.bazel"]["sha256"]}
    write_new(args.record, canonical_json(result))
    print("STRICT FIXTURE " + args.role + " exact Fang, standard proof, compiler, published bytes bound")


if __name__ == "__main__":
    main()
