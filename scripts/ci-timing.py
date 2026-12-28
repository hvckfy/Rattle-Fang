#!/usr/bin/env python3
"""Offline timing diagnostics for supplied, complete terminal Actions attempts.

The input is a bounded projection of public metadata, not a trust or gate
receipt. This tool neither accesses GitHub nor executes or approves anything.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import re
import statistics
import sys


MAX_INPUT = 8 * 1024 * 1024
MAX_RUNS = 128
MAX_JOBS = 4096
MAX_ID = (1 << 63) - 1
EVENTS = {"pull_request", "push", "workflow_dispatch"}
CONCLUSIONS = {"action_required", "cancelled", "failure", "neutral", "skipped",
               "stale", "startup_failure", "success", "timed_out"}
ROOT_KEYS = {"schema_version", "head_sha", "base_sha", "event", "runs"}
RUN_KEYS = {"id", "workflow_id", "name", "head_sha", "event", "run_attempt",
            "created_at", "status", "conclusion", "total_jobs", "jobs"}
JOB_KEYS = {"id", "run_id", "run_attempt", "head_sha", "name", "created_at",
            "started_at", "completed_at", "runner_id", "status", "conclusion"}
SHA = re.compile(r"[0-9a-f]{40}\Z")
UTC_SECONDS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class Refused(ValueError):
    """Fixed diagnostic input error; never an operational check decision."""


def require(condition, label):
    if not condition:
        raise Refused(label)


def integer(value, low=1, high=MAX_ID):
    return type(value) is int and low <= value <= high


def label(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable()


def object_keys(value, expected):
    return type(value) is dict and set(value) == expected


def sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def seconds(value, optional=False):
    if optional and value is None:
        return None
    require(isinstance(value, str) and UTC_SECONDS.fullmatch(value) is not None,
            "invalid UTC timestamp")
    try:
        instant = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise Refused("invalid UTC timestamp") from None
    elapsed = instant - EPOCH
    return elapsed.days * 86400 + elapsed.seconds


def read_projection(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_INPUT, "invalid projection size")

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result

    def constant(_):
        raise Refused("nonfinite JSON value")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except Refused:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise Refused("invalid projection JSON") from None


def terminal(item):
    return (item["status"] == "completed" and isinstance(item["conclusion"], str)
            and item["conclusion"] in CONCLUSIONS)


def job_row(job, run, run_created):
    require(object_keys(job, JOB_KEYS), "wrong job projection fields")
    require(integer(job["id"]) and job["run_id"] == run["id"]
            and integer(job["run_id"]) and job["run_attempt"] == run["run_attempt"]
            and integer(job["run_attempt"]) and job["head_sha"] == run["head_sha"]
            and label(job["name"]) and terminal(job), "wrong terminal job association")
    runner = job["runner_id"]
    require(runner is None or integer(runner, 0), "invalid runner assignment")
    assigned = runner is not None and runner > 0
    created = seconds(job["created_at"], optional=not assigned)
    started = seconds(job["started_at"], optional=not assigned)
    completed = seconds(job["completed_at"], optional=not assigned)
    row = {"id": job["id"], "name": job["name"], "conclusion": job["conclusion"],
           "assigned_runner": assigned, "created_at": job["created_at"],
           "started_at": job["started_at"], "completed_at": job["completed_at"]}
    if not assigned:
        require(job["conclusion"] != "success", "successful job has no recorded runner assignment")
        # A skipped or never-admitted job may have synthetic, absent or even
        # inverted API timestamps. It is not a recorded runner interval.
        stamps = [time for time in (created, started, completed) if time is not None]
        row["unassigned_timestamp_order"] = (
            "inconsistent" if stamps != sorted(stamps)
            else "unavailable" if len(stamps) != 3 else "coherent")
        return row, None
    require(job["conclusion"] != "skipped" and created <= started <= completed,
            "invalid assigned-runner interval")
    require(run_created <= created, "job creation precedes workflow creation")
    row["workflow_creation_to_job_creation_seconds"] = (
        created - run_created if run["run_attempt"] == 1 else None)
    row["job_creation_to_runner_start_seconds"] = started - created
    row["runner_occupancy_seconds"] = completed - started
    return row, (started, completed, job["id"])


def distribution(values):
    if not values:
        return {"count": 0, "min_seconds": None, "median_seconds": None,
                "p90_nearest_rank_seconds": None, "max_seconds": None}
    values = sorted(values)
    rank = (9 * len(values) + 9) // 10
    return {"count": len(values), "min_seconds": values[0],
            "median_seconds": statistics.median(values),
            "p90_nearest_rank_seconds": values[rank - 1], "max_seconds": values[-1]}


def summarize(rows, intervals):
    assigned = [row for row in rows if row["assigned_runner"]]
    occupancy = [row["runner_occupancy_seconds"] for row in assigned]
    creation = [row["workflow_creation_to_job_creation_seconds"] for row in assigned
                if row["workflow_creation_to_job_creation_seconds"] is not None]
    queue = [row["job_creation_to_runner_start_seconds"] for row in assigned]
    events = Counter()
    for start, end, _ in intervals:
        if start != end:
            events[start] += 1
            events[end] -= 1
    current = peak = 0
    for instant in sorted(events):
        current += events[instant]
        peak = max(peak, current)
    return {
        "terminal_job_records": len(rows),
        "assigned_runner_jobs": len(assigned),
        "no_recorded_runner_assignment_jobs": len(rows) - len(assigned),
        "job_conclusions": dict(sorted(Counter(row["conclusion"] for row in rows).items())),
        "unassigned_timestamp_orders": dict(sorted(Counter(
            row["unassigned_timestamp_order"] for row in rows if not row["assigned_runner"]).items())),
        "workflow_creation_to_job_creation": distribution(creation),
        "job_creation_to_runner_start": distribution(queue),
        "runner_occupancy_seconds": sum(occupancy),
        "rounded_up_occupancy_minutes_per_job_sum": sum((time + 59) // 60 for time in occupancy),
        "peak_simultaneous_assigned_runner_jobs": peak,
    }


def report(projection):
    require(object_keys(projection, ROOT_KEYS) and type(projection["schema_version"]) is int
            and projection["schema_version"] == 1 and sha(projection["head_sha"])
            and isinstance(projection["event"], str) and projection["event"] in EVENTS,
            "wrong timing projection envelope")
    event = projection["event"]
    require((sha(projection["base_sha"]) if event == "pull_request"
             else projection["base_sha"] is None), "wrong supplied base scope")
    runs = projection["runs"]
    require(type(runs) is list and 0 < len(runs) <= MAX_RUNS, "wrong selected run count")
    rows = []
    intervals = []
    run_reports = []
    run_keys = set()
    run_identities = {}
    attempt_windows = {}
    job_ids = set()
    first_creations = []
    first_attempts_only = True
    for run in runs:
        require(object_keys(run, RUN_KEYS), "wrong run projection fields")
        require(integer(run["id"]) and integer(run["workflow_id"])
                and integer(run["run_attempt"]) and label(run["name"])
                and run["head_sha"] == projection["head_sha"] and run["event"] == event
                and terminal(run), "wrong terminal run association")
        key = (run["id"], run["run_attempt"])
        require(key not in run_keys, "duplicate selected run attempt")
        run_keys.add(key)
        created = seconds(run["created_at"])
        identity = (run["workflow_id"], run["name"], run["created_at"])
        require(run_identities.setdefault(run["id"], identity) == identity,
                "inconsistent workflow identity across run attempts")
        first = run["run_attempt"] == 1
        first_attempts_only = first_attempts_only and first
        if first:
            first_creations.append(created)
        jobs = run["jobs"]
        require(type(jobs) is list and integer(run["total_jobs"], 0, MAX_JOBS)
                and len(jobs) == run["total_jobs"] and len(rows) + len(jobs) <= MAX_JOBS,
                "incomplete or excessive job projection")
        local_rows = []
        local_intervals = []
        for job in jobs:
            row, interval = job_row(job, run, created)
            require(row["id"] not in job_ids, "duplicate job record")
            job_ids.add(row["id"])
            local_rows.append(row)
            if interval is not None:
                local_intervals.append(interval)
        if local_intervals:
            attempt_windows.setdefault(run["id"], []).append((
                run["run_attempt"], min(start for start, _, _ in local_intervals),
                max(end for _, end, _ in local_intervals)))
        if first and local_intervals:
            elapsed = max(end for _, end, _ in local_intervals) - created
        else:
            elapsed = None
        run_reports.append({"id": run["id"], "workflow_id": run["workflow_id"],
                            "name": run["name"], "run_attempt": run["run_attempt"],
                            "workflow_created_at": run["created_at"], "conclusion": run["conclusion"],
                            "workflow_creation_to_last_runner_completion_seconds": elapsed,
                            "timing": summarize(local_rows, local_intervals),
                            "jobs": sorted(local_rows, key=lambda row: row["id"])})
        rows.extend(local_rows)
        intervals.extend(local_intervals)
    for windows in attempt_windows.values():
        previous_end = None
        for _, start, end in sorted(windows):
            require(previous_end is None or previous_end <= start,
                    "overlapping or reversed assigned run attempts")
            previous_end = end
    last = max((end for _, end, _ in intervals), default=None)
    window = last - min(first_creations) if first_attempts_only and last is not None else None
    return {"schema_version": 1, "scope": "supplied terminal metadata only; not CI acceptance",
            "head_sha": projection["head_sha"], "supplied_base_sha": projection["base_sha"],
            "event": event, "selected_terminal_run_attempts": len(run_reports),
            "selected_first_attempt_workflow_creation_to_last_runner_completion_seconds": window,
            "last_runner_job_ids": sorted(ident for _, end, ident in intervals if end == last),
            "timing": summarize(rows, intervals),
            "runs": sorted(run_reports, key=lambda run: (run["id"], run["run_attempt"]))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projection", help="bounded normalized public Actions metadata JSON")
    args = parser.parse_args()
    try:
        with open(args.projection, "rb") as source:
            projection = read_projection(source.read(MAX_INPUT + 1))
        result = report(projection)
    except OSError:
        print("Timing refused: projection unavailable", file=sys.stderr)
        return 1
    except Refused as error:
        print("Timing refused: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
