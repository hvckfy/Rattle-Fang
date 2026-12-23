"""Compare the load generator with and without its changes on the same host."""
import json, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g

ARMS = {"old": "spread open gc", "open": "spread gc", "spread": "gc", "new": ""}
REQUESTS = 262144


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    places, names, arms = g.layouts(), list(servers), list(ARMS)
    capacity = {f"{place}-{clients}": min(statistics.median(g.measure(client, servers[name], places[place], clients, 64)["rps"] for _ in range(3))
                                          for name in names) for place in places for clients in (64, 256, 1024)}
    print(json.dumps({"capacity": capacity}), flush=True)
    for repetition in range(4):
        order = arms[repetition:] + arms[:repetition]
        for place in ("split", "shared"):
            for clients in (64, 256, 1024):
                for share in (50, 65, 80):
                    for name in names if repetition % 2 else names[::-1]:
                        for arm in order:
                            row = g.measure(client, servers[name], places[place], clients, 64, int(capacity[f"{place}-{clients}"] * share / 100),
                                            total=REQUESTS, env={"CLIENT_OFF": ARMS[arm]})
                            print(json.dumps(dict(server=name, place=place, clients=clients, share=share, mode=arm,
                                                  repetition=repetition, **row)), flush=True)


main()
