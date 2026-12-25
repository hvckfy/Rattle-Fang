"""Print the summary and the paired server differences of one rate run."""
import json, statistics as st, sys
from pathlib import Path

root = Path(sys.argv[1])
report = json.loads((root / "rate-results.json").read_text())
meta = report["metadata"]
print(report["status"], meta["fang_commit"], meta["cpu_model"], meta["runner_image"], json.dumps(meta["placements"]))
print("binaries", json.dumps(meta["binaries"]))
print("capacities", json.dumps(report["calibration"]["capacities"]))
print("errors", sum(r["measurement"]["errors"] + r["measurement"]["unattempted"] for r in report["samples"]), "samples", len(report["samples"]))
print((root / "summary.md").read_text())
runs = {(r["diagnostic"]["placement"], r["clients"], r["diagnostic"]["offered_share"], r["repetition"], r["framework"]): r["measurement"] for r in report["samples"]}
print("DIGEST placement clients share server: paired change against Fang of P50, P99, exchange P50; median [min, max]")
for place, clients, share in dict.fromkeys(k[:3] for k in runs):
    for server in ("axum", "gin", "keratine"):
        out = []
        for value in (lambda m: m["latency_ms"]["p50"], lambda m: m["latency_ms"]["p99"], lambda m: m["load"]["exchange_p50_ms"]):
            v = [100 * (value(runs[place, clients, share, n, server]) / value(runs[place, clients, share, n, "fang"]) - 1) for n in (1, 2, 3, 4)]
            out.append(f"{st.median(v):+.0f} [{min(v):+.0f}, {max(v):+.0f}]")
        print("DIGEST", place, clients, share, server, *out, sep=" | ")
for (place, clients, share, n, server), m in runs.items():
    print("ROW", json.dumps(dict(place=place, clients=clients, share=share, n=n, server=server, p99=m["latency_ms"]["p99"], p50=m["latency_ms"]["p50"],
                                 exchange_p99=m["load"]["exchange_p99_ms"], met=m["load"]["rate_met"], limits=m["load"]["client_limits"], rps=m["requests_per_second"], late=m["load"].get("late_p99_ms"),
                                 beat_ns=m["load"].get("heartbeat_ns"), cover=m["load"].get("heartbeat_expirations", 0) * 1e5 / (1e9 * m["successes"] / m["requests_per_second"]))))
covers = [r["measurement"]["load"]["heartbeat_expirations"] * 1e5 / (1e9 * r["measurement"]["successes"] / r["measurement"]["requests_per_second"]) for r in report["samples"]]
print("HEARTBEAT intervals", {r["measurement"]["load"]["heartbeat_ns"] for r in report["samples"]}, "coverage", min(covers), st.median(covers), max(covers), "below half", sum(c < 0.5 for c in covers))
print("STATUS", {r["status"] for r in report["samples"]}, "KEYS", sorted(report["samples"][0]["measurement"]), sorted(report["samples"][0]["measurement"]["load"]))
