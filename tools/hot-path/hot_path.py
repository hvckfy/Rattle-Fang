#!/usr/bin/env python3
"""Measure the code, instructions and stack that one ordinary keep-alive request uses, and check them against a budget."""
import argparse
import json
import re
import socket
import statistics
import subprocess
import sys
from pathlib import Path

# A Python error exits with 1, so a result over the budget has its own status.
OVER_BUDGET = 3
# Another version has other definitions, so its numbers are neither checked nor compared.
VERSION = 2
LOW, HIGH, PER_CONNECTION, REPETITIONS = 500, 2500, 100, 3
WORKLOADS = {"plaintext": b"Hello, World!", "json": b'{"message":"Hello, World!"}'}
METRICS = {"code_lines": "64-byte code lines", "instructions": "Instructions", "stack_bytes": "Deepest stack, bytes"}
FUNCTION_FIELDS = ("frame", "size", "call_sites")
# Something that happens in at least every second request belongs to the ordinary path. Rarer work, such as the
# periodic sweep of connections, depends on time, and the emulation is slow enough to distort it.
PER_REQUEST = 0.5
LINE_BITS = 6
RETURN_ADDRESS = 8
# Compilers reserve the frame before the first call. The limit keeps the scan inside the prologue.
PROLOGUE = 40
ROWS = 15


def request(connection, name):
    connection.sendall(b"GET /%s HTTP/1.1\r\nHost: localhost\r\n\r\n" % name.encode())
    data = b""
    while not (b"\r\n\r\n" in data and data.endswith(WORKLOADS[name])):
        part = connection.recv(4096)
        if not part:
            raise RuntimeError(f"connection closed after {data!r}")
        data += part
    if not data.startswith(b"HTTP/1.1 200 "):
        raise RuntimeError(f"unexpected response {data!r}")


def emulate(server, loader, name, requests, output):
    """Serve `requests` under Callgrind and write its counts to `output`."""
    command = ["valgrind", "--tool=callgrind", "--dump-instr=yes", f"--callgrind-out-file={output}",
               str(loader), str(server), "fang_server"]
    log = output.with_suffix(".log")
    with log.open("wb") as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
        try:
            ready = process.stdout.readline().split()
            if len(ready) != 2 or ready[0] != b"READY":
                raise RuntimeError(f"the server did not start: {ready!r}\n{log.read_text(errors='replace')}")
            for start in range(0, requests, PER_CONNECTION):
                with socket.create_connection(("127.0.0.1", int(ready[1])), timeout=60) as connection:
                    for _ in range(min(PER_CONNECTION, requests - start)):
                        request(connection, name)
            process.stdin.close()
            if process.wait(timeout=120) != 0:
                raise RuntimeError(f"the server failed\n{log.read_text(errors='replace')}")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def parse_counts(text):
    """Executions per (function, address), and calls per (caller, callee)."""
    names, addresses, edges = {}, {}, {}
    function = callee = None
    position, is_call = [0, 0], False

    def name(field):
        match = re.fullmatch(r"\((\d+)\)(?: (.+))?", field)
        if match is None:
            raise ValueError(f"unexpected function name {field!r}")
        if match.group(2):
            # A recursive function has a suffix for each level.
            names[match.group(1)] = re.sub(r"'\d+$", "", match.group(2))
        return names[match.group(1)]

    lines = text.splitlines()
    if "positions: instr line" not in lines or "events: Ir" not in lines:
        raise ValueError("not a Callgrind profile with instruction addresses")
    for line in lines:
        if line.startswith("fn="):
            function = name(line[3:])
        elif line.startswith("cfn="):
            callee = name(line[4:])
        elif line.startswith("calls="):
            key = function, callee
            edges[key] = edges.get(key, 0) + int(line[6:].split()[0])
            is_call = True
        elif line and line[0] in "0123456789+-*":
            fields = line.split()
            for index in range(2):
                field = fields[index]
                if field[0] in "+-":
                    position[index] += int(field[0] + "1") * int(field[1:], 0)
                elif field != "*":
                    position[index] = int(field, 0)
            # The line after `calls=` has the cost of the callee.
            if not is_call and len(fields) > 2:
                key = function, position[0]
                addresses[key] = addresses.get(key, 0) + int(fields[2])
            is_call = False
    if not addresses or not edges:
        raise ValueError("the Callgrind profile is empty")
    return addresses, edges


