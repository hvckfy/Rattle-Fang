"""Render paired medians and ranges from a complete three-arm run."""
from collections import defaultdict
import json
from statistics import median
import sys


def delta(values, target):
    if any(v is None or v <= 0 for v in values + target):
        return "—"
    changes = [100 * (y / x - 1) for x, y in zip(values, target, strict=True)]
    return f"{median(changes):+.1f}% ({min(changes):+.1f}…{max(changes):+.1f})"


def report(path, rounds):
    data = defaultdict(dict)
    with open(path) as stream:
        for line in stream:
            row = json.loads(line)
            key = row["case"], row["size"], row["mode"]
            index = row.get("pair", 0)
            if index in data[key]:
                raise ValueError("duplicate observation")
            data[key][index] = row
    if not data or any(set(group) != set(range(rounds)) for group in data.values()):
        raise ValueError("incomplete observations")
    timing = rounds > 1
    fields = (["ops_per_s", "p99_ns", "cpu_ns_per_op", "peak_rss_kib"] if timing else
              ["allocations_per_op", "allocated_bytes_per_op"])
    columns = ("ops/s | P99 µs | CPU µs/op | peak KiB" if timing else "allocations/op | bytes/op")
    for reference, title in [("master", "PR fast vs master"), ("base", "PR fast vs PR control")]:
        print(f"\n### {title}\n")
        if timing:
            print("Median paired change (min…max), higher ops/s and lower costs are better.\n")
        print("| Case | Size | " + columns + " |")
        print("|---|---|" + "---|" * len(fields))
        for case, size in sorted({key[:2] for key in data}):
            cells = []
            for field in fields:
                left, right = [[data[case, size, arm][i][field] for i in range(rounds)]
                               for arm in (reference, "fast")]
                scale = 1000 if field.endswith(("_ns", "_ns_per_op")) else 1
                if None in left + right:
                    cells.append("—")
                else:
                    cells.append(f"{median(left)/scale:,.2f} → {median(right)/scale:,.2f} "
                                 f"**{delta(left, right)}**")
            print(f"| {case} | {size} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    report(sys.argv[1], int(sys.argv[2]))
