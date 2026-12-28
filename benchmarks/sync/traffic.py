"""Repeat the repository's loopback workloads in alternating build order."""
import argparse
import json
import math
import os
from pathlib import Path
import runpy

# Use the existing HTTP checks, warmups, shutdown and /proc accounting.
runner = runpy.run_path(str(Path(__file__).resolve().parents[1] / "run.py"))


def cases():
    for payload in ("plaintext", "json"):
        for clients in (16, 256, 1024):
            yield payload, clients, "keep-alive", {}, 65536
        yield payload, 16, "new-tcp", {}, 8192
    yield "mixed", 256, "keep-alive", dict(mixed=True, wait_ms=1, deferred=True), 16384


def main():
    parser = argparse.ArgumentParser()
    for name in ("master", "candidate", "client", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    binaries = {name: getattr(args, name).resolve(strict=True) for name in ("master", "candidate", "client")}
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) < 4:
        parser.error("need at least four logical CPUs")
    args.output.mkdir()
    with (args.output / "samples.jsonl").open("x") as stream:
        for payload, clients, mode, options, count in cases():
            settings = dict(variant="traffic", requests=count, trace=False, stagger_ms=0,
                            cpus=dict(server=cpus[:2], client=cpus[2:4]), **options)
            for pair in range(4):
                order = ("master", "candidate")
                for arm in (order[::-1] if pair % 2 else order):
                    row = runner["sample"](arm, payload, clients, mode, pair + 1, binaries,
                                           args.output, os.environ.copy(), settings)
                    if row["status"] != "passed":
                        raise RuntimeError(f"{row['logs']}: {row['reason']}")
                    values = runner["latency_metrics"](row)
                    raw = args.output / row["logs"] / "measurement.json"
                    times = sorted(json.loads(raw.read_text())["latency_ns"])
                    values["p55_ms"] = times[math.ceil(0.55 * count) - 1] / 1e6
                    row["metrics"] = values
                    print(json.dumps(row), file=stream, flush=True)


if __name__ == "__main__":
    main()
