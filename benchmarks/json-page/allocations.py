"""Separate, calibrated Memcheck observations for the fixed JSON page binary."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("page_run", ROOT / "run.py")
page = importlib.util.module_from_spec(spec)
spec.loader.exec_module(page)

COUNTS = (1, 5, 13)
PROFILES = {"page-plain": "p", "page-escaped": "e"}
ARMS = {"borrow": "r", "copy": "c", "nested": "n", "buffer": "b", "fixed": "f",
        "buffer-grow": "B", "fixed-grow": "F"}
COUNTERS = ("allocs", "frees", "bytes_allocated")
ENV = {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
TOOL = ("valgrind", "--tool=memcheck", "--leak-check=no", "--error-exitcode=77")
NUMBER = r"(0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+)"
HEAP = re.compile(rf"==([1-9][0-9]*)== +total heap usage: {NUMBER} allocs, {NUMBER} frees, "
                  rf"{NUMBER} bytes allocated")
CLEAN = re.compile(r"==([1-9][0-9]*)== +ERROR SUMMARY: 0 errors from 0 contexts "
                   r"\(suppressed: [0-9,]+ from [0-9,]+\)")


def arguments(kind, rows, mode, count):
    if (kind, rows) not in page.CELLS or count not in COUNTS or mode not in ARMS:
        raise ValueError("unexpected allocation cell")
    return ("alloc", PROFILES[kind], ARMS[mode], f"{rows:03d}", f"{count:03d}")


def parse_result(args, expected, stdout, stderr):
    receipt = ("ALLOC " + " ".join(args[1:]) + "\n").encode("ascii")
    if stdout != receipt + expected + b"\n":
        raise ValueError("allocation receipt or page bytes differ")
    lines = stderr.decode("utf-8").splitlines()
    heaps = [line for line in lines if "total heap usage:" in line]
    errors = [line for line in lines if "ERROR SUMMARY:" in line]
    if len(heaps) != 1 or len(errors) != 1:
        raise ValueError("missing or ambiguous Memcheck summaries")
    heap = HEAP.fullmatch(heaps[0])
    clean = CLEAN.fullmatch(errors[0])
    if not heap or not clean or heap[1] != clean[1]:
        raise ValueError("inconsistent or failed Memcheck observation")
    totals = {key: int(value.replace(",", "")) for key, value in zip(COUNTERS, heap.groups()[1:])}
    return {"totals": totals, "heap_summary": heaps[0], "error_summary": errors[0]}


def derive(readings):
    """Use integer differences only. Require a common slope over unequal intervals."""
    if tuple(count for count, _ in readings) != COUNTS:
        raise ValueError("missing, reordered or duplicate operation counts")
    for _, totals in readings:
        if set(totals) != set(COUNTERS) or any(type(n) is not int or n < 0 for n in totals.values()):
            raise ValueError("invalid raw counter")
    fixed, rate, intervals = {}, {}, []
    for (low, before), (high, after) in zip(readings, readings[1:]):
        delta = {key: after[key] - before[key] for key in COUNTERS}
        intervals.append({"from": low, "to": high, "delta": delta})
        for key, difference in delta.items():
            value, remainder = divmod(difference, high - low)
            if value < 0 or remainder or rate.get(key, value) != value:
                raise ValueError(f"unresolved or nonlinear {key} slope")
            rate[key] = value
            fixed[key] = before[key] - low * value
            if fixed[key] < 0:
                raise ValueError(f"negative fixed {key} cost")
    return {"fixed": fixed, "per_document": rate, "intervals": intervals}


def calibrate(cell, size):
    if set(cell) != set(ARMS) or type(size) is not int or not 2 <= size <= page.MAX_DOCUMENT_BYTES:
        raise ValueError("incomplete allocation cell")
    derived = {mode: derive(readings) for mode, readings in cell.items()}
    if derived["borrow"]["per_document"] != dict.fromkeys(COUNTERS, 0):
        raise ValueError("borrowed control allocated")
    if derived["copy"]["per_document"] != dict(allocs=1, frees=1, bytes_allocated=size):
        raise ValueError("owned copy calibration missing")
    fixed = derived["borrow"]["fixed"]
    if fixed["allocs"] < 1 or fixed["bytes_allocated"] < size:
        raise ValueError("fixture allocation missing")
    for mode, result in derived.items():
        if result["fixed"] != fixed:
            raise ValueError(f"inconsistent process overhead for {mode}")
        rate = result["per_document"]
        if mode in page.ALL_ARMS and (rate["allocs"] < 1 or rate["allocs"] != rate["frees"]
                                     or rate["bytes_allocated"] < size):
            raise ValueError(f"unresolved owned output for {mode}")
    return derived


def identity(binary):
    sources = page.source_identity()
    for name in ("allocations.py", "test_allocations.py", "ALLOCATIONS.md"):
        sources["harness_sha256"][name] = page.sha256((ROOT / name).read_bytes())
    commit = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"],
                                     text=True, timeout=10).strip()
    version = subprocess.check_output(["valgrind", "--version"], env=ENV, text=True, timeout=10).strip()
    return {**sources, "commit": commit, "binary_sha256": page.binary_hash(binary),
            "valgrind": version, "tool": TOOL, "platform": os.uname().machine,
            "kernel": os.uname().release, "runner_image": os.environ.get("ImageVersion"),
            "workflow_run": os.environ.get("GITHUB_RUN_ID"), "attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
            "rattle": os.environ.get("RATTLE_COMMIT")}


def main():
    if len(sys.argv) != 1 or not __debug__ or sys.platform != "linux" or os.uname().machine != "x86_64":
        raise ValueError("expected the fixed Linux x86-64 allocation job")
    if tuple(ARMS)[2:] != page.ALL_ARMS or len(page.CELLS) != 5:
        raise ValueError("unexpected page plan")
    deadline = time.monotonic() + 1500
    binary = page.BINARY.resolve(strict=True)
    inputs = identity(binary)
    planned = len(page.CELLS) * len(ARMS) * len(COUNTS)
    page.record({"type": "allocation_manifest", **inputs, "cells": page.CELLS, "arms": ARMS,
                 "counts": COUNTS, "planned_processes": planned})
    if page.emit(binary, "verify") != b"VERIFIED\n":
        raise ValueError("bounded page verifier failed")
    observed = 0
    for kind, rows in page.CELLS:
        expected = page.expected_page(kind, rows)
        fields = {"kind": kind, "rows": rows, "encoded_bytes": len(expected),
                  "encoded_sha256": page.sha256(expected)}
        cell = {}
        for mode in ARMS:
            readings = []
            for count in COUNTS:
                args = arguments(kind, rows, mode, count)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("allocation envelope expired")
                child = subprocess.run([*TOOL, binary, *args], env=ENV, cwd=ROOT, capture_output=True,
                                       timeout=min(remaining, 100), check=True)
                result = parse_result(args, expected, child.stdout, child.stderr)
                page.record({"type": "allocation_raw", **fields, "mode": mode, "arguments": args,
                             "operations": count, **result})
                readings.append((count, result["totals"]))
                observed += 1
            cell[mode] = readings
        for mode, result in calibrate(cell, len(expected)).items():
            page.record({"type": "allocation_delta", **fields, "mode": mode, **result})
    if observed != planned or page.BINARY.resolve(strict=True) != binary or identity(binary) != inputs:
        raise ValueError("incomplete observations or changed measurement inputs")
    if time.monotonic() > deadline:
        raise TimeoutError("allocation envelope expired")
    page.record({"type": "allocation_complete", "processes": observed,
                 "binary_sha256": inputs["binary_sha256"]})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        page.record({"type": "allocation_refused", "category": type(error).__name__})
        raise
