#!/usr/bin/env python3
"""Version 2 of the ordinary request path measurement: a diagnostic without a budget, from the profiles of version 1."""
import argparse
import hashlib
import json
import re
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from fractions import Fraction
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
UNKNOWN = {"frame": None, "size": None, "call_sites": None}
INSTRUCTION = re.compile(r"^\s*([0-9a-f]+):\t([0-9a-f ]+)\t(\S.*)$")
# A function that aligned its stack loads the earlier pointer back.
RESTORE = re.compile(r"movq?\s+(?:0x[0-9a-f]+)?\(%rsp\),\s*%rsp")
PROFILES = tuple(f"{name}-{count}-{index}.callgrind"
                 for name in hot_path.WORKLOADS for count in (hot_path.LOW, hot_path.HIGH)
                 for index in range(hot_path.REPETITIONS))


def adjustment(text):
    """Bytes reserved (positive) or released (negative), or None for unknown stack changes."""
    operation, operands = (*text.split(None, 1), "")[:2]
    operation = operation.removesuffix("q")
    if operation == "push":
        return 8
    if operation in ("(bad)", ".byte", "enter", "leave") or operation.startswith("push"):
        return None
    operands = operands.partition("#")[0].strip()
    # Writes to part of the stack pointer also change it. Exchanges write both operands.
    if re.search(r"(?:^|,\s*)%(?:esp|sp|spl)$", operands):
        return None
    if operation.startswith(("xchg", "xadd")) and re.match(r"%(?:rsp|esp|sp|spl),", operands):
        return None
    written = re.fullmatch(r"(?:(.*),)?\s*%rsp", operands)
    # A function compares the stack pointer with the limit in %r15. Another comparison can end a loop that reserves.
    if not written or operation == "cmp" and written[1] == "%r15":
        return 0
    source = written[1] or ""
    if operation == "lea" and (offset := re.fullmatch(r"(-?)0x([0-9a-f]+)\(%rsp\)", source)):
        return int(offset[2], 16) if offset[1] else -int(offset[2], 16)
    if constant := re.fullmatch(r"\$0x([0-9a-f]+)", source):
        value = int(constant[1], 16)
        value -= (value >> 63) << 64
        if operation in ("add", "sub"):
            return value if operation == "sub" else -value
        # An alignment to a power of two moves a pointer that is a multiple of 8 by at most the rest.
        if operation == "and" and value <= -8 and -value & (-value - 1) == 0:
            return -value - 8
    return None


def parse_code(text, observed=None):
    """Keep local definitions separate. Resolve a repeated name only with unambiguous instruction PCs."""
    observed = observed or {}
    listing, sizes, uncertain = [], {}, set()
    frames, fixed, aligned = {}, {}, set()
    definitions, matches = defaultdict(list), defaultdict(set)
    direct = Counter()
    current = None
    for line in text.splitlines():
        if header := re.fullmatch(r"([0-9a-f]+) <(.+)>:", line):
            current = header[2]
            first = int(header[1], 16)
            if first in sizes:
                raise ValueError(f"duplicate disassembly address {first:x}")
            definitions[current].append(first)
            sizes[first] = 0
            frames[first], fixed[first] = hot_path.RETURN_ADDRESS, 0
            prologue = hot_path.PROLOGUE
            in_use = 0
            # The V1 parser keys its output by symbol name. Give it unique local keys.
            # Leave call operands as printed so its static call counts still use the real names.
            listing.append(f"{first:x} <{first:x}>:")
        elif current is not None and (re.match(r"\s*[0-9a-f]+:", line) or line.strip() == "..."):
            code = INSTRUCTION.fullmatch(line)
            octets = code[2].split() if code else []
            if not (1 <= len(octets) <= 15 and all(len(byte) == 2 for byte in octets)
                    and int(code[1], 16) == first + sizes[first]):
                raise ValueError(f"incomplete instruction bytes for {current}")
            pc = first + sizes[first]
            if pc in observed.get(current, ()):
                matches[first].add(pc)
            sizes[first] += len(octets)
            if target := re.fullmatch(r"call\w*\s+([0-9a-f]+)\s+<([^>+]+)>", code[3]):
                direct[target[2], int(target[1], 16)] += 1
            listing.append(f"{code[1]}:\t{code[3]}")
            if code[3].startswith("call"):
                prologue = 0
            change = adjustment(code[3])
            if change is None and first in aligned and RESTORE.fullmatch(code[3]):
                change = 0
            reserved = None if change is None else max(0, change)
            ran = current not in observed or pc in observed[current]
            # Do not mistake a second allocation in the same straight-line fragment for reuse.
            # Out-of-line blocks after unconditional transfers can have independent frames.
            if code[3].startswith(("jmp", "ret")):
                in_use = 0
            elif ran and change is not None and not code[3].startswith("push"):
                in_use = max(0, in_use + change)
            if reserved is None:
                if ran:
                    uncertain.add(first)
            elif prologue:
                frames[first] += reserved
                if not code[3].startswith("push"):
                    fixed[first] += reserved
                if code[3].startswith("and") and reserved:
                    aligned.add(first)
            # Later code can release the frame and reserve it again. A larger reservation has no estimate if it ran.
            # Data after a function can look like a `push`, so a late one is no evidence.
            elif ran and in_use > fixed[first]:
                uncertain.add(first)
            prologue = max(0, prologue - 1)
    if not any(sizes.values()):
        raise ValueError("no instruction bytes in the disassembly")
    last = 0
    for start in sorted(sizes):
        if start < last:
            raise ValueError(f"overlapping disassembly at {start:x}")
        last = start + sizes[start]
    _, _, sites = hot_path.parse_code("\n".join(listing))
    result = {}
    for name, starts in definitions.items():
        first, calls = starts[0], sites.get(name, 0)
        if len(starts) > 1:
            if any(not sizes[start] for start in starts):
                raise ValueError(f"incomplete repeated disassembly for {name}")
            # Profiles aggregate by name. Never attribute all calls to the last definition.
            pcs = observed.get(name)
            found = [start for start in starts if pcs and matches[start] == pcs]
            if len(found) != 1 or sum(direct[name, start] for start in starts) != calls:
                # The addresses still show which definitions ran, and the stack needs only their largest frame.
                ran = [start for start in starts if matches[start]]
                known = pcs and pcs == set().union(*(matches[start] for start in ran)) and uncertain.isdisjoint(ran)
                result[name] = {**UNKNOWN, "frame": max(frames[start] for start in ran) if known else None}
                continue
            first = found[0]
            calls = direct[name, first]
        result[name] = ({"frame": None if first in uncertain else frames[first],
                         "size": sizes[first], "call_sites": calls} if sizes[first] else UNKNOWN)
    return result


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
    if not functions or not all(callee in functions for _, callee in calls):
        raise ValueError("empty or incomplete call graph")
    if any(size is None for size in frames.values()):
        return None, []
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
    numerator = sum(kept["growth"] for kept in functions.values())
    return {
        "functions": functions, "other_growth": one["other_growth"], "calls": calls, "path": path,
        "code_lines": len({line for kept in functions.values() for line in kept["lines"]}),
        "instructions": round(Fraction(numerator, REQUESTS)),
        "other_instructions": round(Fraction(one["other_growth"], REQUESTS)),
        "stack_bytes": stack,
    }


