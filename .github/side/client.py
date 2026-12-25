"""Find out what makes a request cost the load generator more CPU time with one server than with another."""
import json, re, socket, statistics, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gap_common as g
import timeline as t


def reply(command):
    """The exact bytes of two responses on one connection."""
    server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    port = int(server.stdout.readline().split()[1])
    out = []
    with socket.create_connection(("127.0.0.1", port), 5) as peer:
        for _ in range(2):
            peer.sendall(f"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            data = b""
            while not data.endswith(b"Hello, World!"):
                part = peer.recv(65536)
                if not part:
                    break
                data += part
            out.append(data.decode())
    server.stdin.close()
    server.wait(timeout=60)
    return out


def calls(text):
    out = {name.rsplit("sys_enter_", 1)[-1]: int(value) for name, value in re.findall(r"^@calls\[(.+)\]: (\d+)$", text, re.M)}
    for name in ("events", "read_empty", "polls_with_events"):
        out[name] = sum(map(int, re.findall(rf"^@{name}: (\d+)$", text, re.M)))
    wakes = sorted(((int(n), f"{a}>{b}") for a, b, n in re.findall(r"^@wakes\[(.+), (.+)\]: (\d+)$", text, re.M)), reverse=True)
    out["wakes"] = {name: n for n, name in wakes[:14]}
    return out if len(out) > 4 else {"error": text[-1500:]}


def main():
    client = sys.argv[1]
    servers = dict(item.split("=", 1) for item in sys.argv[2:])
    places, names = g.layouts(), list(servers)
    for name in names:
        print(json.dumps({"reply": name, "bytes": reply(servers[name])}), flush=True)
    first = g.measure(client, servers["fang"], places["split"], 64, 64, 20000, watch=t.tracer("calls.bt"))
    print(json.dumps({"probe": calls(first["trace"])}), flush=True)
    capacity = {(place, clients): min(statistics.median(g.measure(client, servers[name], places[place], clients, 64)["rps"] for _ in range(3))
                                      for name in ("fang", "axum")) for place in ("split", "one") for clients in (64, 256, 1024)}
    print(json.dumps({"capacity": {f"{a}-{b}": most for (a, b), most in capacity.items()}}), flush=True)
    for repetition in range(6):
        order = names[repetition % len(names):] + names[:repetition % len(names)]
        for (place, clients), most in capacity.items():
            for share in (30, 50, 80) if place == "split" else (80,):
                for mode in ("control", "calls"):
                    if mode == "calls" and repetition > 1:
                        continue
                    for name in order if repetition % 2 else order[::-1]:
                        row = g.measure(client, servers[name], places[place], clients, 64, int(most * share / 100), total=131072,
                                        watch=t.tracer("calls.bt") if mode == "calls" else None)
                        if mode == "calls":
                            row["trace"] = calls(row["trace"])
                        print(json.dumps(dict(server=name, place=place, clients=clients, share=share, mode=mode,
                                              repetition=repetition, **row)), flush=True)


main()
