"""Follow requests through the kernel, and compare Fang with Axum at the same rates."""
import json, os, re, statistics, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import gap_common as g

STAGES = ("send", "claim", "serve", "return", "read")


def tracer(script):
    def start(port):
        out = tempfile.TemporaryFile("w+")
        process = subprocess.Popen(["sudo", "env", "BPFTRACE_PERF_RB_PAGES=1024", "bpftrace", str(HERE / script), str(port)],
                                   stdout=out, stderr=subprocess.STDOUT)
        deadline = time.time() + 30
        while True:
            out.seek(0)
            if "READY" in out.read():
                break
            if process.poll() is not None or time.time() > deadline:
                out.seek(0)
                raise RuntimeError("bpftrace: " + out.read()[-2000:])
            time.sleep(0.05)
        out.seek(0, os.SEEK_END)
        time.sleep(0.5)

        def finish():
            subprocess.run(["sudo", "pkill", "-INT", "-x", "bpftrace"], check=True)
            process.wait(timeout=60)
            out.seek(0)
            return out.read()
        return finish
    return start


def path(text):
    rows = [[int(word) for word in line.split()[2:]] for line in text.splitlines() if re.fullmatch(r"R( \d+){6}", line)]
    lost = sum(int(count) for count in re.findall(r"Lost (\d+) events", text))
    if not rows:
        return {"error": text[-1500:]}
    rows.sort(key=sum)
    count = len(rows)
    out = {"count": count, "lost": lost}
    for name, low, high in (("middle", 0.4, 0.6), ("top5", 0.95, 1), ("top1", 0.99, 1)):
        part = rows[int(low * count):max(int(low * count) + 1, int(high * count))]
        out[name] = {stage: round(statistics.fmean(row[i] for row in part) / 1000, 2) for i, stage in enumerate(STAGES)}
    for name, q in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99)):
        out[name] = {stage: round(sorted(row[i] for row in rows)[int(q * count)] / 1000, 2) for i, stage in enumerate(STAGES)}
        out[name]["whole"] = round(sum(rows[int(q * count)]) / 1000, 2)
    return out


def queue(text):
    rows = re.findall(r"^@(\w+)\[(.+), (\d)\]: (\d+)$", text, re.M)
    out = {}
    for name, program, kind, value in rows:
        out.setdefault(f"{program}/{'wake' if kind == '1' else 'preempted'}", {})[name] = int(value)
    kept = sorted(out.items(), key=lambda item: -item[1].get("count", 0))[:8]
    return dict(kept) if kept else {"error": text[-1500:]}


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    places, names = g.layouts(), list(servers)
    modes = {"control": (None, None), "path": (tracer("path.bt"), path), "queue": (tracer("queue.bt"), queue)}
    capacity = {f"{place}-{clients}": min(statistics.median(g.measure(client, servers[name], places[place], clients, 64)["rps"] for _ in range(3))
                                          for name in ("fang", "axum")) for place in ("split", "one") for clients in (64, 256, 1024)}
    print(json.dumps({"capacity": capacity}), flush=True)
    for repetition in range(6):
        order = names[repetition % len(names):] + names[:repetition % len(names)]
        for key, most in capacity.items():
            place, clients = key.split("-")
            for mode, (watch, read) in modes.items():
                if mode == "queue" and repetition > 2:
                    continue
                for name in order:
                    row = g.measure(client, servers[name], places[place], int(clients), 64, int(most * 0.8), total=131072, watch=watch)
                    if read:
                        row["trace"] = read(row["trace"])
                    print(json.dumps(dict(server=name, place=place, clients=int(clients), share=80, mode=mode,
                                          repetition=repetition, **row)), flush=True)


if __name__ == "__main__":
    main()
