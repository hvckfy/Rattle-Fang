"""Replay the reviewed ordinary O3 source/graph/image binding on both exact arms."""
import argparse
import hashlib
from pathlib import Path
import sys
if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("Require -I -B before sibling imports")
sys.path.insert(0,str(Path(__file__).resolve().parent))
import strict_graph as sg
from strict_build_inputs import canonical_json, exact_json, digest, require, write_new, RATTLE as PIN, RATTLE_COMPILER_SHA256 as COMPILER
from native_gate import REVISIONS,TREES,bounded,sha

def strict_arm(directory, binary, revision, tree, output):
    raw = bounded(directory / "source.json", 128 * 1024 * 1024)
    report_raw = bounded(directory / "graph.json", 128 * 1024 * 1024)
    projection_raw = bounded(directory / "projection.json", 128 * 1024 * 1024)
    image_raw = bounded(directory / "image.json", 128 * 1024 * 1024)
    source, report, image, projection = map(exact_json, (raw, report_raw, image_raw, projection_raw))
    require(source["schema"] == "strict-controlled-source-2"
            and report["schema"] == "strict-controlled-graph-2"
            and image["schema"] == "strict-controlled-image-2"
            and source["revision"] == report["revision"] == image["revision"] == revision
            and source["tree"] == report["tree"] == image["tree"] == tree
            and source["rattle"]["revision"] == PIN
            and source["rattle"]["compiler"] == image["compiler"]
            and image["compiler"]["sha256"] == COMPILER
            and source["overlay"]["fang_server.rt"]["git_blob"] == "800f17476cc7b5805b95e18b5aad61d8d134328a"
            and report["explicit_no_fallback"] is True
            and report["negative_controls"] == list(sg.CONTROL_NAMES)
            and image["graph_sha256"] == report["raw_graph_sha256"]
            and image["source_manifest_sha256"] == sha(raw)
            and report["projection_sha256"] == sha(projection_raw),
            "strict arm source, exact graph, controls, compiler or fixture association differs")
    replayed, used = sg.verify(projection, source)
    extra = {"raw_graph_sha256", "raw_graph_bytes", "projection_sha256", "negative_controls"}
    require(replayed == {name: value for name, value in report.items() if name not in extra}
            and sorted(used) == report["selected_action_indices"], "strict arm projection replay differs")
    records = replayed["records"]
    required = ("fang.contracts", "fang.theorem", "fang.typing", "fang.rti", "fang.rtb",
                "fang_server.theorem", "fang_server.rtb", "publication", "bootstrapped_compiler", "linux_logic")
    require(all(role in records for role in required)
            and records["fang.typing"]["artifact_id"] in records["fang_server.verdict"]["selected_proof_ids"]
            and records["fang.rtb"]["artifact_id"] in records["fang_server.verdict"]["selected_body_ids"]
            and records["publication"]["verdict_artifact_id"] == records["fang_server.verdict"]["artifact_id"],
            "missing strict actual linked Fang proof/body/publisher roles")
    proof_path, published_path = directory / "verdict.elf", directory / "published.elf"
    actual = bounded(binary, 128 * 1024 * 1024)
    require(not proof_path.samefile(published_path)
            and bounded(proof_path, 128 * 1024 * 1024) == bounded(published_path, 128 * 1024 * 1024) == actual
            and actual.startswith(b"\x7fELF") and image["installed"] == image["published"] == image["verdict"] == digest(actual),
            "strict arm retained verdict/publication or installed image differs")
    artifact = {"schema": "fang-562-strict-arm-v1", "revision": revision, "tree": tree,
                "binary": digest(actual), "source_sha256": sha(raw), "graph_report_sha256": sha(report_raw),
                "raw_graph_sha256": report["raw_graph_sha256"], "projection_sha256": sha(projection_raw),
                "image_receipt_sha256": sha(image_raw), "strict_graph_controls": list(sg.CONTROL_NAMES),
                "no_fallback": True, "declared_axiom_ledger": False,
                "full_pinned_Fang_std_compiler_proof_bound": True, "byte_equal": True}
    write_new(output, canonical_json(artifact))
    print("STRICT ORDINARY ELF SOURCE, PROOF, MATERIALIZED BYTES AND GRAPH REPLAY PASS", revision, flush=True)



def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory",type=Path,required=True)
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--revision",required=True)
    parser.add_argument("--tree",required=True)
    parser.add_argument("--record",type=Path,required=True)
    args=parser.parse_args()
    require(any(args.revision==REVISIONS[arm] and args.tree==TREES[arm] for arm in REVISIONS),
            "wrong exact strict arm")
    strict_arm(args.directory,args.binary,args.revision,args.tree,args.record)

if __name__=="__main__": main()
