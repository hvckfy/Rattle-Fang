#!/usr/bin/env python3
"""Compare four servers on one machine, each against the first, with first and reused requests apart.

The arms run in a Williams square, so within four repetitions every arm takes each position once and follows
each other arm once. Every change is a paired log ratio within one cell and repetition."""

import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arrival
import controlled
import run

METRICS = arrival.METRICS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arms", required=True, help="four executables in the directory, the reference first")
    parser.add_argument("--groups", default="keep,many,connect,slow")
    parser.add_argument("--workload", default="plaintext", choices=run.WORKLOADS)
    parser.add_argument("--repetitions", type=int, default=4)
    parser.add_argument("--only", help="keep the cells whose name contains this text")
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    arms = args.arms.split(",")
    if len(set(arms)) != 4 or args.repetitions % 4:
        parser.error("expected four different arms and a multiple of four repetitions")
    args.output.mkdir(parents=True)
    binaries = {name: args.bin_dir.resolve() / name for name in [*arms, "client"]}
    env = dict(os.environ, GOMAXPROCS=str(len(os.sched_getaffinity(0))))
    cells = [cell for group in args.groups.split(",") for cell in arrival.GROUPS[group]]
    names = {cell: f"{cell[0]} {cell[1]} {cell[2]}" + (f" wait {cell[4]} ms" if cell[4] else "") for cell in cells}
    cells = [cell for cell in cells if not args.only or args.only in names[cell]]
    samples = {cell: [] for cell in cells}
    for repetition in range(1, args.repetitions + 1):
        order = [arms[index] for index in controlled.SQUARE[(repetition - 1) % 4]]
        for cell in cells:
            place, mode, clients, requests, wait = cell
            row = {}
            for arm in order:
                options = dict(variant=place.replace(" ", "") + (f"-wait{wait}" if wait else ""), requests=requests,
                               stagger_ms=0, trace=False, cpus=dict(zip(("server", "client"), arrival.PLACES[place])))
                if wait:
                    options["wait_ms"] = wait
                report = run.sample(arm, args.workload, clients, mode, repetition, binaries, args.output, env, options)
                if report["status"] != "passed":
                    print(json.dumps(report, indent=2), file=sys.stderr)
                    return 1
                row[arm] = arrival.metrics_of(report)
                for raw in (args.output / report["logs"]).glob("*.json"):
                    raw.unlink()
            samples[cell].append(row)
    result = []
    for cell in cells:
        changes = {}
        for metric in METRICS:
            if any(row[arm][metric] is None for row in samples[cell] for arm in arms):
                continue
            changes[metric] = {arm: controlled.estimate([math.log(row[arm][metric] / row[arms[0]][metric]) for row in samples[cell]])
                               for arm in arms[1:]}
            for arm in arms:
                changes[metric].setdefault("median", {})[arm] = statistics.median(row[arm][metric] for row in samples[cell])
        result.append(dict(cell=names[cell], changes=changes, samples=samples[cell]))
    (args.output / "versus.json").write_text(json.dumps(dict(arms=arms, workload=args.workload, cells=result), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
