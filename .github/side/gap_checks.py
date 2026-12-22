"""Compare variants of Fang with Axum without a rate limit and at an equal request rate."""
import json, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g

client = sys.argv[1]
servers = [item.split("=", 1) for item in sys.argv[2:]]
fangs = [item for item in servers if item[0] != "axum"]
places = g.layouts()
cells = [(256, 1), (64, 64), (256, 64), (1024, 64)]
# The split is the tighter place for the client, so its slowest server sets the rates for every cell.
capacity = {cell: min(statistics.median(g.measure(client, command, places["split"], *cell)["rps"] for _ in range(3))
                      for _, command in servers) for cell in cells}
print(json.dumps({"capacity": {f"{clients}/{batch}": value for (clients, batch), value in capacity.items()}}), flush=True)
for repetition in range(6):
    first = repetition % len(servers)
    order = servers[first:] + servers[:first]
    for place in ("shared", "split") if repetition % 2 == 0 else ("split", "shared"):
        for clients, batch in cells:
            for share in (0, 80) if place == "split" else (80,):
                for name, command in order:
                    row = g.measure(client, command, places[place], clients, batch, int(capacity[clients, batch] * share / 100))
                    print(json.dumps(dict(server=name, place=place, mode="new" if batch == 1 else "keep-alive",
                                          clients=clients, share=share, repetition=repetition, **row)), flush=True)

# Requests that keep a worker busy: every 16th computes for about 1 ms, or all of them wait for 1 ms.
slow = [(option, clients) for option in ("--work", "--wait-ms=1") for clients in (64, 256)]
names = dict(fangs)
rates = {key: int(0.8 * statistics.median(g.measure(client, f"{names['fang']} {key[0]}", places["split"], key[1], 64, total=32768)["rps"]
                                         for _ in range(3))) for key in slow}
print(json.dumps({"slow_rates": {f"{option}/{clients}": rate for (option, clients), rate in rates.items()}}), flush=True)
for repetition in range(6):
    first = repetition % len(fangs)
    for option, clients in slow:
        for name, command in fangs[first:] + fangs[:first]:
            row = g.measure(client, f"{command} {option}", places["split"], clients, 64, rates[option, clients], total=32768)
            print(json.dumps(dict(server=name, place="split", mode=option, clients=clients, share=80, repetition=repetition, **row)), flush=True)