def choose(repetitions):
    """The index of the repetition with the median of each metric. The first one wins a tie."""
    # All the instruction counts have exactly REQUESTS as their denominator.
    # Only the display fields above are rounded. A missing stack estimate has no median.
    def numerator(one, metric):
        if metric == "instructions":
            return sum(function["growth"] for function in one["functions"].values())
        return one["other_growth" if metric == "other_instructions" else metric]

    chosen = {}
    for metric in METRICS:
        values = [numerator(one, metric) for one in repetitions]
        chosen[metric] = None if None in values else values.index(statistics.median_low(values))
    return chosen


def build(details, code, inputs):
    """The record keeps a fixed inventory of SHA-256 digests, never the raw inputs."""
    if (set(inputs) != {"elf", "disassembly", *PROFILES}
            or not all(re.fullmatch("[0-9a-f]{64}", digest) for digest in inputs.values())):
        raise ValueError("invalid input digest inventory")
    used = {function for repetitions in details.values() for one in repetitions for function in one["functions"]}
    code = {function: code.get(function, UNKNOWN) for function in used}
    workloads = {}
    for name, repetitions in details.items():
        repetitions = [summarize(one, code) for one in repetitions]
        workloads[name] = {"repetitions": repetitions, "chosen": choose(repetitions)}
    record = {"version": VERSION, "requests": REQUESTS, "workloads": workloads, "functions": code, "inputs": inputs}
    return {**record, "sha256": hashlib.sha256(canonical(record).encode()).hexdigest()}


def measure(server, profiles):
    """Hash the exact input bytes used by this invocation before decoding them."""
    def elf():
        with server.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()

    inputs = {"elf": elf()}
    observed = defaultdict(set)

    def decode(name, data):
        inputs[name] = hashlib.sha256(data).hexdigest()
        return data.decode(errors="replace")

    def counts(name, requests, repetition):
        key = f"{name}-{requests}-{repetition}.callgrind"
        profile = hot_path.parse_counts(decode(key, (profiles / key).read_bytes()))
        for function, pc in profile[0]:
            observed[function].add(pc)
        return profile

    # Do not let objdump abbreviate runs of zeroes inside a symbol.
    data = subprocess.check_output(["objdump", "-d", "-z", "--insn-width=15", str(server)])
    if elf() != inputs["elf"]:
        raise ValueError("the server changed during disassembly")
    listing = decode("disassembly", data)
    details = {name: [detail(counts(name, hot_path.LOW, repetition), counts(name, hot_path.HIGH, repetition))
                      for repetition in range(hot_path.REPETITIONS)] for name in hot_path.WORKLOADS}
    return build(details, parse_code(listing, observed), inputs)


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
            and all(set(code) == set(UNKNOWN)
                    and (code["frame"] is None or whole([code["frame"]], hot_path.RETURN_ADDRESS))
                    and (code["size"] is code["call_sites"] is None or whole([code["size"]], 1) and whole([code["call_sites"]], 0))
                    for code in record["functions"].values())
            and canonical(build(details, record["functions"], record["inputs"])) == canonical(record))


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
    index = workload["chosen"][metric]
    return None if index is None else workload["repetitions"][index]


