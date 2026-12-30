#!/usr/bin/env python3
"""Compare servers at equal rates while the request generator runs on other physical cores.

`run` takes the samples of one runner. `pool` combines the results of several runners and checks whether this
comparison can be trusted. The limits of these checks are fixed here, before any result is known.
"""

import argparse
import gzip
import itertools
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys

# Isolated mode leaves out this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


ARMS = ("fang", "fang-copy", "axum")
CLIENTS = (16, 64, 256, 1024)
SHARES = (50, 65, 80)
REPETITIONS = 6  # Each order of the three servers once.
CALIBRATIONS = 3
MAX_REQUESTS_PER_CLIENT = 4096
REQUESTS = 131072

# The control server loses a known time: 10 µs on each request, or 200 µs on every 50th.
CONTROLS = {"slow-none": "--slow=none", "slow-all": "--slow=all", "slow-tail": "--slow=tail"}
CONTROL_CLIENTS, CONTROL_SHARE = 16, 20
STAMP_CLIENTS, STAMP_SHARE = 64, 65

MIN_RUNNERS, MIN_CPU_MODELS = 8, 2
LIMITED_SAMPLES = 0.05  # Largest share of samples in a cell with a missed rate or a busy client.
SAME_BINARY_CHANGE = 5.0  # Percent, for P99 of two copies of one file.
ALL_LOSS_US = (9.0, 13.0)
TAIL_LOSS_US = (195.0, 240.0)
STAMP_CHANGE = {"latency_p50_us": 5.0, "latency_p99_us": 10.0}  # Percent.
AGREEING_RUNNERS = 0.75
CLOCK_DRIFT = 0.001
# Two-sided 95% quantiles of Student's t, from one degree of freedom on.
STUDENT = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131)


def placement(cpus, root=Path("/sys/devices/system/cpu")):
    """Give the server one CPU of a physical core, leave the rest of that core idle, and give the client the others."""
    cores = {}
    for cpu in cpus:
        topology = root / f"cpu{cpu}" / "topology"
        core = tuple(int((topology / name).read_text()) for name in ("physical_package_id", "core_id"))
        cores.setdefault(core, []).append(cpu)
    if len(cores) < 2:
        raise ValueError("server and client need different physical cores")
    *others, last = (sorted(threads) for _, threads in sorted(cores.items()))
    return {"server": last[:1], "idle": last[1:], "client": [cpu for threads in others for cpu in threads]}


def options(places, variant, clients, **rest):
    return dict(variant=variant, placement="apart", cpus=places, batch=run.RATE_BATCH, stagger_ms=0, trace=False,
                extended_tail=True, requests=min(REQUESTS, clients * MAX_REQUESTS_PER_CLIENT), **rest)


def calibrations(places):
    for repetition in range(1, CALIBRATIONS + 1):
        arms = ("fang", "axum") if repetition % 2 else ("axum", "fang")
        for clients in CLIENTS:
            for arm in arms:
                yield arm, clients, repetition, options(places, "calibration", clients)


def cases(places, capacities):
    """Yield the compared cells and the controls. In each repetition, the servers of a cell run next to each other."""
    def rated(kind, clients, share, **rest):
        return options(places, f"{kind}-{share}", clients, kind=kind, offered_share=share,
                       rate=int(capacities[clients] * share / 100), **rest)

    orders = list(itertools.permutations(ARMS))
    control_orders = list(itertools.permutations(CONTROLS))
    for repetition in range(1, REPETITIONS + 1):
        for clients in CLIENTS:
            for share in SHARES:
                for arm in orders[(repetition - 1) % len(orders)]:
                    yield arm, clients, repetition, rated("compared", clients, share, arrivals=True)
        for arm in control_orders[(repetition - 1) % len(control_orders)]:
            yield arm, CONTROL_CLIENTS, repetition, rated(
                "control", CONTROL_CLIENTS, CONTROL_SHARE, arrivals=True, server_options=[CONTROLS[arm]])
        for arrivals in (True, False) if repetition % 2 else (False, True):
            yield "fang", STAMP_CLIENTS, repetition, rated(
                "stamped" if arrivals else "unstamped", STAMP_CLIENTS, STAMP_SHARE, arrivals=arrivals)


