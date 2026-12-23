"""Start a server, load it and measure both processes."""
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


def memory(pid):
    row = {}
    for name in ("smaps_rollup", "status"):
        with open(f"/proc/{pid}/{name}") as lines:
            for line in lines:
                for key, field in (("Rss:", "rss_kb"), ("Pss:", "pss_kb"), ("VmHWM:", "peak_rss_kb"), ("Threads:", "threads")):
                    if line.startswith(key):
                        row[field] = int(line.split()[1])
    return row


def stolen(cpus):
    wanted = {f"cpu{cpu}" for cpu in cpus.split(",")}
    with open("/proc/stat") as stat:
        return sum(int(line.split()[8]) for line in stat if line.split()[0] in wanted) / TICK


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


def load(client, port, cpus, clients, batch, total, rate=0, extra=(), env=None):
    with tempfile.TemporaryFile("w+") as out:
        process = subprocess.Popen(["taskset", "-c", cpus, client, "-port", str(port), "-clients", str(clients),
                                    "-requests", str(total // clients), "-batch", str(batch), "-rate", str(rate), *extra], stdout=out,
                                   env=dict(os.environ, **(env or {})))
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        report = json.load(out)
    latency = sorted(report["latency_ns"])
    seconds, count = report["elapsed_ns"] / 1e9, len(latency)
    # Split each latency into the delay before the send and the exchange itself.
    parts = sorted(zip(report["latency_ns"], report["late_ns"], report["dial_ns"]))
    slow = parts[int(0.99 * count):]
    pairs = [(whole, late) for whole, late, _ in parts]
    tail = pairs[int(0.99 * count):]
    exchange = sorted(whole - late - dial for whole, late, dial in parts)
    dials = sorted(dial for _, _, dial in parts if dial > 1000)
    lateness = sorted(report["late_ns"])

    def at(q):
        return round(latency[min(count - 1, int(q * count))] / 1e6, 3)

    return seconds, count, {"errors": len(report["errors"]), "rps": round(count / seconds), "p50_ms": at(0.5),
                            "p95_ms": at(0.95), "p99_ms": at(0.99), "p999_ms": at(0.999),
                            "exchange_p50_ms": exchange[count // 2] / 1e6, "exchange_p99_ms": exchange[int(0.99 * count)] / 1e6,
                            "late_p50_ms": lateness[count // 2] / 1e6, "late_p99_ms": lateness[int(0.99 * count)] / 1e6,
                            "tail_late_share": round(sum(late for _, late in tail) / max(1, sum(whole for whole, _ in tail)), 3),
                            "connections": report["connections"],
                            "tail_dialing": round(sum(dial > 1000 for _, _, dial in slow) / len(slow), 3),
                            "tail_dial_share": round(sum(dial for _, _, dial in slow) / max(1, sum(whole for whole, _, _ in slow)), 3),
                            "dial_p50_ms": dials[len(dials) // 2] / 1e6 if dials else None,
                            "profile": report.get("profile"), "client_peak_kb": usage.ru_maxrss,
                            "client_cpus": round((usage.ru_utime + usage.ru_stime) / seconds, 2),
                            "client_user_us": round(usage.ru_utime / count * 1e6, 2),
                            "client_system_us": round(usage.ru_stime / count * 1e6, 2),
                            "client_waits": round(usage.ru_nvcsw / count, 3),
                            "client_preempted": round(usage.ru_nivcsw / count, 3)}


def measure(client, command, layout, clients, batch, rate=0, total=None, keep=False, watch=None, extra=(), env=None):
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
            total = total or (32768 if batch == 1 else 196608)
            watcher = watch(port) if watch else None
            steal = stolen(server_cpus), stolen(client_cpus)
            cpu, before = cpu_seconds(server.pid), switches(server.pid)
            seconds, count, row = load(client, port, client_cpus, clients, batch, total, rate, extra, env)
            if watcher:
                row["trace"] = watcher()
            row["requests"] = count
            row["server_steal"], row["client_steal"] = (
                round((stolen(cpus) - before) / seconds, 4) for cpus, before in zip((server_cpus, client_cpus), steal))
            row.update(memory(server.pid))
            row["server_cpus"] = round((cpu_seconds(server.pid) - cpu) / seconds, 2)
            row["server_us"] = round((cpu_seconds(server.pid) - cpu) / count * 1e6, 2)
            row["server_waits"], row["server_preempted"] = (
                round((b - a) / count, 3) for a, b in zip(before, switches(server.pid)))
        finally:
            server.stdin.close()
            server.wait(timeout=60)
        if keep:
            out.seek(0)
            row["output"], row["sent"] = out.read(), count + clients * batch * 2
        return row
