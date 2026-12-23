"""Profile the load generator at equal offered rates, next to runs without a profile."""
import json, statistics, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g

PROFILED = {("fang", clients, share) for clients in (64, 1024) for share in (20, 80)}


def top(client, path, *options):
    done = subprocess.run(["go", "tool", "pprof", "-top", "-nodecount=45", *options, client, path],
                          capture_output=True, text=True, check=True)
    return done.stdout


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    places, names = g.layouts(), list(servers)
    capacity = {clients: min(statistics.median(g.measure(client, servers[name], places["split"], clients, 64)["rps"] for _ in range(3))
                             for name in names) for clients in (64, 256, 1024)}
    print(json.dumps({"capacity": capacity}), flush=True)
    with tempfile.TemporaryDirectory() as folder:
        path = folder + "/cpu"
        modes = {"control": ((), {}), "observe": (("-observe", path), {}), "nogc": ((), {"GOGC": "off"})}
        for repetition in range(3):
            order = names[repetition % len(names):] + names[:repetition % len(names)]
            for place in ("split", "shared"):
                for clients in capacity:
                    for share in (20, 50, 80):
                        for mode, (extra, env) in modes.items():
                            for name in order:
                                row = g.measure(client, servers[name], places[place], clients, 64,
                                                int(capacity[clients] * share / 100), total=65536 if share == 20 else None,
                                                extra=extra, env=env)
                                print(json.dumps(dict(server=name, place=place, clients=clients, share=share, mode=mode,
                                                      repetition=repetition, **row)), flush=True)
                                if extra and repetition == 0 and (name, clients, share) in PROFILED:
                                    print(f"PROFILE {place} {clients} {share}\n" + top(client, path) +
                                          "CUMULATIVE\n" + top(client, path, "-cum"), flush=True)


main()
