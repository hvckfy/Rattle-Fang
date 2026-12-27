#!/usr/bin/env python3
"""Version 2 of the ordinary request path measurement: a diagnostic without a budget, from the profiles of version 1."""
import argparse
import json
import re
import statistics
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hot_path

VERSION = 2
REQUESTS = hot_path.HIGH - hot_path.LOW
OFTEN = hot_path.PER_REQUEST * REQUESTS
METRICS = {"code_lines": "64-byte code lines", "instructions": "Instructions, ordinary functions",
           "other_instructions": "Instructions, all other functions", "stack_bytes": "Stack estimate, bytes"}
# The stack estimate walks the graph once for each function, so these limits bound its work.
MAX_FUNCTIONS, MAX_CALLS = 2_000, 20_000
UNKNOWN = {"frame": hot_path.RETURN_ADDRESS, "size": 0, "call_sites": 0}
INSTRUCTION = re.compile(r"^(\s*[0-9a-f]+:\t)([0-9a-f ]+)\t", re.MULTILINE)


def parse_code(text):
    """Frame, size and call sites per function, from `objdump -d --insn-width=15`.

    The size ends after the last listed instruction, so it includes padding or data before the next function."""
    frames, offsets, sites = hot_path.parse_code(INSTRUCTION.sub(r"\1", text))
    last, current = {}, None
    for line in text.splitlines():
        if header := re.match(r"[0-9a-f]+ <(.+)>:$", line):
            current = header.group(1)
        elif code := INSTRUCTION.match(line):
            last[current] = len(code.group(2).split())
    if not last:
        raise ValueError("no instruction bytes in the disassembly")
    return {function: {"frame": frames[function], "size": offsets[function] + last.get(function, 0),
                       "call_sites": sites.get(function, 0)} for function in frames}


def growth(low, high):
    """The signed difference for every key of either profile."""
    return {key: high.get(key, 0) - low.get(key, 0) for key in {*low, *high}}


def select(calls):
    """The ordinary functions, and the calls between them that support the stack estimate.

    A call is frequent if it grows by at least `OFTEN`. A function is ordinary if it is on either side of a frequent
    call, or if the signed growth of the calls from all other functions adds up to `OFTEN`. The supporting calls are the
    frequent ones. A function that no other function calls frequently is supported by every call that grows and comes
    from an ordinary function."""
    frequent = {call for call, count in calls.items() if count >= OFTEN}
    totals = {}
    for (caller, callee), count in calls.items():
        if caller != callee:
            totals[callee] = totals.get(callee, 0) + count
    shared = ({callee for callee, total in totals.items() if total >= OFTEN}
              - {callee for caller, callee in frequent if caller != callee})
    functions = {function for call in frequent for function in call} | shared
    return functions, frequent | {(caller, callee) for (caller, callee), count in calls.items()
                                  if count > 0 and callee in shared and caller in functions}


def reachable(start, callees):
    """`start` and every function that it calls, directly or not."""
    found, pending = {start}, [start]
    while pending:
        new = callees[pending.pop()] - found
        found |= new
        pending.extend(new)
    return found


def deepest(functions, calls, frames):
    """The largest sum of frames along the supporting calls, and its groups of functions.

    Functions that can call each other form one group, and a group counts the frame of each member once. Such a sum is a
    conservative estimate and not the length of a simple path: it is never less than a path that enters each function
    once, but there can be no path with that sum."""
    if len(functions) > MAX_FUNCTIONS or len(calls) > MAX_CALLS:
        raise ValueError(f"the graph has more than {MAX_FUNCTIONS} functions or {MAX_CALLS} calls")
    callees = {function: set() for function in functions}
    for caller, callee in calls:
        callees[caller].add(callee)
    reach = {function: reachable(function, callees) for function in functions}
    known = {}
    # A function reaches more than any callee outside its group, so each callee is known before its callers.
    for function in sorted(functions, key=lambda one: (len(reach[one]), one)):
        if function in known:
            continue
        group = sorted(other for other in reach[function] if function in reach[other])
        outside = set().union(*(callees[member] for member in group)).difference(group)
        size, path = max((known[callee] for callee in outside), default=(0, []))
        known.update(dict.fromkeys(group, (size + sum(frames[member] for member in group), [group, *path])))
    return max(known.values())


