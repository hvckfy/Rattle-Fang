"""Test whether the expiration sweep of Fang causes its tail, or compare it with other servers."""
import json, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g

check, client = sys.argv[1:3]
servers = dict(item.split("=", 1) for item in sys.argv[3:])
places = g.layouts()
sweep = check == "sweep"
cells = [(64, 64), (256, 64)] if sweep else [(64, 64), (256, 64), (1024, 64), (256, 1)]


def command(name, clients):
    # The same binary with slots for the clients and one slot for each worker.
    return f"{servers['fang']} --queue={clients}" if name == "few" else servers[name]


capacity = {}
for cell in cells:
    found = {name: statistics.median(g.measure(client, command(name, cell[0]), places["split"], *cell)["rps"] for _ in range(3))
             for name in (("fang", "axum") if sweep else servers)}
    capacity[cell] = min(found.values())
    print(json.dumps({"capacity": cell, "servers": found}), flush=True)
names = list(servers) + (["few"] if sweep else [])
for repetition in range(12 if sweep else 6):
    first = repetition % len(names)
    for place in ("split",) if sweep else (("shared", "split") if repetition % 2 == 0 else ("split", "shared")):
        for clients, batch in cells:
            for name in names[first:] + names[:first]:
                row = g.measure(client, command(name, clients), places[place], clients, batch, int(capacity[clients, batch] * 0.8), keep=True)
                text = row.pop("output")
                row.pop("sent")
                trace = {}
                for line in text.splitlines():
                    if line.startswith("SWEEP "):
                        words = line.split()[1:]
                        trace[words[0]] = int(words[1]) if len(words) == 2 else {k: int(v) for k, v in zip(words[1::2], words[2::2])}
                print(json.dumps(dict(server=name, place=place, mode="new" if batch == 1 else "keep-alive", clients=clients,
                                      share=80, repetition=repetition, **row, trace=trace)), flush=True)
