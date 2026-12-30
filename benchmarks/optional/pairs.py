"""Measure both arms on one runner, retaining operation-level timings."""
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile


def child(args):
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(args, stdout=output) as proc:
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            if proc.returncode:
                raise RuntimeError(f"child exited with {proc.returncode}")
        output.seek(0)
        rows = [list(map(int, line.split())) for line in output]
    return rows, dict(cpu_us=1e6 * (usage.ru_utime + usage.ru_stime),
                      peak_rss_kib=usage.ru_maxrss)


def postgres(exe, arm, case):
    pool, policy, work = case
    rows, sample = child([exe, pool, policy, arm, work])
    assert len(rows) == 1000 and all(len(row) == 4 for row in rows)
    exchanges, resets, hits, times = zip(*rows)
    assert min(times) > 0
    sample.update(exchanges=sum(exchanges), resets=sum(resets), hits=sum(hits),
                  latency_ns=times, p99_us=sorted(times)[989] / 1000,
                  completed=len(times), ops_s=len(times)*1e9/sum(times))
    return sample


def workers(exe, arm, case):
    clients, load = case
    rows, sample = child([exe, arm, clients, load])
    elapsed, refused, contended = rows.pop(0)
    waits = [value for value, in rows]
    assert waits and len(waits) + refused == 256 * int(clients)
    assert load == "saturated" or refused == 0
    sample.update(completed=len(waits), rejected=refused, contended=contended, wait_ns=waits,
                  ops_s=len(waits)*1e9/elapsed, elapsed_ns=elapsed,
                  p99_us=sorted(waits)[math.ceil(.99*len(waits))-1]/1000)
    return sample


def secrets(exe, arm, case):
    count = 1000000
    rows, sample = child([exe, arm, str(count)])
    (elapsed, checksum), = rows
    n = count % 251
    assert checksum == count//251 * 125 * 251 + n*(n-1)//2
    sample.update(completed=count, elapsed_ns=elapsed, ops_s=count*1e9/elapsed)
    return sample


def allocations(exe, arm):
    # Subtract process startup with the same argument count and binary.
    totals = []
    for count in (11000, 21000):
        result = subprocess.run(["valgrind", "--tool=memcheck", "--leak-check=no",
                                 "--error-exitcode=77", exe, arm, str(count)],
                                text=True, capture_output=True, timeout=100, check=True)
        m = re.search(r"total heap usage: ([\d,]+) allocs, [\d,]+ frees, ([\d,]+) bytes allocated",
                      result.stderr)
        if not m:
            raise RuntimeError("no allocator observation")
        totals.append([int(s.replace(",", "")) for s in m.groups()])
    calls, size = [(y-x)/10000 for x, y in zip(*totals)]
    return dict(arm=arm, totals=totals, calls_per_op=calls, bytes_per_op=size)


def main(name, exe):
    table = {
        "postgres": (postgres, ["direct", "managed"], itertools.product(
            ["1", "100"], ["strict", "scoped"], ["single", "batch", "mixed"])),
        "workers": (workers, ["local", "executor"], itertools.product(
            ["1", "4", "16"], ["steady", "saturated"])),
        "secrets": (secrets, ["local", "owned"], [("96",)]),
    }
    run, arms, cases = table[name]
    cases = list(cases)
    for pair in range(6):
        order = arms if pair % 2 == 0 else arms[::-1]
        for case in cases if pair % 2 == 0 else cases[::-1]:
            matched = []
            for arm in order:
                row = run(exe, arm, case)
                row.update(arm=arm, pair=pair, case=case, cpu_us_op=row["cpu_us"]/row["completed"])
                print(json.dumps(row), flush=True)
                if name == "postgres":
                    matched.append(tuple(row[k] for k in ("exchanges", "resets", "hits")))
            if matched and matched[0] != matched[1]:
                raise RuntimeError(f"protocol mismatch {case} {matched}")
    if name == "secrets":
        readings = [allocations(exe, arm) for arm in arms]
        if readings[1]["calls_per_op"] < 1:
            raise RuntimeError("owned buffer calibration missing")
        print(json.dumps(dict(allocations=readings)))
    print(json.dumps(dict(complete=True, rows=len(cases)*12)))


if __name__ == "__main__":
    main(*sys.argv[1:])