def parse_code(text):
    """Stack bytes including the return address, code bytes, and call sites per function, from `disassemble`.

    The code bytes end after the last listed instruction, so they include the padding before the next function."""
    frames, sizes, sites = {}, {}, {}
    current, count, first = None, 0, 0
    in_prologue = False
    for line in text.splitlines():
        header = re.match(r"([0-9a-f]+) <(.+)>:$", line)
        if header:
            current, count, in_prologue = header.group(2), 0, True
            first = int(header.group(1), 16)
            frames[current], sizes[current] = RETURN_ADDRESS, 0
            continue
        code = re.match(r"\s*([0-9a-f]+):\t([0-9a-f ]+)\t(\S+)\s*(.*)", line)
        if current is None or code is None:
            continue
        count += 1
        sizes[current] = int(code.group(1), 16) + len(code.group(2).split()) - first
        operation, operands = code.group(3), code.group(4)
        if operation.startswith("call"):
            in_prologue = False
            target = re.search(r"<([^>+]+)>", operands)
            if target:
                sites[target.group(1)] = sites.get(target.group(1), 0) + 1
        if not in_prologue or count > PROLOGUE:
            continue
        reserved = (re.fullmatch(r"\$(0x[0-9a-f]+),\s*%rsp", operands) if operation in ("sub", "subq")
                    else re.fullmatch(r"-(0x[0-9a-f]+)\(%rsp\),\s*%rsp", operands) if operation in ("lea", "leaq") else None)
        if reserved:
            frames[current] += int(reserved.group(1), 16)
        elif operation in ("push", "pushq"):
            frames[current] += 8
    if not any(sizes.values()):
        raise ValueError("no code in the disassembly")
    return frames, sizes, sites


def reachable(start, callees):
    """`start` and every function that it calls, directly or not."""
    found, pending = {start}, [start]
    while pending:
        new = callees[pending.pop()] - found
        found |= new
        pending.extend(new)
    return found


def deepest(functions, edges, frames):
    """The call path with the most stack, as groups of functions. `edges` connect only `functions`.

    Functions that can call each other form one group, and a group counts the frame of each member once. The result is
    therefore never less than a path that enters each function once, and equal to it if every group is one function.
    The work is one walk of the graph for each function."""
    callees = {function: set() for function in functions}
    for caller, callee in edges:
        callees[caller].add(callee)
    reach = {function: reachable(function, callees) for function in functions}
    known = {}
    # A function reaches more than any callee outside its group, so each callee is known before its callers.
    for function in sorted(functions, key=lambda one: (len(reach[one]), one)):
        if function in known:
            continue
        group = tuple(sorted(other for other in reach[function] if function in reach[other]))
        outside = set().union(*(callees[member] for member in group)).difference(group)
        size, path = max((known[callee] for callee in outside), default=(0, ()))
        size += sum(frames.get(member, RETURN_ADDRESS) for member in group)
        known.update(dict.fromkeys(group, (size, (group, *path))))
    return max(known.values())


def select(calls, often):
    """The ordinary functions, and the calls between them that the stack estimate follows.

    A function is ordinary when all its callers together call it at least `often` times, or when it is on either side of
    one call that is that frequent. The estimate follows each such call. If only the sum of the callers makes a function
    ordinary, the estimate follows the calls from all of them that are ordinary."""
    edges = {edge for edge, count in calls.items() if count >= often}
    totals = {}
    for (caller, callee), count in calls.items():
        # A function that calls itself has no additional caller.
        if caller != callee:
            totals[callee] = totals.get(callee, 0) + count
    shared = ({callee for callee, count in totals.items() if count >= often}
              - {callee for caller, callee in edges if caller != callee})
    functions = {function for edge in edges for function in edge} | shared
    edges |= {(caller, callee) for (caller, callee), count in calls.items()
              if count > 0 and callee in shared and caller in functions}
    return functions, edges


def ordinary(low, high, requests, frames):
    """Reduce two profiles to what each of the additional `requests` uses."""
    def growth(before, after):
        return {key: count - before.get(key, 0) for key, count in after.items()}

    addresses = growth(low[0], high[0])
    often = PER_REQUEST * requests
    functions, edges = select(growth(low[1], high[1]), often)
    if not functions:
        raise ValueError("no function runs for every request")
    lines = {}
    for (function, address), count in addresses.items():
        if function in functions and count >= often:
            lines.setdefault(function, set()).add(address >> LINE_BITS)
    stack, path = deepest(functions, edges, frames)
    return {
        "code_lines": len(set().union(*lines.values())),
        "instructions": round(sum(count for (function, _), count in addresses.items() if function in functions) / requests),
        "stack_bytes": stack,
        "path": [list(group) for group in path],
        "functions": {function: len(found) for function, found in lines.items()},
    }


