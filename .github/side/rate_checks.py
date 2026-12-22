"""Compare servers without probes: closed loop, then at equal scheduled request rates."""
import json, os, statistics, subprocess, sys, tempfile, time


def load(client, port, clients, gogc, rate=0, total=65536, batch=1):
    done = subprocess.run([client, "-port", str(port), "-clients", str(clients), "-requests", str(total // clients),
                           "-rate", str(rate), "-batch", str(batch)], stdout=subprocess.PIPE, env=dict(os.environ, GOGC=gogc), timeout=120)
    report = json.loads(done.stdout)
    latency = sorted(report["latency_ns"])

    def at(q):
        return round(latency[min(len(latency) - 1, int(q * len(latency)))] / 1e6, 2)

    return {"errors": len(report["errors"]), "rps": round(len(latency) / report["elapsed_ns"] * 1e9),
            "p50_ms": at(0.5), "p95_ms": at(0.95), "p99_ms": at(0.99)}


def measure(client, command, clients, gogc, rate=0, batch=1):
    with tempfile.TemporaryFile("w+") as out:
        server = subprocess.Popen(command.split(), stdin=subprocess.PIPE, stdout=out)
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
            load(client, port, clients, gogc, total=clients * 4)
            return load(client, port, clients, gogc, rate, batch=batch)
        finally:
            server.stdin.close()
            server.wait(timeout=60)


client = sys.argv[1]
servers = [item.split("=", 1) for item in sys.argv[2:]]
paths = dict(servers)
capacity = statistics.median(measure(client, paths["before"], 256, "100")["rps"] for _ in range(5))
print(json.dumps({"capacity_before": capacity}), flush=True)
for repetition in range(6):
    first = repetition % len(servers)
    order = servers[first:] + servers[:first]
    for clients in (16, 64, 256, 1024):
        for batch in (1, 64):
            for name, command in order:
                print(json.dumps(dict(server=name, mode="closed" if batch == 1 else "keep-alive", clients=clients, gogc="100",
                                      **measure(client, command, clients, "100", batch=batch))), flush=True)
        if clients < 256:
            continue
        for share in (70, 95):
            for name, command in order:
                print(json.dumps(dict(server=name, mode=f"{share}%", clients=clients, gogc="100",
                                      **measure(client, command, clients, "100", int(capacity * share / 100)))), flush=True)