def detail(low, high):
    """What the additional requests of one repetition add: everything that its metrics are computed from."""
    functions, calls = select(growth(low[1], high[1]))
    if not functions:
        raise ValueError("no function runs for every request")
    kept, other = {function: {"lines": set(), "growth": 0} for function in functions}, 0
    for (function, address), count in growth(low[0], high[0]).items():
        if function not in functions:
            other += count
            continue
        kept[function]["growth"] += count
        if count >= OFTEN:
            kept[function]["lines"].add(address >> hot_path.LINE_BITS)
    return {"functions": kept, "other_growth": other, "calls": calls}


def summarize(one, code):
    """A repetition with its details in a fixed order and the metrics that follow from them."""
    functions = {function: {"lines": sorted(set(kept["lines"])), "growth": kept["growth"]}
                 for function, kept in one["functions"].items()}
    calls = sorted({(caller, callee) for caller, callee in one["calls"]})
    stack, path = deepest(set(functions), calls, {function: code[function]["frame"] for function in functions})
    return {
        "functions": functions, "other_growth": one["other_growth"], "calls": calls, "path": path,
        "code_lines": len({line for kept in functions.values() for line in kept["lines"]}),
        "instructions": round(sum(kept["growth"] for kept in functions.values()) / REQUESTS),
        "other_instructions": round(one["other_growth"] / REQUESTS),
        "stack_bytes": stack,
    }


def choose(repetitions):
    """The index of the repetition with the median of each metric. The first one wins a tie."""
    values = {metric: [one[metric] for one in repetitions] for metric in METRICS}
    return {metric: found.index(statistics.median_low(found)) for metric, found in values.items()}


def build(details, code):
    """The complete record. Everything except the details and the code of the functions is computed here."""
    used = {function for repetitions in details.values() for one in repetitions for function in one["functions"]}
    code = {function: code.get(function, UNKNOWN) for function in used}
    workloads = {}
    for name, repetitions in details.items():
        repetitions = [summarize(one, code) for one in repetitions]
        workloads[name] = {"repetitions": repetitions, "chosen": choose(repetitions)}
    return {"version": VERSION, "requests": REQUESTS, "workloads": workloads, "functions": code}


def measure(server, profiles):
    """Read the profiles that `hot_path.py measure` wrote for the same server."""
    def counts(name, requests, repetition):
        return hot_path.parse_counts((profiles / f"{name}-{requests}-{repetition}.callgrind").read_text(errors="replace"))

    # An instruction has at most 15 bytes, so each one stays on its own line.
    text = subprocess.check_output(["objdump", "-d", "--insn-width=15", str(server)], text=True, errors="replace")
    details = {name: [detail(counts(name, hot_path.LOW, repetition), counts(name, hot_path.HIGH, repetition))
                      for repetition in range(hot_path.REPETITIONS)] for name in hot_path.WORKLOADS}
    return build(details, parse_code(text))


def canonical(record):
    return json.dumps(record, sort_keys=True)


def consistent(record):
    """Whether the numbers are integers and the record is exactly what its own details give."""
    def whole(numbers, low=float("-inf")):
        return all(type(number) is int and number >= low for number in numbers)

    details = {name: workload["repetitions"] for name, workload in record["workloads"].items()}
    repetitions = [one for found in details.values() for one in found]
    kept = [function for one in repetitions for function in one["functions"].values()]
    return (set(details) == set(hot_path.WORKLOADS)
            and all(len(found) == hot_path.REPETITIONS for found in details.values())
            and whole(one["other_growth"] for one in repetitions)
            and all(whole([function["growth"]]) and whole(function["lines"], 0) for function in kept)
            and all(set(code) == set(UNKNOWN) and whole(code.values(), 0) and code["frame"] >= hot_path.RETURN_ADDRESS
                    for code in record["functions"].values())
            and canonical(build(details, record["functions"])) == canonical(record))


