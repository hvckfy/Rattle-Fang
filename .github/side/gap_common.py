"""Start a server, load it and measure both processes."""
import json, math, os, statistics, subprocess, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "benchmarks"))
import run as harness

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
    first, *rest = every.split(",")
    # "one" is a sensitivity case: one server CPU and three client CPUs.
    return {"shared": (every, every), "split": (server, client), "one": (first, ",".join(rest))}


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


def main_thread(pid):
    """CPU time and time slices of the thread that accepts connections and checks the timeouts."""
    with open(f"/proc/{pid}/task/{pid}/schedstat") as stat:
        ran, _, slices = map(int, stat.read().split())
    return ran, slices


def load(client, port, cpus, clients, batch, total, rate=0, extra=(), env=None):
    with tempfile.TemporaryFile("w+") as out:
        process = subprocess.Popen(["taskset", "-c", cpus, client, "-port", str(port), "-clients", str(clients),
                                    "-requests", str(total // clients), "-batch", str(batch), "-rate", str(rate), *extra], stdout=out,
                                   env=dict(os.environ, **(env or {})))
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        report = json.load(out)
    seconds, count = report["elapsed_ns"] / 1e9, len(report["latency_ns"])
    if report["errors"] or not rate:
        return seconds, count, {"errors": len(report["errors"]), "rps": round(count / seconds)}
    latency = sorted(report["latency_ns"])
    # A request with a dial time is the first one of its connection.
    first = sorted(t for t, dial in zip(report["latency_ns"], report["dial_ns"]) if dial)
    kept = sorted(t for t, dial in zip(report["latency_ns"], report["dial_ns"]) if not dial)
    dials = sorted(filter(None, report["dial_ns"]))
    edge, per = latency[math.ceil(count * 0.99) - 1], total // clients
    slow = [i for i, t in enumerate(report["latency_ns"]) if t >= edge]
    after = [i for i in slow if i % per and report["dial_ns"][i - 1]]
    kinds = {"first": len(first), "slow_first": sum(report["dial_ns"][i] != 0 for i in slow) / len(slow), "slow_second": len(after) / len(slow),
             "slow_early": sum(i % per < 4 for i in slow) / len(slow)}
    for name, values in (("first", first), ("kept", kept), ("dial", dials)):
        kinds.update({f"{name}_p{q}": values[math.ceil(len(values) * q / 100) - 1] / 1e6 for q in (50, 90, 99) if values})
    load = harness.rate_metrics(report, rate, len(cpus.split(",")))
    return seconds, count, {"errors": 0, "rps": round(count / seconds), "connections": report["connections"], "kinds": kinds,
                            **{f"p{q}_ms": latency[math.ceil(count * q / 100) - 1] / 1e6 for q in (50, 95, 99, 99.9)},
                            "client_us": round(report["cpu_ns"] / count / 1000, 2), "client_peak_kb": usage.ru_maxrss, "load": load,
                            # The whole client process, with its start and the JSON report.
                            "client_user_us": round(usage.ru_utime / count * 1e6, 3), "client_system_us": round(usage.ru_stime / count * 1e6, 3),
                            "client_waits": round(usage.ru_nvcsw / count, 4), "client_preempted": round(usage.ru_nivcsw / count, 4)}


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
            cpu, before, main = cpu_seconds(server.pid), switches(server.pid), main_thread(server.pid)
            seconds, count, row = load(client, port, client_cpus, clients, batch, total, rate, extra, env)
            if watcher:
                row["trace"] = watcher()
            row["requests"] = count
            row["main_us"], row["main_slices"] = ((b - a) / scale / seconds for a, b, scale in zip(main, main_thread(server.pid), (1000, 1)))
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
