#!/usr/bin/env python3
"""Compare two Fang builds on one runner, with first and reused requests apart.

Two copies of each build run in a Williams square, so every arm takes each position once and follows each
other arm once per four repetitions. Every change is a paired log ratio within one cell and repetition."""

import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import controlled
import run

# Server CPUs, client CPUs.
PLACES = {"4+4": ([0, 1, 2, 3], [4, 5, 6, 7]), "2+2": ([0, 1], [2, 3]), "shared 4": ([0, 1, 2, 3], [0, 1, 2, 3]),
          "2+6": ([0, 1], [2, 3, 4, 5, 6, 7])}
COMMON = ("4+4", "2+2", "shared 4")
GROUPS = {
    # (placement, mode, clients, requests, handler wait in ms)
    "keep": [(place, "keep-alive", clients, 65536, None) for place in COMMON for clients in (16, 64, 256)],
    "many": [(place, "keep-alive", 1024, 65536, None) for place in COMMON],
    "connect": [(place, "new-tcp", clients, 32768, None) for place in COMMON for clients in (16, 256)],
    # The client has three times the CPUs of the server, so that the server is the limit.
    "wide": [("2+6", mode, clients, 65536, None) for mode, clients in
             (("keep-alive", 16), ("keep-alive", 64), ("keep-alive", 256), ("keep-alive", 1024), ("new-tcp", 64))],
    "slow": [("4+4", mode, clients, 16384, 1) for mode in ("keep-alive", "new-tcp") for clients in (16, 256)],
}
METRICS = {
    "requests_per_second": "Req/s", "server_cpu_us_per_request": "Server CPU/req",
    "client_cpu_us_per_request": "Client CPU/req", "p50_ms": "P50", "p99_ms": "P99",
    "first_p50_ms": "First P50", "first_p99_ms": "First P99", "reused_p50_ms": "Reused P50", "reused_p99_ms": "Reused P99",
    "server_switches_per_request": "Switches/req", "server_peak_rss_mib": "Peak RSS",
}


def metrics_of(row):
    values = run.latency_metrics(row)
    for kind in ("first", "reused"):
        for name in ("p50", "p99"):
            values[f"{kind}_{name}_ms"] = (row["measurement"][f"{kind}_ms"] or {}).get(name)
    return {name: values[name] for name in METRICS}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--group", choices=GROUPS, required=True)
    parser.add_argument("--repetitions", type=int, default=12)
    parser.add_argument("--only", help="keep the cells whose name contains this text")
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    binaries, images, renew = controlled.copy_builds(args.bin_dir.resolve(), dict(base=args.base, head=args.head))
    cpus = sorted(os.sched_getaffinity(0))
    env = dict(os.environ, GOMAXPROCS=str(len(cpus)))
    samples = {}
    for repetition in range(1, args.repetitions + 1):
        renew()
        order = [controlled.ARMS[index] for index in controlled.SQUARE[(repetition - 1) % 4]]
        for cell in GROUPS[args.group]:
            place, mode, clients, requests, wait = cell
            if args.only and args.only not in f"{place} {mode} {clients}":
                continue
            for arm in order:
                options = dict(variant=place.replace(" ", "") + (f"-wait{wait}" if wait else ""), requests=requests,
                               stagger_ms=0, trace=False, cpus=dict(zip(("server", "client"), PLACES[place])))
                if wait:
                    options["wait_ms"] = wait
                row = run.sample(arm, "plaintext", clients, mode, repetition, binaries, args.output, env, options)
                if row["status"] != "passed":
                    print(json.dumps(row, indent=2), file=sys.stderr)
                    return 1
                samples.setdefault(cell, {}).setdefault(repetition, {})[arm] = metrics_of(row)
                for raw in (args.output / row["logs"]).glob("*.json"):
                    raw.unlink()
    model = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                  if line.startswith("model name")), "unknown")
    lines = [f"## {args.group} · {model} · {len(cpus)} CPUs · {args.repetitions} repetitions", "",
             f"Base `{args.base[:8]}` · head `{args.head[:8]}`", "",
             "| Cell | Values | " + " | ".join(METRICS.values()) + " |", "| --- | --- |" + " ---: |" * len(METRICS)]
    result = []
    for cell, repetitions in samples.items():
        place, mode, clients, _, wait = cell
        name = f"{place} {mode} {clients}" + (f" wait {wait} ms" if wait else "")
        changes, table = {}, {"base": [], "head": [], "A/B": [], "A/A base": [], "A/A head": []}
        for metric in METRICS:
            values = {build: [row[arm][metric] for row in repetitions.values() for arm in row if arm.startswith(build)]
                      for build in ("base", "head")}
            if None in values["base"] + values["head"]:
                for column in table.values():
                    column.append("n/a")
                continue
            for build in ("base", "head"):
                table[build].append(f"{statistics.median(values[build]):,.3f}")
            logs = [{arm: math.log(row[arm][metric]) for arm in row} for row in repetitions.values()]
            contrasts = {
                "A/B": [(row["head-1"] + row["head-2"] - row["base-1"] - row["base-2"]) / 2 for row in logs],
                "A/A base": [row["base-2"] - row["base-1"] for row in logs],
                "A/A head": [row["head-2"] - row["head-1"] for row in logs]}
            changes[metric] = {title: controlled.estimate(ratios) for title, ratios in contrasts.items()}
            for title, change in changes[metric].items():
                table[title].append(controlled.show(change) + (f" {change['higher']}/{change['count']}" if title == "A/B" else ""))
        lines += [f"| {name if title == 'base' else ''} | {title} | " + " | ".join(row) + " |" for title, row in table.items()]
        result.append(dict(cell=name, changes=changes, samples=repetitions))
    (args.output / "arrival.json").write_text(json.dumps(dict(group=args.group, model=model, cpus=len(cpus), base=args.base,
                                                              head=args.head, images=images, cells=result), indent=1))
    (args.output / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
