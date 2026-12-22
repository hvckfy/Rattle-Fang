"""Compare servers on shared CPUs and on two CPUs each for server and client."""
import json, os, subprocess, sys, tempfile, time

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


def load(client, port, cpus, clients, batch, total):
    with tempfile.TemporaryFile("w+") as out:
        process = subprocess.Popen(["taskset", "-c", cpus, client, "-port", str(port), "-clients", str(clients),
                                    "-requests", str(total // clients), "-batch", str(batch)], stdout=out)
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        report = json.load(out)
    latency = sorted(report["latency_ns"])
    seconds = report["elapsed_ns"] / 1e9

    def at(q):
        return round(latency[min(len(latency) - 1, int(q * len(latency)))] / 1e6, 2)

    return seconds, {"errors": len(report["errors"]), "rps": round(len(latency) / seconds), "p50_ms": at(0.5),
                     "p95_ms": at(0.95), "p99_ms": at(0.99), "p999_ms": at(0.999),
                     "client_cpus": round((usage.ru_utime + usage.ru_stime) / seconds, 2)}


def measure(client, command, layout, clients, batch):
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
            load(client, port, client_cpus, clients, batch, clients * 4)
            before = cpu_seconds(server.pid)
            seconds, row = load(client, port, client_cpus, clients, batch, 65536 if batch == 1 else 262144)
            row["server_cpus"] = round((cpu_seconds(server.pid) - before) / seconds, 2)
            return row
        finally:
            server.stdin.close()
            server.wait(timeout=60)


client, suite = sys.argv[1:3]
servers = [item.split("=", 1) for item in sys.argv[3:]]
places = layouts()
names = ["shared"] if suite == "variants" else ["shared", "split"]
cells = [(64, 1), (256, 1), (1024, 1), (64, 64), (1024, 64)] if suite == "variants" else [(256, 1), (1024, 1), (256, 64)]
for repetition in range(6):
    first = repetition % len(servers)
    order = servers[first:] + servers[:first]
    for place in names if repetition % 2 == 0 else names[::-1]:
        for clients, batch in cells:
            for name, command in order:
                row = measure(client, command, places[place], clients, batch)
                print(json.dumps(dict(server=name, mode=f"{place} {'new' if batch == 1 else 'keep-alive'}", clients=clients,
                                      gogc="100", **row)), flush=True)