def combine(repetitions):
    """The median of each metric, with the details of the repetition that has it. The first one wins a tie."""
    chosen = {}
    for metric in METRICS:
        values = [one[metric] for one in repetitions]
        chosen[metric] = values.index(statistics.median_low(values))
    return {
        **{metric: repetitions[index][metric] for metric, index in chosen.items()},
        "path": repetitions[chosen["stack_bytes"]]["path"],
        "functions": repetitions[chosen["code_lines"]]["functions"],
        "chosen": chosen,
        "repetitions": [{metric: one[metric] for metric in METRICS} for one in repetitions],
    }


def disassemble(server):
    # An instruction has at most 15 bytes, so each one stays on its own line.
    return subprocess.check_output(["objdump", "-d", "--insn-width=15", str(server)], text=True, errors="replace")


def measure(server, loader, output):
    output.mkdir(parents=True, exist_ok=True)
    frames, sizes, sites = parse_code(disassemble(server))
    result = {"version": VERSION, "workloads": {}, "functions": {}}
    for name in WORKLOADS:
        repetitions = []
        for repetition in range(REPETITIONS):
            profiles = []
            for requests in (LOW, HIGH):
                profile = output / f"{name}-{requests}-{repetition}.callgrind"
                emulate(server, loader, name, requests, profile)
                profiles.append(parse_counts(profile.read_text(errors="replace")))
            repetitions.append(ordinary(*profiles, HIGH - LOW, frames))
        workload = result["workloads"][name] = combine(repetitions)
        for function in {*workload["functions"], *(member for group in workload["path"] for member in group)}:
            result["functions"][function] = {"frame": frames.get(function, RETURN_ADDRESS),
                                             "size": sizes.get(function, 0), "call_sites": sites.get(function, 0)}
    return result


def well_formed(workload, functions):
    """Whether a workload has every value that the report reads."""
    used = {*workload["functions"], *(member for group in workload["path"] for member in group)}
    counts = [*workload["functions"].values(), *(functions[function][field] for function in used for field in FUNCTION_FIELDS)]
    return (all(type(workload[metric]) is int and workload[metric] > 0 for metric in METRICS)
            and all(type(count) is int and count >= 0 for count in counts)
            and bool(workload["functions"]) and bool(workload["path"]))


def load(path):
    """Read a result. One with another version or form is refused, because its numbers can have another meaning."""
    result = json.loads(path.read_text())
    version = result.get("version") if isinstance(result, dict) else None
    if type(version) is not int or version != VERSION:
        raise ValueError(f"{path.name} has version {version!r}, but this tool supports only version {VERSION}")
    try:
        complete = (set(result["workloads"]) == set(WORKLOADS)
                    and all(well_formed(workload, result["functions"]) for workload in result["workloads"].values()))
    except (AttributeError, KeyError, TypeError):
        complete = False
    if not complete:
        raise ValueError(f"{path.name} does not have the form of version {VERSION}")
    return result


def plain(function):
    """Without the instance hash of a generic function, which changes with unrelated code."""
    return re.sub(r"#[0-9a-f]+", "", function)


def by_name(result, name):
    """Per plain function name: code lines, code bytes, frame and call sites. Instances of one generic function add up."""
    totals = {}
    for function, lines in result["workloads"][name]["functions"].items():
        code = result["functions"][function]
        entry = totals.setdefault(plain(function), [0, 0, 0, 0])
        entry[0] += lines
        entry[1] += code["size"]
        entry[2] = max(entry[2], code["frame"])
        entry[3] += code["call_sites"]
    return totals


def exceeded(result, budget):
    if set(budget) != set(WORKLOADS) or any(set(limits) != set(METRICS) for limits in budget.values()):
        raise ValueError("the budget must name every workload and metric, and no other")
    if any(type(limit) is not int or limit <= 0 for limits in budget.values() for limit in limits.values()):
        raise ValueError("a budget is a positive integer")
    return [(name, metric) for name in WORKLOADS for metric in METRICS
            if result["workloads"][name][metric] > budget[name][metric]]


