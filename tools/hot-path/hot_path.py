#!/usr/bin/env python3
"""Measure the code, instructions and stack that one ordinary keep-alive request uses, and check them against a budget."""
import argparse
import json
import re
import select
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path

# A Python error exits with 1, so a result over the budget has its own status.
OVER_BUDGET = 3
# Results of another version are not comparable.
VERSION = 1
LOW, HIGH, PER_CONNECTION, REPETITIONS = 500, 2500, 100, 3
WORKLOADS = {"plaintext": b"Hello, World!", "json": b'{"message":"Hello, World!"}'}
METRICS = {"code_lines": "64-byte code lines", "instructions": "Instructions", "stack_bytes": "Deepest stack, bytes"}
# Something that happens in at least every second request belongs to the ordinary path. Rarer work, such as the
# periodic sweep of connections, depends on time, and the emulation is slow enough to distort it.
PER_REQUEST = 0.5
LINE_BITS = 6
RETURN_ADDRESS = 8
# Compilers reserve the frame before the first call. The limit keeps the scan inside the prologue.
PROLOGUE = 40
ROWS = 15
STARTUP_TIMEOUT = 60
MAX_READY_BYTES = 128
LOG_TAIL_BYTES = 4096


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


def ready_port(process):
    """Wait for one complete line from the emulated server's stdout pipe."""
    deadline = time.monotonic() + STARTUP_TIMEOUT
    record = b""
    while len(record) < MAX_READY_BYTES:
        if process.poll() is not None:
            raise RuntimeError(f"server exited before readiness: {process.returncode}")
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
            raise RuntimeError("server readiness timed out")
        # A readable pipe may hold only a prefix. Never block waiting for LF.
        piece = process.stdout.read1(MAX_READY_BYTES - len(record))
        if not piece:
            raise RuntimeError("server closed stdout before readiness")
        record += piece
        line, newline, _ = record.partition(b"\n")
        if not newline:
            continue
        match = re.fullmatch(rb"[ \t]*READY[ \t]+([0-9]+)[ \t]*\r?", line)
        port = int(match[1]) if match else 0
        if not 1 <= port <= 65535:
            raise RuntimeError(f"invalid server readiness record: {line!r}")
        if process.poll() is not None:
            raise RuntimeError(f"server exited before readiness: {process.returncode}")
        if time.monotonic() >= deadline:
            raise RuntimeError("server readiness timed out")
        return port
    raise RuntimeError("server readiness record exceeds byte limit")


def log_tail(log):
    """Read the end of the Callgrind log without moving the child's file offset."""
    try:
        with log.open("rb") as stream:
            start = max(0, stream.seek(0, 2) - LOG_TAIL_BYTES)
            stream.seek(start)
            data = stream.read(LOG_TAIL_BYTES)
        return ("[log truncated]\n" if start else "") + data.decode(errors="replace")
    except OSError:
        return "[log unavailable]"


def emulate(server, loader, name, requests, output):
    """Serve `requests` under Callgrind and write its counts to `output`."""
    command = ["valgrind", "--tool=callgrind", "--dump-instr=yes", f"--callgrind-out-file={output}",
               str(loader), str(server), "fang_server"]
    log = output.with_suffix(".log")
    with log.open("wb") as errors, subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors) as process:
        try:
            port = ready_port(process)
            for start in range(0, requests, PER_CONNECTION):
                with socket.create_connection(("127.0.0.1", port), timeout=60) as connection:
                    for _ in range(min(PER_CONNECTION, requests - start)):
                        request(connection, name)
            process.stdin.close()
            if process.wait(timeout=120) != 0:
                raise RuntimeError("the server failed")
        except RuntimeError as error:
            error.add_note(log_tail(log))
            raise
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
    """Stack bytes including the return address, code bytes, and call sites per function, from `objdump -d`."""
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
        code = re.match(r"\s*([0-9a-f]+):\s+(\S+)\s*(.*)", line)
        if current is None or code is None:
            continue
        count += 1
        sizes[current] = int(code.group(1), 16) - first
        operation, operands = code.group(2), code.group(3)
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
    if not frames:
        raise ValueError("no function in the disassembly")
    return frames, sizes, sites


def deepest(edges, frames):
    """The call path with the most stack. Recursion counts once."""
    callees, known = {}, {}
    for caller, callee in edges:
        callees.setdefault(caller, set()).add(callee)

    def below(function, above):
        if function in above:
            return 0, ()
        if function not in known:
            size, path = max((below(callee, above + (function,)) for callee in callees.get(function, ())), default=(0, ()))
            known[function] = size + frames.get(function, RETURN_ADDRESS), (function,) + path
        return known[function]

    return max(below(function, ()) for function in callees)