def quantile(ordered, permille):
    return ordered[(len(ordered) * permille + 999) // 1000 - 1] / 1000


def request_times(raw, clients, rate, arrivals):
    """Return percentiles in µs.

    The server time counts from the send of a request until its response is in the socket of the client. The scheduled
    time counts from the due time, for a client that sends and reads without any delay of its own. It includes the wait
    for a slow previous response, which the server time alone would hide.
    """
    latencies = raw["latency_ns"]
    result = {f"latency_{name}_us": quantile(sorted(latencies), permille)
              for name, permille in (("p50", 500), ("p99", 990), ("p99.9", 999))}
    if not arrivals:
        if "arrival_ns" in raw:
            raise ValueError("unexpected receive times")
        return result
    server, drift = raw.get("arrival_ns"), raw.get("clock_drift_ns", 0)
    if not isinstance(server, list) or len(server) != len(latencies) or any(type(value) is not int or value <= 0 for value in server):
        raise ValueError("incomplete or invalid receive times")
    if type(drift) is not int or abs(drift) > CLOCK_DRIFT * raw["elapsed_ns"]:
        raise ValueError(f"the wall clock moved by {drift} ns against the monotonic clock")
    per_client = len(server) // clients
    scheduled = []
    for client in range(clients):
        done = 0
        for request in range(per_client):
            at = client * per_client + request
            due = (request * clients + client) * 1_000_000_000 // rate
            done = max(due, done) + raw["dial_ns"][at] + server[at]
            scheduled.append(done - due)
    waits = [latency - blocked - late - dial - arrival for latency, blocked, late, dial, arrival
             in zip(latencies, raw["blocked_ns"], raw["late_ns"], raw["dial_ns"], server)]
    for name, values, wanted in (("server", server, (("p50", 500), ("p95", 950), ("p99", 990), ("p99.9", 999))),
                                 ("scheduled", scheduled, (("p99", 990),)), ("client_wait", waits, (("p99", 990),))):
        ordered = sorted(values)
        result.update({f"{name}_{label}_us": quantile(ordered, permille) for label, permille in wanted})
    return result


def compact(row, output):
    """Reduce a sample to the values of the comparison. The request times of the first repetition stay as a file."""
    diagnostic = row["diagnostic"]
    result = dict(arm=row["framework"], clients=row["clients"], repetition=row["repetition"], kind=diagnostic["kind"],
                  share=diagnostic["offered_share"], rate=diagnostic["rate"], logs=row["logs"], status=row["status"],
                  reason=row["reason"])
    if row["status"] != "passed":
        return result
    path = output / row["logs"] / "measurement.json"
    data = path.read_bytes()
    load, resources = row["measurement"]["load"], run.latency_metrics(row)
    try:
        times = request_times(json.loads(data), row["clients"], diagnostic["rate"], diagnostic["arrivals"])
    except ValueError as error:
        return dict(result, status="failed", reason=str(error))
    if row["repetition"] == 1:
        (path.parent / "measurement.json.gz").write_bytes(gzip.compress(data, mtime=0))
    path.unlink()
    return dict(result, rate_met=load["rate_met"], client_limits=load["client_limits"], client_cpu_share=load["client_cpu_share"],
                values=dict(times, **{name: resources[name] for name in (
                    "server_cpu_us_per_request", "client_cpu_us_per_request", "server_switches_per_request",
                    "server_peak_rss_mib")}))


def pairs(report, kind, clients, share, first, second, metric):
    """Return the values of two arms in each repetition in which both passed. An arm is a name, or a kind and a name."""
    def by_repetition(arm):
        wanted_kind, name = arm if isinstance(arm, tuple) else (kind, arm)
        return {row["repetition"]: row["values"][metric] for row in report["samples"]
                if row["status"] == "passed" and row["values"].get(metric) is not None
                and (row["kind"], row["arm"], row["clients"], row["share"]) == (wanted_kind, name, clients, share)}

    one, other = by_repetition(first), by_repetition(second)
    return [(one[repetition], other[repetition]) for repetition in sorted(one.keys() & other.keys())]


def change(reports, *cell):
    """The mean change of the first arm against the second in percent, with a 95% interval over the runners."""
    runners = [statistics.mean(math.log(one / other) for one, other in found)
               for found in (pairs(report, *cell) for report in reports) if found]
    if not runners:
        return None
    mean = statistics.mean(runners)
    result = dict(percent=100 * math.expm1(mean), runners=len(runners), higher=sum(value > 0 for value in runners))
    if len(runners) > 1:
        # More runners than the table has use its last value, which gives a slightly wider interval.
        half = STUDENT[min(len(runners) - 2, len(STUDENT) - 1)] * statistics.stdev(runners) / math.sqrt(len(runners))
        result.update(low=100 * math.expm1(mean - half), high=100 * math.expm1(mean + half))
    return result


def cell_rows(reports, clients, share):
    return [row for report in reports for row in report["samples"]
            if (row["kind"], row["clients"], row["share"]) == ("compared", clients, share)]


def limited(row):
    return row["status"] == "passed" and (not row["rate_met"] or "client-cpu" in row["client_limits"])


def median_value(reports, arm, clients, share, metric, kind="compared"):
    runners = []
    for report in reports:
        values = [row["values"][metric] for row in report["samples"]
                  if row["status"] == "passed" and row["values"].get(metric) is not None
                  and (row["kind"], row["arm"], row["clients"], row["share"]) == (kind, arm, clients, share)]
        if values:
            runners.append(statistics.median(values))
    return statistics.median(runners) if runners else None


def checks(reports):
    """Decide whether the comparison can be trusted. A check without data does not pass."""
    cells = [(clients, share) for clients in CLIENTS for share in SHARES]
    result = []

    def add(name, passed, detail):
        result.append(dict(name=name, passed=bool(passed), detail=detail))

    busy = {}
    for cell in cells:
        rows = cell_rows(reports, *cell)
        count = sum(row["status"] != "passed" or limited(row) for row in rows)
        if not rows or count > LIMITED_SAMPLES * len(rows):
            busy[cell] = f"{count}/{len(rows)}"
    add("the client is not the limit", not busy,
        "all cells" if not busy else "limited or failed samples: " + ", ".join(f"{c} clients at {s}%: {n}" for (c, s), n in busy.items()))

    copies = {cell: change(reports, "compared", *cell, "fang-copy", "fang", "server_p99_us") for cell in cells}
    worst = None if None in copies.values() else max(copies.items(), key=lambda item: abs(item[1]["percent"]))
    add("two copies of one binary do not differ", worst is not None and abs(worst[1]["percent"]) <= SAME_BINARY_CHANGE,
        "missing cells" if worst is None else
        f"largest P99 change {worst[1]['percent']:+.1f}% with {worst[0][0]} clients at {worst[0][1]}%, limit {SAME_BINARY_CHANGE:.0f}%")

    def loss(arm, metric):
        values = [(median_value([report], arm, CONTROL_CLIENTS, CONTROL_SHARE, metric, "control"),
                   median_value([report], "slow-none", CONTROL_CLIENTS, CONTROL_SHARE, "server_p50_us", "control")) for report in reports]
        return None if not values or any(None in pair for pair in values) else statistics.median(slow - base for slow, base in values)

    for name, arm, metric, (least, most) in (("10 µs on each request", "slow-all", "server_p50_us", ALL_LOSS_US),
                                             ("200 µs on every 50th request", "slow-tail", "server_p99_us", TAIL_LOSS_US)):
        shown = loss(arm, metric)
        add(f"a known loss is visible: {name}", shown is not None and least <= shown <= most,
            "missing" if shown is None else f"{shown:.1f} µs above the median without a loss, limits {least:.0f} to {most:.0f} µs")

    stamps = {metric: change(reports, None, STAMP_CLIENTS, STAMP_SHARE, ("stamped", "fang"), ("unstamped", "fang"), metric)
              for metric in STAMP_CHANGE}
    add("the receive times do not change the load", all(found and abs(found["percent"]) <= STAMP_CHANGE[metric] for metric, found in stamps.items()),
        ", ".join(f"{metric} {found['percent']:+.1f}%" if found else f"{metric} missing" for metric, found in stamps.items()))

    models = {report["metadata"]["cpu_model"] for report in reports}
    unclear = []
    for clients, share in cells:
        found = change(reports, "compared", clients, share, "fang", "axum", "server_p99_us")
        if found is None:
            unclear.append(f"{clients} clients at {share}%: missing")
        elif found.get("low") is not None and not found["low"] <= 0 <= found["high"]:
            agreeing = found["higher"] if found["percent"] > 0 else found["runners"] - found["higher"]
            if agreeing < AGREEING_RUNNERS * found["runners"]:
                unclear.append(f"{clients} clients at {share}%: {agreeing} of {found['runners']} runners agree")
    add("the result repeats", len(reports) >= MIN_RUNNERS and len(models) >= MIN_CPU_MODELS and not unclear,
        f"{len(reports)} runners, {len(models)} CPU models" + "".join(f"; {text}" for text in unclear))
    return result


def show_change(found):
    if found is None:
        return "n/a"
    text = f"{found['percent']:+.1f}%"
    return text + (f" ({found['low']:+.1f} to {found['high']:+.1f}), {found['higher']}/{found['runners']} higher" if "low" in found else "")


def show(value, digits=1):
    return "n/a" if value is None else f"{value:.{digits}f}"


def summary(reports):
    first = reports[0]["metadata"]
    lines = [
        f"## Server and client on different cores: {len(reports)} runner(s)", "",
        f"Fang `{first['fang_commit']}` · Axum {first['axum_version']} · `/plaintext`, up to {run.RATE_BATCH} requests per connection", "",
        "**Server time** counts from the send of a request until its response is in the socket of the client. "
        "**Scheduled** counts from the due time, for a client without any delay of its own. **Whole** also has the delays of "
        "the client. Values are medians over the runners, written as Fang / Axum. Changes are means of paired log ratios of Fang "
        "against Axum, with 95% intervals over the runners.", "",
        "| Clients | Load | Req/s | Server time P50 µs | Server time P99 µs | Change of P99 | Scheduled P99 µs | Change "
        "| Whole P99 µs | Change | Server CPU µs/req | Client CPU | Limited or failed |",
        "| ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- | ---: | ---: | ---: |",
    ]
    for clients in CLIENTS:
        for share in SHARES:
            rows = cell_rows(reports, clients, share)
            passed = [row for row in rows if row["status"] == "passed"]

            def both(metric, digits=1):
                return " / ".join(show(median_value(reports, arm, clients, share, metric), digits) for arm in ("fang", "axum"))

            def against(metric):
                return show_change(change(reports, "compared", clients, share, "fang", "axum", metric))

            lines.append("| " + " | ".join((
                str(clients), f"{share}%", f"{statistics.median(row['rate'] for row in rows):,.0f}" if rows else "n/a",
                both("server_p50_us"), both("server_p99_us"), against("server_p99_us"), both("scheduled_p99_us"), against("scheduled_p99_us"),
                both("latency_p99_us"), against("latency_p99_us"), both("server_cpu_us_per_request"),
                f"{100 * statistics.median(row['client_cpu_share'] for row in passed):.0f}%" if passed else "n/a",
                f"{sum(row['status'] != 'passed' or limited(row) for row in rows)}/{len(rows)}")) + " |")
    lines += ["", "### Can this comparison be trusted?", "", "| Check | Result | Detail |", "| --- | --- | --- |"]
    lines += [f"| {check['name']} | {'passed' if check['passed'] else '**not passed**'} | {check['detail']} |" for check in checks(reports)]
    if len(reports) < MIN_RUNNERS:
        lines += ["", f"One run is not enough. Pool at least {MIN_RUNNERS} runners before you use a number from this table."]
    return "\n".join(lines) + "\n"


def measure(bin_dir, output):
    output.mkdir(parents=True, exist_ok=True)
    binaries = {name: bin_dir.resolve() / name for name in ("fang", "fang-copy", "axum", "slow", "client")}
    copies = run.binary_identity({name: binaries[name] for name in ("fang", "fang-copy")})
    if copies["fang"] != copies["fang-copy"]:
        raise ValueError("the copy of the Fang binary differs")
    cpus = sorted(os.sched_getaffinity(0))
    places = placement(cpus)
    env = dict(os.environ, GOMAXPROCS=str(len(cpus)))
    metadata = run.metadata(cpus, binaries, output)
    metadata.update(axum_version="0.8.9", binaries=run.binary_identity(binaries), placement=places, rustc_version=subprocess.check_output(
        ["rustc", "--version"], cwd=Path(__file__).parent / "axum", text=True).strip())
    report = dict(schema_version=1, matrix="apart", status="incomplete", metadata=metadata, capacities={}, samples=[])
    binaries.update({arm: binaries["slow"] for arm in CONTROLS})

    def publish():
        (output / "apart-results.json").write_text(json.dumps(report, indent=1) + "\n")
        (output / "summary.md").write_text(summary([report]))

    def take(arm, clients, repetition, diagnostic):
        return run.sample(arm, "plaintext", clients, "keep-alive", repetition, binaries, output, env, diagnostic)

    found = {}
    for case in calibrations(places):
        row = take(*case)
        if row["status"] != "passed":
            report.update(status="failed", reason=f"{row['logs']}: {row['reason']}")
            publish()
            return 1
        found.setdefault(row["clients"], {}).setdefault(row["framework"], []).append(row["measurement"]["requests_per_second"])
    # The slower server sets the rate of a cell, so that both get the same rate.
    capacities = {clients: min(statistics.median(values) for values in arms.values()) for clients, arms in found.items()}
    report["capacities"] = {str(clients): arms for clients, arms in found.items()}
    for case in cases(places, capacities):
        row = compact(take(*case), output)
        report["samples"].append(row)
        if row["status"] != "passed":
            print(f"{row['logs']}: {row['reason']}", file=sys.stderr)
        publish()
    report["status"] = "passed" if all(row["status"] == "passed" for row in report["samples"]) else "failed"
    publish()
    return 0 if report["status"] == "passed" else 1


def pool(output, paths):
    reports = [json.loads(path.read_text()) for path in paths]
    revisions = {(report["metadata"]["fang_commit"], report["metadata"]["binaries"]["axum"]["sha256"]) for report in reports}
    if len(revisions) != 1 or any(report["matrix"] != "apart" or report["schema_version"] != 1 for report in reports):
        raise ValueError("the results are not from the same servers and version of this comparison")
    if len({(report["metadata"]["run_id"], report["metadata"]["run_attempt"]) for report in reports}) != len(reports):
        raise ValueError("a run is listed twice")
    output.write_text(summary(reports))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("--bin-dir", type=Path, required=True)
    one.add_argument("--output", type=Path, required=True)
    several = commands.add_parser("pool")
    several.add_argument("--output", type=Path, required=True)
    several.add_argument("results", type=Path, nargs="+", help="apart-results.json of each run")
    args = parser.parse_args()
    return measure(args.bin_dir, args.output) if args.command == "run" else pool(args.output, args.results)


if __name__ == "__main__":
    sys.exit(main())
