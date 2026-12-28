"""Repeat the repository's loopback workloads in alternating build order."""
import argparse
import itertools
import json
import os
from pathlib import Path
import time
import runpy

# Use the existing HTTP checks, warmups, shutdown and /proc accounting.
runner = runpy.run_path(str(Path(__file__).resolve().parents[1] / "run.py"))


def cases(additional=False):
    if additional:
        # Complete the concurrency levels of the historical Axum matrix.
        for payload in ("plaintext", "json"):
            yield payload, 64, "keep-alive", {}, 65536
            for clients in (64, 256, 1024):
                yield payload, clients, "new-tcp", {}, 8192
        return
    for payload in ("plaintext", "json"):
        for clients in (16, 256, 1024):
            yield payload, clients, "keep-alive", {}, 65536
        yield payload, 16, "new-tcp", {}, 8192
    yield "mixed", 256, "keep-alive", dict(mixed=True, wait_ms=1, deferred=True), 16384


def wait_for_capacity():
    # A matrix can open more connections than the host can track. Never
    # consume the last slots or change a machine-wide limit for a sample.
    deadline = time.monotonic() + 180
    while True:
        state = runner["connection_tracking"]()
        used = state["nf_conntrack_count"]["value"]
        maximum = state["nf_conntrack_max"]["value"]
        if used is None or maximum is None or used + 10000 < maximum * 0.7:
            return state
        if time.monotonic() >= deadline:
            raise RuntimeError("insufficient connection tracking capacity for loopback traffic")
        time.sleep(5)


def main():
    parser = argparse.ArgumentParser()
    for name in ("master", "candidate", "client", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--axum", type=Path)
    parser.add_argument("--cpus-per-side", type=int, choices=(2, 4), default=2,
                        help="logical CPUs per process, with disjoint server and generator masks")
    parser.add_argument("--additional", action="store_true",
                        help="run the remaining eight static workload and concurrency combinations")
    args = parser.parse_args()
    binaries = {name: getattr(args, name).resolve(strict=True) for name in ("master", "candidate", "client")}
    order = ("master", "candidate")
    orders = [order, order[::-1]] * 2
    if args.axum:
        binaries["axum"] = args.axum.resolve(strict=True)
        orders = list(itertools.permutations((*order, "axum")))
    cpus = sorted(os.sched_getaffinity(0))
    width = args.cpus_per_side
    if len(cpus) < 2 * width:
        parser.error(f"need at least {2 * width} logical CPUs")
    args.output.mkdir()
    with (args.output / "samples.jsonl").open("x") as stream:
        for payload, clients, mode, options, count in cases(args.additional):
            settings = dict(variant="traffic", requests=count, trace=False, stagger_ms=0, include_p55=True,
                            cpus=dict(server=cpus[:width], client=cpus[width:2 * width]), **options)
            for repetition, order in enumerate(orders, 1):
                for arm in order:
                    before = wait_for_capacity()
                    flags = settings.copy()
                    if arm == "axum":
                        # Tokio already waits asynchronously.
                        flags.pop("deferred", None)
                    row = runner["sample"](arm, payload, clients, mode, repetition, binaries,
                                           args.output, os.environ.copy(), flags)
                    row["connection_tracking"] = [before, runner["connection_tracking"]()]
                    if row["status"] != "passed":
                        print(json.dumps(row), file=stream, flush=True)
                        raise RuntimeError(f"{row['logs']}: {row['reason']}")
                    values = runner["latency_metrics"](row)
                    values["p55_ms"] = row["measurement"]["latency_ms"]["p55"]
                    row["metrics"] = values
                    print(json.dumps(row), file=stream, flush=True)


if __name__ == "__main__":
    main()
