"""Run against the isolated backend with more than 100 available sessions."""

import itertools
import resource
import subprocess
import sys


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


print("pool,mode,workload,api,exchanges,resets,hits,client_cpu_us_op,p99_us")
for slots, mode, workload in itertools.product(("1", "100"), ("strict", "scoped"), ("single", "batch", "mixed")):
    baseline = None
    for api in ("direct", "managed"):
        before = cpu()
        result = subprocess.check_output([sys.argv[1], slots, mode, api, workload], text=True, timeout=300)
        cost = cpu() - before
        rows = [list(map(int, row.split())) for row in result.splitlines()]
        assert len(rows) == 1000
        exchanges, resets, hits, elapsed = zip(*rows)
        observed = sum(exchanges), sum(resets), sum(hits)
        if baseline is None:
            baseline = observed
        assert baseline == observed
        print(slots, mode, workload, api, *observed, cost * 1000, sorted(elapsed)[989] / 1000, sep=",")
