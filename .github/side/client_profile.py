"""Compare changes of the load generator, added one at a time, at equal offered rates."""
import json, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g

ARMS = {"base": ((), {}), "spread": (("-spread",), {}), "open": (("-spread", "-open"), {}),
        "pace": (("-spread", "-open", "-pace"), {}), "gc": (("-spread", "-open"), {"GOGC": "400"})}


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    places, names, arms = g.layouts(), list(servers), list(ARMS)
    capacity = {clients: min(statistics.median(g.measure(client, servers[name], places["split"], clients, 64)["rps"] for _ in range(3))
                             for name in names) for clients in (64, 256, 1024)}
    print(json.dumps({"capacity": capacity}), flush=True)
    for repetition in range(3):
        order = arms[repetition * 2 % len(arms):] + arms[:repetition * 2 % len(arms)]
        for place in ("split", "shared"):
            for clients in capacity:
                for share in (20, 50, 80):
                    total = (131072 if clients == 1024 else 65536) if share == 20 else (262144 if clients == 1024 else 196608)
                    for name in names if repetition % 2 else names[::-1]:
                        for arm in order:
                            extra, env = ARMS[arm]
                            row = g.measure(client, servers[name], places[place], clients, 64,
                                            int(capacity[clients] * share / 100), total=total, extra=extra, env=env)
                            print(json.dumps(dict(server=name, place=place, clients=clients, share=share, mode=arm,
                                                  repetition=repetition, **row)), flush=True)


main()
