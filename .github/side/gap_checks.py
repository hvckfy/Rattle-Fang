"""Compare scheduler variants of Fang with Axum without a rate limit and at an equal request rate."""
import json, os, statistics, subprocess, sys, tempfile, time

TICK = os.sysconf("SC_CLK_TCK")


def layouts():
    cores = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        with open(f"/sys/devices/system/cpu/cpu{cpu}/topology/core_id") as core:
            cores.setdefault(core.read().strip(), []).append(str(cpu))
    every = ",".join(cpu for group in cores.values() for cpu in group)
    groups = list(cores.values())
    if len(groups) == 1:
        groups = [groups[0][:2], groups[0][2:]]
    half = len(groups) // 2
    server, client = (",".join(cpu for group in part for cpu in group) for part in (groups[:half], groups[half:]))
    print(json.dumps({"cores": cores, "split": [server, client]}), flush=True)
    return {"shared": (every, every), "split": (server, client)}


def cpu_seconds(pid):
    with open(f"/proc/{pid}/stat") as stat:
        fields = stat.read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICK


def switches(pid):
    voluntary = forced = 0
    for task in os.listdir(f"/proc/{pid}/task"):
        with open(f"/proc/{pid}/task/{task}/status") as status:
            for line in status:
                if line.startswith("voluntary_ctxt"):
                    voluntary += int(line.split()[1])
                elif line.startswith("nonvoluntary_ctxt"):
                    forced += int(line.split()[1])
    return voluntary, forced


def load(client, port, cpus, clients, batch, total, rate=0):
    with tempfile.TemporaryFile("w+") as out:
        process = subprocess.Popen(["taskset", "-c", cpus, client, "-port", str(port), "-clients", str(clients),
                                    "-requests", str(total // clients), "-batch", str(batch), "-rate", str(rate)], stdout=out)
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        report = json.load(out)
    latency = sorted(report["latency_ns"])
    seconds, count = report["elapsed_ns"] / 1e9, len(latency)

    def at(q):
        return round(latency[min(count - 1, int(q * count))] / 1e6, 3)

    return seconds, count, {"errors": len(report["errors"]), "rps": round(count / seconds), "p50_ms": at(0.5),
                            "p95_ms": at(0.95), "p99_ms": at(0.99), "p999_ms": at(0.999),
                            "client_cpus": round((usage.ru_utime + usage.ru_stime) / seconds, 2),
                            "client_user_us": round(usage.ru_utime / count * 1e6, 2),
                            "client_system_us": round(usage.ru_stime / count * 1e6, 2),
                            "client_waits": round(usage.ru_nvcsw / count, 3),
                            "client_preempted": round(usage.ru_nivcsw / count, 3)}


def measure(client, command, layout, clients, batch, rate=0):
    server_cpus, client_cpus = layout
    with tempfile.TemporaryFile("w+") as out:
        server = subprocess.Popen(["taskset", "-c", server_cpus] + command.split(), stdin=subprocess.PIPE, stdout=out)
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
            load(client, port, client_cpus, clients, batch, clients * batch * 2)
            cpu, before = cpu_seconds(server.pid), switches(server.pid)
            seconds, count, row = load(client, port, client_cpus, clients, batch, 32768 if batch == 1 else 196608, rate)
            row["server_cpus"] = round((cpu_seconds(server.pid) - cpu) / seconds, 2)
            row["server_us"] = round((cpu_seconds(server.pid) - cpu) / count * 1e6, 2)
            row["server_waits"], row["server_preempted"] = (
                round((b - a) / count, 3) for a, b in zip(before, switches(server.pid)))
            return row
        finally:
            server.stdin.close()
            server.wait(timeout=60)


client = sys.argv[1]
servers = [item.split("=", 1) for item in sys.argv[2:]]
places = layouts()
cells = [(256, 1), (64, 64), (256, 64), (1024, 64)]
# The split is the tighter place for the client, so its slowest server sets the rates for every cell.
capacity = {cell: min(statistics.median(measure(client, command, places["split"], *cell)["rps"] for _ in range(3))
                      for _, command in servers) for cell in cells}
print(json.dumps({"capacity": {f"{clients}/{batch}": value for (clients, batch), value in capacity.items()}}), flush=True)
for repetition in range(6):
    first = repetition % len(servers)
    order = servers[first:] + servers[:first]
    for place in ("shared", "split") if repetition % 2 == 0 else ("split", "shared"):
        for clients, batch in cells:
            for share in (0, 80) if place == "split" else (80,):
                for name, command in order:
                    row = measure(client, command, places[place], clients, batch, int(capacity[clients, batch] * share / 100))
                    print(json.dumps(dict(server=name, place=place, mode="new" if batch == 1 else "keep-alive",
                                          clients=clients, share=share, repetition=repetition, **row)), flush=True)
