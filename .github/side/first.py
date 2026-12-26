"""One server CPU: where does the first request of a new connection wait?"""
import bisect, json, math, os, re, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import gap_common as g

STAGES = ("accept", "claim", "serve")


def tracer(cpu):
    def start(port):
        out = tempfile.TemporaryFile("w+")
        process = subprocess.Popen(["sudo", "env", "BPFTRACE_PERF_RB_PAGES=4096", "bpftrace", str(HERE / "first.bt"), str(port), cpu],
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
            # The first thread accepts, so its id is the id of the process that owns the port.
            subprocess.run(["sudo", "pkill", "-INT", "-x", "bpftrace"], check=True)
            process.wait(timeout=60)
            out.seek(0)
            return out.read()
        return finish
    return start


def at(values, q):
    return round(sorted(values)[math.ceil(len(values) * q) - 1], 1) if values else None


def analyze(text, show):
    events = []
    for line in text.splitlines():
        if re.match(r"[EADRWSK] \d+ ", line):
            kind, stamp, *rest = line.split(None, 4)
            events.append((int(stamp), kind, rest))
    events.sort(key=lambda event: event[0])
    lost = sum(map(int, re.findall(r"Lost (\d+) events", text)))
    switches = [(stamp, int(rest[0]), int(rest[1]), rest[2] if len(rest) > 2 else "") for stamp, kind, rest in events if kind == "S"]
    accepting = {}
    begins = [switch[0] for switch in switches]

    def running(stamp):
        index = bisect.bisect_right(begins, stamp) - 1
        return switches[index][2] if index >= 0 else -1

    open_, done = {}, []
    for stamp, kind, rest in events:
        if kind in "SK":
            continue
        port = rest[0]
        if kind == "E":
            open_[port] = {"E": stamp}
        elif port in open_:
            open_[port].setdefault(kind, stamp)
            if kind == "A":
                accepting[running(stamp)] = accepting.get(running(stamp), 0) + 1
            if kind == "W":
                done.append(open_.pop(port))
    if not done or not accepting:
        return {"error": text[-1500:]}
    acceptor = max(accepting, key=accepting.get)
    done = [row for row in done if {"A", "R", "W"} <= set(row)]
    if not done:
        return {"error": "no complete first request"}
    done.sort(key=lambda row: row["W"] - row["E"])

    def shares(rows):
        """Time on the server CPU by thread between the handshake and the response, in us per request."""
        total = {}
        for row in rows:
            index = max(bisect.bisect_right(begins, row["E"]) - 1, 0)
            seen = set()
            while index < len(switches) and switches[index][0] < row["W"]:
                begin = max(switches[index][0], row["E"])
                end = min(switches[index + 1][0] if index + 1 < len(switches) else row["W"], row["W"])
                tid, name = switches[index][2], switches[index][3]
                kind = "idle" if tid == 0 else "acceptor" if tid == acceptor else name.split("/")[0]
                if begin < row["A"] and kind != "idle":
                    kind += "-before-accept"
                total[kind] = total.get(kind, 0) + max(end - begin, 0) / 1000
                seen.add(tid)
                total["switches"] = total.get("switches", 0) + 1
                index += 1
            total["threads"] = total.get("threads", 0) + len(seen - {0})
        return {kind: round(value / len(rows), 1) for kind, value in sorted(total.items(), key=lambda item: -item[1])[:12]}

    def stages(rows):
        parts = [[(row["A"] - row["E"]) / 1000, (row["R"] - row["A"]) / 1000, (row["W"] - row["R"]) / 1000] for row in rows]
        return {stage: [at([part[i] for part in parts], q) for q in (0.5, 0.9, 0.99)] for i, stage in enumerate(STAGES)}

    count = len(done)
    out = {"count": count, "lost": lost, "whole": [at([(r["W"] - r["E"]) / 1000 for r in done], q) for q in (0.5, 0.9, 0.99)], "stages": stages(done),
           "middle": shares(done[int(count * .4):int(count * .6)]), "slowest10": shares(done[int(count * .9):]),
           "slowest10_stages": stages(done[int(count * .9):])}
    if show:
        lines = []
        for row in done[int(count * .92):int(count * .92) + 3]:
            marks = [f"{kind}+{(row[kind] - row['E']) / 1000:.0f}" for kind in "DARW" if kind in row]
            low, high = bisect.bisect_right(begins, row["E"]) - 1, bisect.bisect_left(begins, row["W"])
            steps = [f"{(s[0] - row['E']) / 1000:.0f}:{'acceptor' if s[2] == acceptor else s[3] + '/' + str(s[2])}" for s in switches[max(low, 0):high]]
            lines.append(" ".join(marks) + " | " + " ".join(steps[:40]))
        out["examples"] = lines
    return out


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    place = g.layouts()["one"]
    for repetition in range(4):
        names = list(servers) if repetition % 2 else list(servers)[::-1]
        for rate in (14000, 24000):
            for name in names:
                row = g.measure(client, servers[name], place, 1024, 64, rate, total=65536, watch=tracer(place[0]))
                row["trace"] = analyze(row["trace"], repetition == 0)
                print(json.dumps(dict(server=name, clients=1024, share=rate, repetition=repetition, **row)), flush=True)


main()
