"""Compare the load generator with and without a heartbeat for its timers."""
import json, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g

BEATS = {"none": "", "100us": "100us", "50us": "50us"}


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    places, names, beats = g.layouts(), list(servers), list(BEATS)
    capacity = {(place, clients): min(statistics.median(g.measure(client, servers[name], places[place], clients, 64)["rps"] for _ in range(3))
                                      for name in names) for place in ("split", "one", "shared") for clients in (64, 256, 1024)}
    print(json.dumps({"capacity": {f"{a}-{b}": most for (a, b), most in capacity.items()}}), flush=True)
    for repetition in range(4):
        order = beats[repetition % 3:] + beats[:repetition % 3]
        for (place, clients), most in capacity.items():
            for share in (40, 80):
                for name in names if repetition % 2 else names[::-1]:
                    for beat in order:
                        row = g.measure(client, servers[name], places[place], clients, 64, int(most * share / 100), total=131072,
                                        env={"CLIENT_BEAT": BEATS[beat]})
                        print(json.dumps(dict(server=name, place=place, clients=clients, share=share, mode=beat,
                                              repetition=repetition, **row)), flush=True)


main()