def load(path):
    """Read a record. Another version, a missing part or a value that does not follow from the details is refused."""
    record = json.loads(path.read_text())
    version = record.get("version") if isinstance(record, dict) else None
    if type(version) is not int or version != VERSION:
        raise ValueError(f"{path.name} has version {version!r}, and only version {VERSION} is supported")
    try:
        valid = consistent(record)
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError(f"{path.name} does not have the form of version {VERSION}") from error
    if not valid:
        raise ValueError(f"{path.name} is not consistent")
    return record


def chosen(record, name, metric):
    """The repetition that gives this metric."""
    workload = record["workloads"][name]
    return workload["repetitions"][workload["chosen"][metric]]


def by_name(record, name):
    """Per plain function name: code lines, code bytes, frame and call sites, as in version 1."""
    lines = {function: len(kept["lines"]) for function, kept in chosen(record, name, "code_lines")["functions"].items()}
    return hot_path.by_name({"workloads": {name: {"functions": lines}}, "functions": record["functions"]}, name)


def table(after, before):
    """The functions that changed, or the largest ones if there is no earlier record."""
    old = after if before is None else before
    empty = [0] * 4
    rows = [function for function in {*old, *after} if before is None or old.get(function) != after.get(function)]
    rows.sort(key=lambda function: (-abs(after.get(function, empty)[0] - (before or {}).get(function, empty)[0]), function))
    lines = ["| Function | Code lines used | Code bytes | Frame bytes | Call sites |", "| --- | ---: | ---: | ---: | ---: |"]
    for function in rows[:hot_path.ROWS]:
        note = " (new on this path)" if function not in old else " (gone from this path)" if function not in after else ""
        cells = [f"{a:,} → {b:,}" if a != b else f"{b:,}" for a, b in zip(old.get(function, empty), after.get(function, empty))]
        lines.append(f"| `{function}`{note} | " + " | ".join(cells) + " |")
    return lines if rows else [*lines, "| None | | | | |"]


def stack(record, name):
    groups = []
    for group in chosen(record, name, "stack_bytes")["path"]:
        members = " + ".join(f"`{hot_path.plain(member)}` {record['functions'][member]['frame']:,}" for member in group)
        groups.append(members if len(group) == 1 else f"({members}: conservative estimate, not a simple path)")
    return f"Stack estimate, {name}: " + " → ".join(groups)


def report(record, previous=None, revision=None):
    lines = ["## Ordinary request path: version 2 diagnostic", "",
             "This diagnostic has no budget and does not decide the check. Do not compare its values with version 1.", "",
             "| Workload | Metric | " + ("`master` | " if previous else "") + "This revision |",
             "| --- | --- | " + ("---: | " if previous else "") + "---: |"]
    for name in hot_path.WORKLOADS:
        for metric, title in METRICS.items():
            before = f"{chosen(previous, name, metric)[metric]:,} | " if previous else ""
            lines.append(f"| {name} | {title} | {before}{chosen(record, name, metric)[metric]:,} |")
    if not previous:
        lines += ["", "No comparison with an earlier version 2 record is available."]
    for name in hot_path.WORKLOADS:
        title = f"What changed since `{revision}` on `master`" if previous else "Largest functions"
        lines += ["", f"### {title}, {name}", "", *table(by_name(record, name), by_name(previous, name) if previous else None),
                  "", stack(record, name)]
    if previous:
        lines += ["", "A function that is gone from this path can be inlined, renamed or no longer called. "
                  "Only the disassembly of the build shows which."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measuring = commands.add_parser("measure")
    measuring.add_argument("server", type=Path)
    measuring.add_argument("profiles", type=Path)
    reporting = commands.add_parser("report")
    reporting.add_argument("record", type=Path)
    reporting.add_argument("--previous", type=Path)
    reporting.add_argument("--revision")
    options = parser.parse_args()
    if options.command == "measure":
        record = measure(options.server.resolve(), options.profiles)
        (options.profiles / "diagnostic.json").write_text(canonical(record) + "\n")
        return
    record, previous = load(options.record), None
    if options.previous:
        try:
            previous = load(options.previous)
        except (OSError, ValueError) as error:
            print(f"The earlier record is not comparable: {error}.\n")
    print(report(record, previous, options.revision))


if __name__ == "__main__":
    main()