def by_name(record, name):
    """Per plain function name: code lines, code bytes, frame and call sites, as in version 1."""
    totals = {}
    for name_key, kept in chosen(record, name, "code_lines")["functions"].items():
        code = record["functions"][name_key]
        entry = totals.setdefault(hot_path.plain(name_key), [0, 0, 0, 0])
        entry[0] += len(kept["lines"])
        for index, key in enumerate(("size", "frame", "call_sites"), 1):
            if entry[index] is None or code[key] is None:
                entry[index] = None
            elif key == "frame":
                entry[index] = max(entry[index], code[key])
            else:
                entry[index] += code[key]
    return totals


def display(value):
    return "n/a" if value is None else f"{value:,}"


def table(after, before):
    """The functions that changed, or the largest ones if there is no earlier record."""
    old = after if before is None else before
    empty = [0] * 4
    rows = [function for function in {*old, *after} if before is None or old.get(function) != after.get(function)]
    rows.sort(key=lambda function: (-abs(after.get(function, empty)[0] - (before or {}).get(function, empty)[0]), function))
    lines = ["| Function | Code lines used | Code bytes | Frame bytes | Call sites |", "| --- | ---: | ---: | ---: | ---: |"]
    for function in rows[:hot_path.ROWS]:
        note = " (new on this path)" if function not in old else " (gone from this path)" if function not in after else ""
        cells = [f"{display(a)} → {display(b)}" if a != b else display(b) for a, b in zip(old.get(function, empty), after.get(function, empty))]
        lines.append(f"| `{function}`{note} | " + " | ".join(cells) + " |")
    return lines if rows else [*lines, "| None | | | | |"]


def stack(record, name):
    groups = []
    selected = chosen(record, name, "stack_bytes")
    if selected is None:
        used = {function for one in record["workloads"][name]["repetitions"] for function in one["functions"]}
        missing = sorted(hot_path.plain(function) for function in used if record["functions"][function]["frame"] is None)
        shown = ", ".join(f"`{function}`" for function in missing[:hot_path.ROWS])
        return f"Stack estimate, {name}: n/a (no frame evidence for {len(missing)} of {len(used)} functions: {shown})"
    for group in selected["path"]:
        members = " + ".join(f"`{hot_path.plain(member)}` {record['functions'][member]['frame']:,}" for member in group)
        groups.append(members if len(group) == 1 else f"({members}: conservative estimate, not a simple path)")
    return f"Stack estimate, {name}: " + " → ".join(groups)


def report(record, previous=None, revision=None):
    def value(source, name, metric):
        selected = chosen(source, name, metric)
        return display(None if selected is None else selected[metric])

    lines = ["## Ordinary request path: version 2 diagnostic", "",
             "This diagnostic has no budget and does not decide the check. Do not compare its values with version 1.", "",
             f"Record SHA-256 {record['sha256']}", "",
             f"Server ELF SHA-256 {record['inputs']['elf']}", "",
             "Code lines and stack are proxies. Independent instruction medians need not add up.", "",
             "| Workload | Metric | " + ("`master` | " if previous else "") + "This revision |",
             "| --- | --- | " + ("---: | " if previous else "") + "---: |"]
    for name in hot_path.WORKLOADS:
        for metric, title in METRICS.items():
            before = f"{value(previous, name, metric)} | " if previous else ""
            lines.append(f"| {name} | {title} | {before}{value(record, name, metric)} |")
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
    reporting.add_argument("--server", type=Path, help="recompute from this server and the adjacent original profiles")
    reporting.add_argument("--previous", type=Path)
    reporting.add_argument("--revision")
    options = parser.parse_args()
    if options.command == "measure":
        record = measure(options.server.resolve(), options.profiles)
        (options.profiles / "diagnostic.json").write_text(canonical(record) + "\n")
        return
    record, previous = load(options.record), None
    if options.server and canonical(record) != canonical(measure(options.server.resolve(), options.record.parent)):
        raise ValueError("diagnostic does not match the same-run inputs")
    if options.previous:
        try:
            previous = load(options.previous)
        except (OSError, ValueError) as error:
            print(f"The earlier record is not comparable: {error}.\n")
    print(report(record, previous, options.revision))


if __name__ == "__main__":
    main()