def ordinary(low, high, requests, frames):
    """Reduce two profiles to what each of the additional `requests` uses."""
    def rates(before, after):
        return {key: (count - before.get(key, 0)) / requests for key, count in after.items()}

    addresses = rates(low[0], high[0])
    edges = [edge for edge, count in rates(low[1], high[1]).items() if count >= PER_REQUEST]
    if not edges:
        raise ValueError("no function runs for every request")
    functions = {function for edge in edges for function in edge}
    lines = {}
    for (function, address), count in addresses.items():
        if function in functions and count >= PER_REQUEST:
            lines.setdefault(function, set()).add(address >> LINE_BITS)
    stack, path = deepest(edges, frames)
    return {
        "code_lines": len(set().union(*lines.values())),
        "instructions": round(sum(count for (function, _), count in addresses.items() if function in functions)),
        "stack_bytes": stack,
        "path": list(path),
        "functions": {function: len(found) for function, found in lines.items()},
    }


def measure(server, loader, output):
    output.mkdir(parents=True, exist_ok=True)
    disassembly = subprocess.check_output(["objdump", "-d", "--no-show-raw-insn", str(server)], text=True, errors="replace")
    frames, sizes, sites = parse_code(disassembly)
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
        middle = dict(sorted(repetitions, key=lambda one: one["code_lines"])[REPETITIONS // 2])
        for metric in METRICS:
            middle[metric] = statistics.median(one[metric] for one in repetitions)
        middle["repetitions"] = [{metric: one[metric] for metric in METRICS} for one in repetitions]
        result["workloads"][name] = middle
        for function in {*middle["functions"], *middle["path"]}:
            result["functions"][function] = {"frame": frames.get(function, RETURN_ADDRESS),
                                             "size": sizes.get(function, 0), "call_sites": sites.get(function, 0)}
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


def report(result, budget, previous=None, revision=None):
    over = exceeded(result, budget)
    lines = ["## Ordinary request path: " + ("over budget" if over else "within budget"), "",
             "| Workload | Metric | " + ("`master` | " if previous else "") + "This revision | Budget |",
             "| --- | --- | " + ("---: | " if previous else "") + "---: | ---: |"]
    for name in WORKLOADS:
        for metric, title in METRICS.items():
            value = result["workloads"][name][metric]
            before = f"{previous['workloads'][name][metric]:,.0f} | " if previous else ""
            mark = "**" if (name, metric) in over else ""
            lines.append(f"| {name} | {title} | {before}{mark}{value:,.0f}{mark} | {budget[name][metric]:,} |")
    name = next(iter(WORKLOADS))
    used = result["workloads"][name]["code_lines"] * (1 << LINE_BITS) / 1024
    lines += ["", f"One {name} request runs {used:.1f} KiB of code. A common first-level instruction cache holds 32 KiB."]
    after = by_name(result, name)
    if previous:
        lines += ["", f"### What changed since `{revision}` on `master`, {name}", "",
                  "| Function | Code lines used | Code bytes | Frame bytes | Call sites |", "| --- | ---: | ---: | ---: | ---: |"]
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
        lines += ["", "A function that is gone may now be part of its caller, because the compiler inlined it."]
    else:
        lines += ["", f"### Largest functions, {name}", "",
                  "| Function | Code lines used | Code bytes | Frame bytes | Call sites |", "| --- | ---: | ---: | ---: | ---: |"]
        for function, cells in sorted(after.items(), key=lambda item: (-item[1][0], item[0]))[:ROWS]:
            lines.append(f"| `{function}` | " + " | ".join(f"{cell:,}" for cell in cells) + " |")
    path = [f"`{plain(function)}` {result['functions'][function]['frame']:,}" for function in result["workloads"][name]["path"]]
    lines += ["", f"Deepest stack, {name}: " + " → ".join(path)]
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
    previous = json.loads(options.previous.read_text()) if options.previous else None
    if previous is not None and previous.get("version") != VERSION:
        print("The earlier result has another version, so this report has no comparison.\n")
        previous = None
    text, over = report(json.loads(options.result.read_text()), json.loads(options.budget.read_text()), previous, options.revision)
    print(text)
    return OVER_BUDGET if over else 0


if __name__ == "__main__":
    sys.exit(main())