def details(result, name, previous, revision):
    """The functions and the deepest stack of one workload."""
    used = result["workloads"][name]["code_lines"] * (1 << LINE_BITS) / 1024
    lines = ["", f"The code lines of one {name} request cover {used:.1f} KiB. A common first-level instruction cache "
             "holds 32 KiB. This does not count cache misses."]
    columns = ["| Function | Code lines used | Code bytes | Frame bytes | Call sites |", "| --- | ---: | ---: | ---: | ---: |"]
    after = by_name(result, name)
    if previous:
        lines += ["", f"### What changed since `{revision}` on `master`, {name}", "", *columns]
        before = by_name(previous, name)
        changed = [function for function in {*before, *after} if before.get(function) != after.get(function)]
        changed.sort(key=lambda function: (-abs(after.get(function, [0])[0] - before.get(function, [0])[0]), function))
        for function in changed[:ROWS]:
            old, new = before.get(function), after.get(function)
            cells = [f"{a:,} → {b:,}" if a != b else f"{b:,}" for a, b in zip(old or [0] * 4, new or [0] * 4)]
            note = "" if old and new else " (new on this path)" if new else " (gone from this path)"
            lines.append(f"| `{function}`{note} | " + " | ".join(cells) + " |")
        if not changed:
            lines.append("| None | | | | |")
        lines += ["", "A function that is gone from this path can be inlined, renamed or no longer called. "
                  "Only the disassembly of the build shows which."]
    else:
        lines += ["", f"### Largest functions, {name}", "", "No comparison with an earlier result is available.", "", *columns]
        for function, cells in sorted(after.items(), key=lambda item: (-item[1][0], item[0]))[:ROWS]:
            lines.append(f"| `{function}` | " + " | ".join(f"{cell:,}" for cell in cells) + " |")
    path = result["workloads"][name]["path"]
    groups = [" + ".join(f"`{plain(member)}` {result['functions'][member]['frame']:,}" for member in group) for group in path]
    lines += ["", f"Deepest stack, {name}: " + " → ".join(groups)]
    if any(len(group) > 1 for group in path):
        lines += ["", "Functions joined by `+` can call each other. The estimate counts each of them once."]
    return lines


def report(result, budget, previous=None, revision=None):
    over = exceeded(result, budget)
    lines = ["## Ordinary request path: " + ("over budget" if over else "within budget"), "",
             "| Workload | Metric | " + ("`master` | " if previous else "") + "This revision | Budget |",
             "| --- | --- | " + ("---: | " if previous else "") + "---: | ---: |"]
    for name in WORKLOADS:
        for metric, title in METRICS.items():
            value = result["workloads"][name][metric]
            before = f"{previous['workloads'][name][metric]:,} | " if previous else ""
            mark = "**" if (name, metric) in over else ""
            lines.append(f"| {name} | {title} | {before}{mark}{value:,}{mark} | {budget[name][metric]:,} |")
    # Each workload over its budget needs its own details. Otherwise the first one is enough.
    failed = {name for name, _ in over}
    for name in [name for name in WORKLOADS if name in failed] or list(WORKLOADS)[:1]:
        lines += details(result, name, previous, revision)
    if over:
        lines += ["", "**What to do.** Follow [the ordinary request path](https://github.com/hvckfy/Rattle-Fang/blob/master/docs/"
                  "CODE_STYLE.md#the-ordinary-request-path). Do not raise the budget only to make this check pass."]
    return "\n".join(lines) + "\n", over


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measuring = commands.add_parser("measure")
    measuring.add_argument("server", type=Path)
    measuring.add_argument("loader", type=Path)
    measuring.add_argument("output", type=Path)
    checking = commands.add_parser("check")
    checking.add_argument("result", type=Path)
    checking.add_argument("budget", type=Path)
    checking.add_argument("--previous", type=Path)
    checking.add_argument("--revision")
    options = parser.parse_args()
    if options.command == "measure":
        result = measure(options.server.resolve(), options.loader.resolve(), options.output)
        (options.output / "result.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
        return 0
    result, previous = load(options.result), None
    if options.previous:
        try:
            previous = load(options.previous)
        except (OSError, ValueError) as error:
            print(f"The earlier result is not comparable: {error}.\n")
    text, over = report(result, json.loads(options.budget.read_text()), previous, options.revision)
    print(text)
    return OVER_BUDGET if over else 0


if __name__ == "__main__":
    sys.exit(main())
