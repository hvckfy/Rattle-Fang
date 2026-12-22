"""Stage times inside Fang, the cost of measuring them, and system calls per request."""
import json, re, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g

client, base, *rest = sys.argv[1:]
servers = dict(item.split("=", 1) for item in rest)
split = g.layouts()["split"]
CELLS = [(64, 64), (256, 64), (1024, 64), (256, 1)]
CALLS = ("epoll_wait", "epoll_pwait", "epoll_ctl", "recvfrom", "sendto", "read", "write", "writev", "futex",
         "sched_yield", "accept4", "poll", "ppoll", "close", "shutdown")


def stages(text, requests):
    rows = {}
    for line in text.splitlines():
        if line.startswith("CORE_STAGE "):
            name, calls, _, measured, _, total, top, _ = line.split()[1:]
            if int(measured):
                rows[name] = {"calls": round(int(calls) / requests, 3), "mean_us": round(int(total) / int(measured) / 1e3, 3),
                              "max_us": round(int(top) / 1e3)}
    return rows


capacity = {cell: g.measure(client, servers[base], split, *cell)["rps"] for cell in CELLS}
for repetition in range(4):
    names = list(servers) if repetition % 2 == 0 else list(servers)[::-1]
    for cell in CELLS:
        for share in (50, 80):
            for name in names:
                if name == "axum":
                    continue
                row = g.measure(client, servers[name], split, *cell, int(capacity[cell] * share / 100), keep=True)
                text, sent = row.pop("output"), row.pop("sent")
                print(json.dumps({"check": "stages", "server": name, "clients": cell[0], "batch": cell[1], "share": share,
                                  "repetition": repetition, **row, "stages": stages(text, sent)}), flush=True)

for cell in CELLS:
    for name, command in servers.items():
        if name.endswith("-core"):
            continue
        # Root must not write to a file of this user in a sticky directory.
        with tempfile.TemporaryDirectory(dir=".") as folder:
            report = Path(folder) / "perf"
            events = ",".join(f"syscalls:sys_enter_{call}" for call in CALLS)
            row = g.measure(client, command, split, *cell, int(capacity[cell] * 0.8), watch=lambda pid: subprocess.Popen(
                ["sudo", "perf", "stat", "-x", ";", "-o", str(report), "-e", events, "-p", str(pid)]))
            counts = {}
            for line in report.read_text().splitlines():
                match = re.match(r"(\d+);.*sys_enter_(\w+)", line)
                if match and int(match[1]):
                    counts[match[2]] = round(int(match[1]) / row["requests"], 3)
        print(json.dumps({"check": "calls", "server": name, "clients": cell[0], "batch": cell[1], "calls": counts}), flush=True)
