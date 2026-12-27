"""Bind the original baseline-only diagnostic to the exact admitted V4 decoder."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import decoder_preflight as prep
import decoder_tool as dt

EXPECTED_DECODER={"bytes":17394039,"sha256":"efa9cd545a706093aedd171b6bafbe3baf336c6abf438d82b8543fce69d9effc"}
EXPECTED_SMOKE={"bytes":2628376,"sha256":"4f04e3c4f4c570d14fd62cc512560fd552403c497901d58a2d662aba610aec51"}
EXPECTED_SMOKE_PACKAGES="8027e887f5309a6c58b62a3332dbdca744b468afb893a1ebe69a826a018fc7ff"
EXPECTED_PACKAGES="d9d5ded355166ee8ae31e74523a875611419fe49c2a0ae54e630a7ca2c8e03df"
EXPECTED_SOURCES="ca20ae06a2cdddaeec9e018084466b5f406f004a29f63f1b155a4e8d0dae6d56"
EXPECTED_COMPILERS={"asm":{"bytes":5024828,"sha256":"cb4db46653709a50471bae36a138072474946b3bfe368d9c234d34bfd4d44328"},"compile":{"bytes":25787912,"sha256":"b4a8564fd701e5974dc7d9caf27f6aa2f22102c0f256c2eab7869f409983b50e"},"link":{"bytes":6688733,"sha256":"70ef3588237a483723d7956a71cb0cb33054b85373c5717e2fd01e418194d89d"}}
PRIOR={"run_id":"52026624225","artifact_id":17943930267,
       "artifact_sha256":"65f487dbe07d3cf07d02ce155faea68baf374c59535eef2dd7e801d80a6b7452",
       "head":"2191961da654834b7029d6d13a9cc2101ec66d7e",
       "tree":"1ddb20c538df4e1ec493cf93c4da663400e146cf","tiny_admitted":True}
FILES=("standard-graph.json","build.json","decoder-tool-graph.json","decoder-tool.json",
       "network-preparation.json","preflight.json","network-cleanup.json","supervisor-status.json","verified.json")

def need(ok):
    if not ok:raise ValueError("fixed exact admitted decoder identity refused")

def canonical_sha(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def roots(output):
    root=output.parent
    need(output.name=="comparison-output" and output.is_absolute() and output.resolve(strict=True)==output)
    tiny=root/"trace-preflight-out";bins=root/"trace-preflight-bin";private=root/"smoke-private"
    return tiny,bins,private

def cap(name):
    return dt.GRAPH_CAP if name=="decoder-tool-graph.json" else prep.RECEIPT_CAP

def prepared(output):
    tiny,bins,private=roots(output)
    need(tiny.resolve(strict=True)==tiny and tiny.is_dir() and bins.resolve(strict=True)==bins and bins.is_dir()
         and prep.absent(private) and prep.absent(tiny.parent/"build-private"))
    ident=prep.identity();go,frontend=prep.go_path()
    need(frontend==dt.GO_FRONTEND)
    tool_id,image=dt.verified(prep,tiny,bins,ident,go,frontend)
    need(image==EXPECTED_DECODER and prep.executable(bins/"trace-decoder")==EXPECTED_DECODER)
    graw=prep.read_regular(tiny/"decoder-tool-graph.json",dt.GRAPH_CAP)
    graph=json.loads(graw,object_pairs_hook=prep.unique)
    need(canonical_sha(graph["packages"])==EXPECTED_PACKAGES and canonical_sha(graph["sources"])==EXPECTED_SOURCES
         and graph["compiler_tools"]==EXPECTED_COMPILERS and len(graph["packages"])==218 and len(graph["sources"])==1294
         and sum(x["bytes"] for x in graph["sources"])==16619648)
    smoke_graph,smoke_graph_id=prep.graph_snapshot(tiny)
    smoke=prep.read_json(tiny/"build.json");smoke_image=prep.executable(bins/"trace-smoke")
    prep.validate_build_binding(ident,frontend,prep.receipt(prep.SOURCE,1<<20),smoke_image,smoke_graph,smoke_graph_id,smoke)
    need(smoke_image==EXPECTED_SMOKE and canonical_sha(smoke_graph["packages"])==EXPECTED_SMOKE_PACKAGES
         and {x.name for x in bins.iterdir()}=={"trace-smoke","trace-decoder"}
         and not (bins/"trace-smoke").samefile(bins/"trace-decoder"))
    return {"schema":"fang-radix-diagnostic-exact-prepared-decoder-v1","identity":ident,"prior_admitted":PRIOR,
            "frontend":frontend,"decoder":image,"smoke":smoke_image,"tool_receipt":tool_id,
            "tool_graph":prep.receipt(tiny/"decoder-tool-graph.json",dt.GRAPH_CAP),
            "smoke_build":prep.receipt(tiny/"build.json",prep.RECEIPT_CAP),
            "observed_package_roster_sha256":EXPECTED_PACKAGES,"observed_source_roster_sha256":EXPECTED_SOURCES,
            "observed_smoke_package_roster_sha256":EXPECTED_SMOKE_PACKAGES,
            "same_observed_prepared_decoder":True,"no_compiler_action_graph_or_workload_clearance":True}

def tiny_admitted(output,network=None):
    binding=prepared(output)
    tiny,bins,private=roots(output)
    report=prep.read_json(tiny/"preflight.json")
    prep_id=prep.receipt(tiny/"network-preparation.json",prep.RECEIPT_CAP)
    need(prep_id==prep.receipt(output/"network-preparation.json",prep.RECEIPT_CAP)
         and report["identity"]==binding["identity"] and report["schema"]==prep.SCHEMA
         and report["go_version"]==prep.GO_VERSION and report["actual_tool"]==binding["frontend"]
         and report["image"]==binding["smoke"] and report["actual_decoder_image"]==binding["decoder"]
         and report["decoder_tool"]==binding["tool_receipt"] and report["decoder_invocation"]==dt.INVOCATION
         and report["build"]==binding["smoke_build"] and report["preparation"]==prep_id
         and report["network_before"]==report["network_after"]
         and report["network_before"]["network_preparation_sha256"]==prep_id["sha256"]
         and (network is None or report["network_before"]==network)
         and report["private_raw_removed"] is True and report["no_http_or_benchmark"] is True
         and report["no_workload_trace_model_claim"] is True and prep.absent(private))
    empty={"bytes":0,"sha256":prep.EMPTY_SHA}
    need(report["generator"]=={"exit":0,"stdout":empty,"stderr":empty}
         and set(report["private_trace"])=={"bytes","sha256"}
         and type(report["private_trace"]["bytes"]) is int and 0<report["private_trace"]["bytes"]<=prep.TRACE_CAP
         and re.fullmatch(r"[a-f0-9]{64}",report["private_trace"]["sha256"]) is not None)
    supervisor=prep.read_json(tiny/"supervisor-status.json")
    need(set(supervisor)=={"exit","bytes","sha256","raw_not_uploaded"} and supervisor["exit"]==0
         and type(supervisor["bytes"]) is int and 0<=supervisor["bytes"]<=prep.STDERR_CAP
         and re.fullmatch(r"[a-f0-9]{64}",supervisor["sha256"]) is not None
         and supervisor["raw_not_uploaded"] is True)
    # Exact original tiny model/decoder gate; a green tiny step alone is insufficient.
    outcome=prep.validate_decoder(report["outcome"])
    need(outcome["status"]=="admitted" and outcome["stage"]=="complete")
    return binding|{"tiny_report":prep.receipt(tiny/"preflight.json",prep.RECEIPT_CAP),
                    "tiny_preparation":prep_id,"tiny_outcome":{k:outcome[k] for k in ("status","stage","reason")},
                    "fresh_tiny_admitted_before_rows":True}

def finalize(output,expected,network):
    tiny,bins,private=roots(output)
    need(tiny_admitted(output,network)==expected)
    prep.verify_cleanup(tiny,bins,private)
    verify=prep.read_json(tiny/"verified.json")
    need(verify["identity"]==expected["identity"] and verify["actual_decoder_image"]==EXPECTED_DECODER
         and verify["decoder_tool"]==expected["tool_receipt"] and verify["decoder_invocation"]==dt.INVOCATION
         and verify["outcome"]==expected["tiny_outcome"] and verify["report"]==expected["tiny_report"]
         and verify["private_removed"] is True and verify["no_workload_or_comparison_clearance"] is True
         and prep.absent(bins) and prep.absent(private) and prep.absent(tiny.parent/"build-private")
         and {x.name for x in tiny.iterdir()}==set(FILES))
    # Only the fixed nine sanitized tiny/preparation JSON files join the workload artifact.
    retained=output/"decoder-preflight";retained.mkdir(mode=0o700)
    receipts={}
    for name in FILES:
        raw=prep.read_regular(tiny/name,cap(name))
        with (retained/name).open("xb") as stream:stream.write(raw)
        receipts[name]=prep.receipt(retained/name,cap(name))
        need(receipts[name]==prep.receipt(tiny/name,cap(name)))
    return {"exact_prepared_and_tiny_verified":True,"prepared_decoder_removed":True,
            "tiny_private_removed":True,"receipts":receipts,"no_workload_or_comparison_clearance":True}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-prepared",action="store_true",required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    prepared(args.output)
    print("Exact previously admitted decoder preparation verified",flush=True)

if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,prep.subprocess.SubprocessError):
        raise SystemExit("fixed exact prepared decoder verification refused")
