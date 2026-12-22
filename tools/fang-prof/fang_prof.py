#!/usr/bin/env python3
"""Optional bounded Linux process profiler for Fang. Standard library only."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import tempfile
import time

MAX_PROC_BYTES = 8 * 1024 * 1024
MAX_PERF_BYTES = 32 * 1024 * 1024
MAX_THREADS = 4096
MAX_SAMPLES = 301
MAX_SYMBOLS = 30
ROLLUP = ("Rss", "Pss", "Pss_Anon", "Pss_File", "Pss_Shmem", "Anonymous",
          "Shared_Clean", "Shared_Dirty", "Private_Clean", "Private_Dirty", "Swap")
STATUS = ("VmRSS", "VmHWM", "RssAnon", "RssFile", "RssShmem")
EVENTS = ("task-clock", "context-switches", "cycles", "instructions")
MAP_HEADER = re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+\S+\s+\S+\s+\S+\s+\d+\s*(.*)$")


def measured(value):
    return {"status": "measured", "value": value}


def unavailable(reason):
    return {"status": "unavailable", "reason": reason, "value": None}


def bounded_text(path, limit=MAX_PROC_BYTES):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file exceeds collection bound")
    return data.decode("utf-8", errors="replace")


def stat_fields(text):
    # comm can contain spaces and closing parentheses.
    fields = text.rsplit(")", 1)[1].split()
    if len(fields) < 20:
        raise ValueError("short stat")
    return {"state": fields[0], "user_ticks": int(fields[11]), "system_ticks": int(fields[12]),
            "start_ticks": int(fields[19]), "threads": int(fields[17])}


def numeric_fields(text, names, kbytes=False):
    found = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if not sep or key not in names:
            continue
        tokens = value.split()
        if len(tokens) != (2 if kbytes else 1):
            raise ValueError("unexpected procfs field")
        if kbytes and tokens[1] != "kB":
            raise ValueError("unexpected procfs memory unit")
        count = int(tokens[0])
        if count < 0:
            raise ValueError("negative procfs field")
        found[key] = count * (1024 if kbytes else 1)
    return {key: measured(found[key]) if key in found else unavailable("not reported")
            for key in names}


def category(path):
    if not path or path.startswith("[anon:") or path in ("[heap]", "[stack]") or path.startswith("[stack:"):
        return "anonymous"
    if path.startswith("[anon_shmem:") or path.startswith("/dev/shm/") or path.startswith("/memfd:"):
        return "shared_memory"
    if path.startswith("["):
        return "special"
    return "file_or_device"


def mapping_summary(text):
    groups = {key: {"count": 0, "virtual_bytes": 0} for key in
              ("anonymous", "shared_memory", "special", "file_or_device")}
    for line in text.splitlines():
        match = MAP_HEADER.match(line)
        if not match:
            raise ValueError("unexpected maps line")
        begin, end, name = match.groups()
        size = int(end, 16) - int(begin, 16)
        if size <= 0:
            raise ValueError("invalid mapping")
        entry = groups[category(name)]
        entry["count"] += 1
        entry["virtual_bytes"] += size
    return groups


def thread_snapshot(directory):
    threads = {}
    skipped = 0
    for path in (directory / "task").iterdir():
        if not path.name.isascii() or not path.name.isdigit():
            continue
        if len(threads) + skipped >= MAX_THREADS:
            raise ValueError("thread count exceeds collection bound")
        try:
            before = stat_fields(bounded_text(path / "stat", 65536))["start_ticks"]
            fields = numeric_fields(bounded_text(path / "status", 65536),
                                    ("voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"))
            after = stat_fields(bounded_text(path / "stat", 65536))["start_ticks"]
        except (OSError, ValueError, IndexError):
            skipped += 1
            continue
        if before != after or any(item["status"] != "measured" for item in fields.values()):
            skipped += 1
            continue
        threads[(path.name, before)] = tuple(item["value"] for item in fields.values())
    return threads, skipped


def read_optional(function):
    try:
        return measured(function())
    except (OSError, ValueError, IndexError):
        return unavailable("procfs unreadable, malformed or collection bound reached")


def snapshot(pid, start_ticks, proc=Path("/proc")):
    directory = proc / str(pid)
    before = stat_fields(bounded_text(directory / "stat", 65536))
    if before["start_ticks"] != start_ticks:
        raise ValueError("process identity changed")
    memory = read_optional(lambda: numeric_fields(bounded_text(directory / "status", 65536), STATUS, True))
    rollup = read_optional(lambda: numeric_fields(bounded_text(directory / "smaps_rollup"), ROLLUP, True))
    maps = read_optional(lambda: mapping_summary(bounded_text(directory / "maps")))
    try:
        threads = thread_snapshot(directory)
    except (OSError, ValueError):
        threads = None
    after = stat_fields(bounded_text(directory / "stat", 65536))
    if after["start_ticks"] != start_ticks:
        raise ValueError("process identity changed")
    data = {"monotonic_ns": time.monotonic_ns(), "user_ticks": after["user_ticks"],
            "system_ticks": after["system_ticks"], "threads": after["threads"],
            "status_memory_bytes": memory, "smaps_rollup_bytes": rollup,
            "virtual_mappings": maps}
    return data, threads


def switch_delta(before, after):
    if before is None or after is None:
        return unavailable("thread status unavailable")
    left, skipped_left = before
    right, skipped_right = after
    common = left.keys() & right.keys()
    if not common:
        return unavailable("no surviving observed threads")
    differences = [(right[key][0] - left[key][0], right[key][1] - left[key][1]) for key in common]
    if any(v < 0 or i < 0 for v, i in differences):
        return unavailable("context switch counter decreased")
    result = {"scope": "threads observed surviving both snapshots; transient threads may be absent",
              "voluntary": sum(v for v, _ in differences),
              "involuntary": sum(i for _, i in differences),
              "observed_surviving_threads": len(common),
              "new_observed_threads": len(right.keys() - left.keys()),
              "retired_observed_threads": len(left.keys() - right.keys()),
              "unreadable_thread_snapshots": skipped_left + skipped_right}
    if skipped_left or skipped_right or left.keys() != right.keys():
        return {"status": "partial", "reason": "surviving threads only; thread churn may omit switches",
                "value": result}
    return measured(result)


def cpu_delta(before, after, ticks):
    user = after["user_ticks"] - before["user_ticks"]
    system = after["system_ticks"] - before["system_ticks"]
    seconds = (after["monotonic_ns"] - before["monotonic_ns"]) / 1e9
    if user < 0 or system < 0 or seconds <= 0:
        return unavailable("counter decreased or invalid elapsed time")
    return measured({"user_seconds": user / ticks, "system_seconds": system / ticks,
                     "elapsed_seconds": seconds, "cpu_percent_of_one_core": (user + system) / ticks / seconds * 100,
                     "tick_seconds": 1 / ticks})


def parse_stat(text):
    counters = {event: unavailable("not reported") for event in EVENTS}
    for line in text.splitlines():
        fields = line.split(";")
        if len(fields) < 3 or fields[2].strip() not in counters:
            continue
        event = fields[2].strip()
        try:
            count = float(fields[0].strip())
            running = float(fields[4].strip().rstrip("%")) if len(fields) > 4 and fields[4].strip() else None
            if not math.isfinite(count) or count < 0 or (running is not None and not math.isfinite(running)):
                raise ValueError("negative counter")
            counters[event] = measured({"count": count, "unit": fields[1].strip() or "events",
                                        "running_percent": running})
        except ValueError:
            counters[event] = unavailable("counter unsupported or not counted")
    return counters


def stat_report(text):
    counters = parse_stat(text)
    count = sum(item["status"] == "measured" for item in counters.values())
    if not count:
        return unavailable("no perf counters measured")
    if count < len(counters):
        return {"status": "partial", "reason": "some perf counters unavailable", "value": counters}
    return measured(counters)


def parse_symbols(text):
    symbols = []
    for line in text.splitlines():
        fields = line.strip().split(";", 1)
        if len(fields) != 2 or not fields[0].endswith("%"):
            continue
        try:
            share = float(fields[0][:-1].strip())
        except ValueError:
            continue
        if not 0 <= share <= 100:
            continue
        # Flat symbol only. Strip path-like values; never include command lines or DSOs.
        name = fields[1].strip()
        if re.fullmatch(r"[a-zA-Z0-9_.$:+~<>\-\[\] ?@(),*&=]+", name):
            symbols.append({"symbol": name[:240], "sample_percent": share})
        else:
            symbols.append({"symbol": "[unresolved]", "sample_percent": share})
        if len(symbols) == MAX_SYMBOLS:
            break
    return symbols


def set_perf_limits():
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_PERF_BYTES, MAX_PERF_BYTES))


def identity_matches(pid, expected_start_ticks, proc=Path("/proc")):
    try:
        current = stat_fields(bounded_text(proc / str(pid) / "stat", 65536))
        return current["start_ticks"] == expected_start_ticks and current["state"] not in ("Z", "X", "x")
    except (OSError, ValueError, IndexError):
        return False


PERF_IDENTITY = "perf target ended, identity changed or procfs became unreadable"


class Perf:
    def __init__(self, mode, pid, duration, directory, expected_start_ticks, proc=Path("/proc")):
        self.mode = mode
        self.pid = pid
        self.expected_start_ticks = expected_start_ticks
        self.proc = proc
        self.process = None
        self.reason = None
        self.directory = directory
        self.output = directory / "perf-output"
        self.data = directory / "perf.data"
        if mode == "none":
            self.reason = "not requested"
            return
        if shutil.which("perf") is None:
            self.reason = "perf executable not installed"
            return
        command = (["perf", "stat", "--no-big-num", "-x", ";", "-e", ",".join(EVENTS),
                    "-p", str(pid), "--no-inherit", "--", "sleep", str(duration)] if mode == "stat" else
                   ["perf", "record", "-e", "cpu-clock", "-F", "49", "-p", str(pid),
                    "--no-inherit", "-o", str(self.data), "--", "sleep", str(duration)])
        try:
            with self.output.open("wb") as stream:
                # The PID alone is not stable. Refuse to attach if identity no
                # longer matches the original procfs snapshot.
                if not self.same_target():
                    self.reason = PERF_IDENTITY
                    return
                self.process = subprocess.Popen(command, stdout=stream, stderr=stream,
                                                env={**os.environ, "LC_ALL": "C"},
                                                preexec_fn=set_perf_limits)
        except (OSError, subprocess.SubprocessError, ValueError):
            self.reason = "perf could not be started or bounded"

    def same_target(self):
        return identity_matches(self.pid, self.expected_start_ticks, self.proc)

    def finish(self, identity_lost=False):
        if self.process is None:
            return unavailable(self.reason)
        try:
            code = self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            return unavailable("perf timed out")
        except (OSError, subprocess.SubprocessError):
            return unavailable("perf completion unavailable")
        # Recheck after collection and before reading any perf output. Even
        # completed perf data is discarded if the target cannot be identified.
        if identity_lost or not self.same_target():
            return unavailable(PERF_IDENTITY)
        if code != 0:
            try:
                message = bounded_text(self.output).lower()
                if "permission" in message or "access to performance" in message or "perf_event_paranoid" in message:
                    return unavailable("perf denied by kernel or runner permissions; no permissions changed")
                if "not supported" in message or "unknown event" in message:
                    return unavailable("requested perf event or recording mode unsupported")
            except (OSError, ValueError):
                pass
            return unavailable("perf failed; no permissions changed")
        try:
            if self.mode == "stat":
                result = stat_report(bounded_text(self.output))
                return result if self.same_target() else unavailable(PERF_IDENTITY)
            report_path = self.directory / "perf-report"
            with report_path.open("wb") as stream:
                result = subprocess.run(["perf", "report", "--stdio", "--no-children",
                                         "--sort", "symbol", "--field-separator", ";",
                                         "--percent-limit", "1", "-i", str(self.data)],
                                        stdout=stream, stderr=subprocess.DEVNULL, timeout=5,
                                        env={**os.environ, "LC_ALL": "C"}, preexec_fn=set_perf_limits)
            if not self.same_target():
                return unavailable(PERF_IDENTITY)
            if result.returncode:
                return unavailable("perf report failed")
            symbols = parse_symbols(bounded_text(report_path))
            if not self.same_target():
                return unavailable(PERF_IDENTITY)
            return measured({"event": "cpu-clock", "frequency_hz": 49, "symbols": symbols}) if symbols else unavailable("no resolved flat samples")
        except (OSError, ValueError, subprocess.SubprocessError):
            return unavailable("perf output unreadable, execution failed or collection bound reached")


def profile(pid, duration, interval, perf_mode, proc=Path("/proc")):
    first_stat = stat_fields(bounded_text(proc / str(pid) / "stat", 65536))
    ticks = os.sysconf("SC_CLK_TCK")
    first, first_threads = snapshot(pid, first_stat["start_ticks"], proc)
    rows = [first]
    last_threads = first_threads
    with tempfile.TemporaryDirectory(prefix="fang-prof-") as temporary:
        perf = Perf(perf_mode, pid, duration, Path(temporary), first_stat["start_ticks"], proc)
        start = time.monotonic()
        ended = None
        for index in range(1, MAX_SAMPLES):
            deadline = min(start + index * interval, start + duration)
            time.sleep(max(0, deadline - time.monotonic()))
            try:
                row, last_threads = snapshot(pid, first_stat["start_ticks"], proc)
            except (OSError, ValueError, IndexError):
                ended = "process ended, identity changed or procfs became unreadable"
                break
            rows.append(row)
            if deadline >= start + duration or time.monotonic() >= start + duration:
                break
        result = perf.finish(identity_lost=ended is not None)
    return {"schema_version": 1, "scope": "one Linux process, no descendants", "pid": pid,
            "process_start_ticks": first_stat["start_ticks"], "requested_seconds": duration,
            "requested_interval_seconds": interval, "samples": rows, "status": "partial" if ended else "complete",
            "reason": ended, "cpu": cpu_delta(rows[0], rows[-1], ticks) if len(rows) > 1 else unavailable("only one sample"),
            "context_switches": switch_delta(first_threads, last_threads) if len(rows) > 1 else unavailable("only one sample"),
            "perf": {"mode": perf_mode, "result": result,
                     "call_stacks": unavailable("not captured; unwind and inlining fidelity not established")},
            "limits": {"samples": MAX_SAMPLES, "threads": MAX_THREADS, "proc_file_bytes": MAX_PROC_BYTES,
                       "perf_file_bytes": MAX_PERF_BYTES, "symbols": MAX_SYMBOLS}}


def summary(report):
    def value(entry, unit=""):
        if entry["value"] is None:
            return f"unavailable ({entry['reason']})"
        return f"{entry['value']}{unit}"

    lines = ["# Fang process profile", "",
             f"Process {report['pid']} | {report['status']} | {len(report['samples'])} snapshots",
             "", "## CPU and context switches", ""]
    cpu = report["cpu"]
    if cpu["status"] == "measured":
        c = cpu["value"]
        lines += [f"- Elapsed: {c['elapsed_seconds']:.4f} s",
                  f"- User CPU: {c['user_seconds']:.4f} s; system CPU: {c['system_seconds']:.4f} s",
                  f"- CPU utilization: {c['cpu_percent_of_one_core']:.2f}% of one logical CPU",
                  f"- Tick resolution: {c['tick_seconds']:.4f} s"]
    else:
        lines.append("- CPU: " + value(cpu))
    switches = report["context_switches"]
    if switches["value"] is not None:
        c = switches["value"]
        lines += [f"- Context switches ({switches['status']}): {c['voluntary']} voluntary; {c['involuntary']} involuntary",
                  f"- Observed surviving threads: {c['observed_surviving_threads']}; new/retired observed threads: "
                  f"{c['new_observed_threads']}/{c['retired_observed_threads']}"]
    else:
        lines.append("- Context switches: " + value(switches))
    memory = report["samples"][-1]
    lines += ["", "## Final memory snapshot", "", f"Threads: {memory['threads']}", "",
              "| Metric | Bytes |", "| --- | ---: |"]
    for source in ("status_memory_bytes", "smaps_rollup_bytes"):
        record = memory[source]
        if record["value"] is None:
            lines.append(f"| {source} | {value(record)} |")
        else:
            for name, entry in record["value"].items():
                lines.append(f"| {name} | {value(entry)} |")
    lines += ["", "## Virtual mapping categories", ""]
    mappings = memory["virtual_mappings"]
    if mappings["value"] is not None:
        lines += ["| Category | Mappings | Virtual bytes |", "| --- | ---: | ---: |"]
        for name, counts in mappings["value"].items():
            lines.append(f"| {name} | {counts['count']} | {counts['virtual_bytes']} |")
    else:
        lines.append(value(mappings))
    lines += ["", "## Optional perf", "", f"Mode: {report['perf']['mode']}"]
    perf = report["perf"]["result"]
    if perf["value"] is None:
        lines.append(value(perf))
    elif report["perf"]["mode"] == "stat":
        for name, entry in perf["value"].items():
            if entry["value"] is not None:
                c = entry["value"]
                lines.append(f"- {name}: {c['count']} {c['unit']} (running percent: {c['running_percent']})")
            else:
                lines.append(f"- {name}: {value(entry)}")
    elif report["perf"]["mode"] == "flat":
        lines += ["| Flat symbol | Sample share |", "| --- | ---: |"]
        for row in perf["value"]["symbols"]:
            lines.append(f"| {row['symbol']} | {row['sample_percent']:.2f}% |")
    lines += ["", "Call stacks: " + value(report["perf"]["call_stacks"]),
              "", "Virtual mapping totals are not resident bytes. Context switches may omit transient threads.",
              "The observer itself consumes CPU and does not establish internal request-stage attribution.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--perf", choices=("none", "stat", "flat"), default="none")
    parser.add_argument("--output", required=True, type=Path, help="new report directory")
    args = parser.parse_args()
    if args.pid <= 0 or not 0.1 <= args.seconds <= 30 or not 0.1 <= args.interval <= args.seconds:
        parser.error("PID must be positive; seconds 0.1–30, interval 0.1–seconds")
    # Refuse to overwrite any existing reports or follow an output-directory symlink.
    args.output.mkdir(mode=0o700, parents=False, exist_ok=False)
    try:
        report = profile(args.pid, args.seconds, args.interval, args.perf)
    except (OSError, ValueError, IndexError):
        parser.exit(1, "target process unavailable or identity changed\n")
    (args.output / "profile.json").write_text(json.dumps(report, indent=2) + "\n")
    (args.output / "summary.md").write_text(summary(report))
    return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
