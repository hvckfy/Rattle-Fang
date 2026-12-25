"""Compare variants of the worker pool with Axum at the same absolute request rates."""
import json, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    places, names = g.layouts(), list(servers)
    capacity = {(place, clients): min(statistics.median(g.measure(client, servers[name], places[place], clients, 64)["rps"] for _ in range(3))
                                      for name in ("fang", "axum")) for place in ("split", "one", "shared") for clients in (64, 256, 1024)}
    print(json.dumps({"capacity": {f"{place}-{clients}": most for (place, clients), most in capacity.items()}}), flush=True)
    for repetition in range(8):
        order = names[repetition % len(names):] + names[:repetition % len(names)]
        for (place, clients), most in capacity.items():
            for name in order if repetition % 2 else order[::-1]:
                row = g.measure(client, servers[name], places[place], clients, 64, int(most * 0.8), total=131072)
                print(json.dumps(dict(server=name, place=place, clients=clients, share=80, repetition=repetition, **row)), flush=True)


main()
