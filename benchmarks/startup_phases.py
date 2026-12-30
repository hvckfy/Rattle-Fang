"""Partition one complete keep-alive sample in the Go client's worker order."""

from collections import defaultdict

from run import slowest_percent


PARTS = ("dial", "exchange", "ttfb", "worker_start_late", "blocked", "late", "dispatch_delay", "exchange_residual")


def _distribution(values):
    times = sorted(values)
    return {f"p{p}_ms": times[(len(times) * p - 1) // 100] / 1e6 if times else None for p in (50, 95, 99)}


def _array(row, name, length):
    values = row.get(name) if isinstance(row, dict) else None
    if not isinstance(values, list) or len(values) != length:
        raise ValueError(f"expected {length} entries in {name}")
    return values


def _integer(row, name):
    value = row.get(name) if isinstance(row, dict) else None
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ValueError(f"invalid or missing {name}")
    return value


def _requests(per_client, first, batch):
    # A one-request connection belongs to its opening phase even though it also closes.
    start = 0
    while start < per_client:
        end = min(start + (first if start == 0 else batch), per_client)
        for ordinal in range(start, end):
            if ordinal == start:
                phase = "initial" if ordinal == 0 else "reconnect"
            else:
                phase = "last" if ordinal == end - 1 else "interior"
            yield ordinal, phase, ordinal == end - 1
        start = end


def _trace(row, previous, latency, opens, closes, stats):
    start = _integer(row, "start_ns")
    exchange = _integer(row, "exchange_start_ns")
    first = _integer(row, "first_response_byte_ns")
    validated = _integer(row, "validated_ns")
    if not previous <= start <= exchange <= first <= validated or validated - start != latency:
        raise ValueError("request timeline disagrees with latency or worker order")
    stats["exchange"].append(validated - exchange)
    stats["ttfb"].append(first - exchange)
    if opens:
        begin, end = _integer(row, "dial_start_ns"), _integer(row, "dial_end_ns")
        if not start <= begin <= end <= exchange:
            raise ValueError("invalid dial interval")
        stats["dial"].append(end - begin)
    elif "dial_start_ns" in row or "dial_end_ns" in row:
        raise ValueError("unexpected dial on reuse")
    if closes:
        begin, end = _integer(row, "close_start_ns"), _integer(row, "close_end_ns")
        if not validated <= begin <= end:
            raise ValueError("invalid close interval")
        return end
    if "close_start_ns" in row or "close_end_ns" in row:
        raise ValueError("unexpected close during reuse")
    return validated


def phases(raw, clients, per_client, batch, *, trace, rate, stagger_ms):
    """Keep all requests, including preopened first exchanges and partial final batches."""
    if (any(type(n) is not int or n < 1 for n in (clients, per_client, batch)) or batch < 2
            or type(rate) is not int or rate < 0 or type(stagger_ms) is not int or stagger_ms < 0
            or type(trace) is not bool or (rate and (trace or stagger_ms))):
        raise ValueError("invalid keep-alive settings")
    count = clients * per_client
    elapsed = _integer(raw, "elapsed_ns")
    if elapsed <= 0 or raw.get("errors") != []:
        raise ValueError("incomplete measurement")
    for name in ("latency_ns", "blocked_ns", "late_ns", "dial_ns"):
        if name != "latency_ns" and not rate:
            if name in raw:
                raise ValueError("unexpected scheduled timings")
            continue
        if any(type(t) is not int or not 0 <= t <= elapsed for t in _array(raw, name, count)):
            raise ValueError(f"invalid timing in {name}")
    if trace != ("workers" in raw):
        raise ValueError("trace mode disagrees with worker data")
    workers = _array(raw, "workers", clients) if trace else None
    latencies = raw["latency_ns"]
    tail = set(slowest_percent(latencies))
    groups = {name: defaultdict(list) for name in ("initial", "reconnect", "last", "interior")}
    tail_counts = dict.fromkeys(groups, 0)
    for worker in range(clients):
        previous = 0
        if trace:
            detail = workers[worker]
            requests = _array(detail, "requests", per_client)
            ready, released = _integer(detail, "ready_ns"), _integer(detail, "released_ns")
            started, completed = _integer(detail, "started_ns"), _integer(detail, "completed_ns")
            target = stagger_ms * 1_000_000 * worker // max(1, clients - 1)
            if not ready <= 0 <= released <= started <= completed <= elapsed or started < target:
                raise ValueError("invalid worker timeline")
            groups["initial"]["worker_start_late"].append(started - target)
            previous = started
        # The pinned client is older than the even spread of the current one: its neighbors share a first length.
        first = batch - worker * batch // clients if rate else batch
        for request, name, closes in _requests(per_client, first, batch):
            index = worker * per_client + request
            latency = latencies[index]
            stats = groups[name]
            stats["latency"].append(latency)
            tail_counts[name] += index in tail
            if trace:
                previous = _trace(requests[request], previous, latency, name in ("initial", "reconnect"), closes, stats)
            elif rate:
                due = (request * clients + worker) * 1_000_000_000 // rate
                blocked, late, dial = raw["blocked_ns"][index], raw["late_ns"][index], raw["dial_ns"][index]
                if (due + blocked < previous or due + latency > elapsed or blocked + late + dial > latency
                        or (request == 0 and blocked) or (dial > 0) != (name == "reconnect")):
                    raise ValueError("scheduled timings disagree with connection or worker order")
                stats["blocked"].append(blocked)
                stats["late"].append(late)
                # schedule.await returns before any dial or HTTP write.
                stats["dispatch_delay"].append(blocked + late)
                if name == "reconnect":
                    stats["dial"].append(dial)
                # Includes setup outside the exchange. The rate client has no first-byte trace.
                stats["exchange_residual"].append(latency - blocked - late - dial)
                previous = due + latency
        if trace and previous > completed:
            raise ValueError("worker completed before final close")
    if _integer(raw, "connections") != clients + len(groups["reconnect"]["latency"]):
        raise ValueError("unexpected number of connections")

    result = {}
    for name, stats in groups.items():
        result[name] = dict(count=len(stats["latency"]), tail_count=tail_counts[name], **_distribution(stats["latency"]))
        for part in PARTS:
            values = stats[part]
            result[name][part] = dict(count=len(values), **_distribution(values)) if values else None
    return result
