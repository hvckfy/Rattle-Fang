"""One server CPU: does the regular pass over all connection slots cause the tail with many connections?"""
import json, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    place, names = g.layouts()["one"], list(servers)
    capacity = {clients: min(statistics.median(g.measure(client, servers[name], place, clients, 64)["rps"] for _ in range(3))
                             for name in ("fang", "axum")) for clients in (256, 1024)}
    print(json.dumps({"capacity": capacity}), flush=True)
    for repetition in range(10):
        order = names[repetition % len(names):] + names[:repetition % len(names)]
        for clients, most in capacity.items():
            for share in (50, 65):
                for name in order if repetition % 2 else order[::-1]:
                    row = g.measure(client, servers[name], place, clients, 64, int(most * share / 100), total=131072)
                    print(json.dumps(dict(server=name, clients=clients, share=share, repetition=repetition, **row)), flush=True)


main()
