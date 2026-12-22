"""Split the time of new connections into client and server stages with kernel probes.

Arguments: stages.bt, the request generator, then name=executable for every server.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time

STAGES = ("dial", "queue", "serve", "read")


def quantile(counts, q):
    left = q * sum(counts.values())
    for bucket in sorted(counts):
        left -= counts[bucket]
        if left <= 0:
            return bucket * 0.25
    return None


def split(maps):
    counts = {int(k): v for k, v in maps.get("@requests", {}).items()}
    total = sum(counts.values())
    if not total:
        return {"traced": 0}

    def share(buckets):
        n = sum(counts[b] for b in buckets)
        return {s: round(sum(maps[f"@{s}_ns"].get(str(b), 0) for b in buckets) / n / 1e6, 2) for s in STAGES}

    slow, seen = [], 0
    for bucket in sorted(counts, reverse=True):
        slow.append(bucket)
        seen += counts[bucket]
        if seen >= total / 100:
            break
    server = {int(k): v for k, v in maps["@server_side"].items()}
    return {"traced": total, "all_ms": share(list(counts)), "slowest_1_percent_ms": share(slow),
            "kernel_p50_ms": quantile(counts, 0.5), "kernel_p99_ms": quantile(counts, 0.99),
            "server_p50_ms": quantile(server, 0.5), "server_p99_ms": quantile(server, 0.99),
            "overtaken": maps.get("@overtaken")}


def load(client, port, clients, total, gogc, cpus):
    done = subprocess.run(["taskset", "-c", cpus, client, "-port", str(port), "-clients", str(clients), "-requests", str(total // clients)],
                          stdout=subprocess.PIPE, env=dict(os.environ, GOGC=gogc), timeout=120)
    report = json.loads(done.stdout)
    latency = sorted(report["latency_ns"])

    def at(q):
        return round(latency[min(len(latency) - 1, int(q * len(latency)))] / 1e6, 2)

    return {"errors": len(report["errors"]), "rps": round(len(latency) / report["elapsed_ns"] * 1e9),
            "p50_ms": at(0.5), "p95_ms": at(0.95), "p99_ms": at(0.99), "max_ms": round(latency[-1] / 1e6, 1)}


def measure(script, client, server_path, clients, gogc, placement, traced):
    server_cpus, client_cpus = placement
    with tempfile.TemporaryFile("w+") as out, tempfile.TemporaryFile("w+") as events:
        server = subprocess.Popen(["taskset", "-c", server_cpus, server_path], stdin=subprocess.PIPE, stdout=out)
        try:
            while True:
                out.seek(0)
                line = out.read()
                if line.endswith("\n"):
                    break
                if server.poll() is not None:
                    raise RuntimeError(f"server ended with {server.returncode}")
                time.sleep(0.02)
            port = int(line.split()[1])
            load(client, port, clients, clients * 4, gogc, client_cpus)
            if not traced:
                return load(client, port, clients, 65536, gogc, client_cpus)
            tracer = subprocess.Popen(["sudo", "env", "BPFTRACE_MAX_MAP_KEYS=65536",
                                       "bpftrace", "-q", "-f", "json",
                                       script, str(port)], stdout=events, stderr=subprocess.PIPE, text=True)
            time.sleep(4)
            if tracer.poll() is not None:
                raise RuntimeError(tracer.stderr.read())
            row = load(client, port, clients, 65536, gogc, client_cpus)
            subprocess.run(["sudo", "pkill", "-INT", "-x", "bpftrace"], check=True)
            _, problems = tracer.communicate(timeout=60)
            events.seek(0)
            maps = {}
            for text in events:
                if text.strip():
                    entry = json.loads(text)
                    if entry.get("type") in ("map", "hist"):
                        maps.update(entry["data"])
            row.update(split(maps), problems=problems[-300:])
            return row
        finally:
            server.stdin.close()
            server.wait(timeout=60)


if __name__ == "__main__":
    script, client = sys.argv[1:3]
    servers = [item.split("=", 1) for item in sys.argv[3:]]
    for repetition in range(int(os.environ.get("REPETITIONS", "4"))):
        first = repetition % len(servers)
        for placement, gogc in (("0-3", "0-3"), "100"), (("0-3", "0-3"), "off"), (("0", "1-3"), "100"):
            for clients in (64, 256, 1024) if placement[0] == "0" else (256, 1024):
                for traced in (True, False):
                    for name, path in servers[first:] + servers[:first]:
                        row = measure(script, client, path, clients, gogc, placement, traced)
                        print(json.dumps(dict(server=name, clients=clients, gogc=gogc, server_cpus=placement[0],
                                              repetition=repetition, **row)), flush=True)
