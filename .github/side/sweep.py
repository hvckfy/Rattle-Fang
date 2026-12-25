"""One server CPU: does the regular pass over all connection slots cause the tail with many connections?"""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    place, names = g.layouts()["one"], list(servers)
    for repetition in range(8):
        order = names[repetition % len(names):] + names[:repetition % len(names)]
        # The rates of the official matrix, where the slowest server sets them.
        for clients in (256, 1024):
            for rate in (14000, 24000):
                for name in order if repetition % 2 else order[::-1]:
                    row = g.measure(client, servers[name], place, clients, 64, rate, total=131072)
                    print(json.dumps(dict(server=name, clients=clients, share=rate, repetition=repetition, **row)), flush=True)


main()
