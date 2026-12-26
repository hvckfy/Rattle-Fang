"""Validate the wire schedule and partition every latency in worker order."""

from collections import defaultdict
from functools import lru_cache

CLIENTS = 1024
PER_CLIENT = 64
REQUESTS = CLIENTS * PER_CLIENT
DENOMINATORS = {"initial": 1024, "reconnect": 3072, "interior": 57344, "last": 4096}


def integer(value):
    if type(value) is not int or not -(1 << 63) <= value < (1 << 63):
        raise ValueError("expected a signed 64-bit integer")
    return value


def vector(values, size):
    if not isinstance(values, list) or len(values) != size:
        raise ValueError(f"expected {size} observations")
    return values


def lengths(worker, shifted):
    if not shifted:
        return [16] * 4
    # Spread the three reconnects over all 16 residues without moving the
    # mean boundary. Each extreme occurs half as often as the other shifts.
    first = 24 if worker % 32 == 16 else 8 + worker % 16
    return [first, 16, 16, 32 - first]


@lru_cache(maxsize=2)
def phases(shifted):
    labels = []
    for worker in range(CLIENTS):
        for index, size in enumerate(lengths(worker, shifted)):
            labels.append("initial" if index == 0 else "reconnect")
            labels.extend(["interior"] * (size - 2))
            labels.append("last")
    return tuple(labels)


def distribution(series):
    times = sorted(series)
    if not times:
        return None
    return dict(count=len(times), **{
        f"p{p}_ms": times[(len(times) * p - 1) // 100] / 1e6 for p in (50, 95, 99)
    })


def interval(row, name, start, end, expected, stats):
    a, b = name + "_start_ns", name + "_end_ns"
    if not expected:
        if a in row or b in row:
            raise ValueError(f"unexpected {name}")
        return start
    first, last = integer(row[a]), integer(row[b])
    if not start <= first <= last <= end:
        raise ValueError(f"invalid {name} interval")
    stats[name].append(last - first)
    return last


def timings(raw, labels, setup, elapsed):
    """Trace gaps include client work and descheduling. No per-request due time exists."""
    details = defaultdict(list)
    by_phase = {name: defaultdict(list) for name in DENOMINATORS}
    for worker, trace in enumerate(vector(raw["workers"], CLIENTS)):
        ready, released, started, done = (integer(trace[k + "_ns"])
                                          for k in ("ready", "released", "started", "completed"))
        if not ready <= -setup <= 0 <= released <= started <= done <= elapsed:
            raise ValueError("inconsistent worker timeline")
        preopened = interval(trace, "preopen", -setup, 0, bool(setup), details)
        details["release_to_start"].append(started)
        previous = started
        for ordinal, req in enumerate(vector(trace["requests"], PER_CLIENT)):
            i = worker * PER_CLIENT + ordinal
            label = labels[i]
            stage = by_phase[label]
            start, exchange, first, valid = (integer(req[key]) for key in
                                            ("start_ns", "exchange_start_ns", "first_response_byte_ns", "validated_ns"))
            if (not previous <= start <= exchange <= first <= valid <= done
                    or valid - start != raw["latency_ns"][i]):
                raise ValueError("inconsistent request timeline")
            if setup and ordinal == 0:
                details["preopen_end_to_exchange"].append(exchange - preopened)
            stage["gap_before_request"].append(start - previous)
            stage["exchange"].append(valid - exchange)
            stage["first_byte"].append(first - exchange)
            dial = label == "reconnect" or (label == "initial" and not setup)
            interval(req, "dial", start, exchange, dial, stage)
            previous = interval(req, "close", valid, done, label == "last", stage)
    return dict(workers={k: distribution(v) for k, v in details.items()},
                requests={name: {k: distribution(v) for k, v in stats.items()}
                          for name, stats in by_phase.items()})


def analyze(raw, mode, trace):
    setup = 0
    if mode:
        if (raw["open"], raw["reconnect"]) != (mode["open"], mode["reconnect"]):
            raise ValueError("client mode mismatch")
        setup = integer(raw["setup_ns"])
        if setup < 0 or (setup > 0) != (mode["open"] == "preopen"):
            raise ValueError("inconsistent setup time")
        if (integer(raw["dial_attempts"]) != CLIENTS * 4 or integer(raw["preopen_errors"])
                or integer(raw.get("close_errors", 0))):
            raise ValueError("unexpected dial or close counts")
    elif any(key in raw for key in ("open", "reconnect", "segments", "setup_ns")):
        raise ValueError("expected the original client")
    shifted = bool(mode and mode["reconnect"] == "shifted")
    if mode:
        for worker, sizes in enumerate(vector(raw["segments"], CLIENTS)):
            if [integer(n) for n in vector(sizes, 4)] != lengths(worker, shifted):
                raise ValueError("observed socket lengths disagree with schedule")
    if (integer(raw["connections"]) != CLIENTS * 4 or raw["errors"] != []
            or trace != ("workers" in raw) or any(k in raw for k in ("blocked_ns", "late_ns", "dial_ns"))):
        raise ValueError("unexpected connection count, errors, pacing or instrumentation")
    elapsed = integer(raw["elapsed_ns"])
    values = vector(raw["latency_ns"], REQUESTS)
    if any(not 0 < integer(t) <= elapsed for t in values):
        raise ValueError("invalid latency")
    # A worker never overlaps its own requests, even when a dial occurs inside one.
    for start in range(0, REQUESTS, PER_CLIENT):
        if sum(values[start:start + PER_CLIENT]) > elapsed:
            raise ValueError("worker latencies exceed the measurement window")
    labels = phases(shifted)
    # Stable sorting breaks ties by the lower flat worker/request index.
    slowest = sorted(range(REQUESTS), key=values.__getitem__, reverse=True)[:(REQUESTS + 99) // 100]
    threshold = values[slowest[-1]]
    groups = {name: [] for name in DENOMINATORS}
    for label, ns in zip(labels, values, strict=True):
        groups[label].append(ns)
    result = {name: distribution(times) for name, times in groups.items()}
    for name, data in result.items():
        if data["count"] != DENOMINATORS[name]:
            raise ValueError("wrong phase size")
        data["tail_count"] = sum(labels[i] == name for i in slowest)
    return dict(phases=result, trace=timings(raw, labels, setup, elapsed) if trace else None,
                p99_ns=threshold, setup_ns=setup, elapsed_with_setup_ns=setup + elapsed,
                dials_before_release=CLIENTS if setup else 0,
                dials_after_release=CLIENTS * (3 if setup else 4)), groups


def above(groups, threshold):
    return {name: dict(count=len(values), above=sum(v > threshold for v in values),
                       equal=sum(v == threshold for v in values))
            for name, values in groups.items()}
