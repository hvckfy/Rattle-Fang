#!/usr/bin/env python3
"""Deterministic, synthetic metadata checks for the offline timing helper."""

import copy
import json
from pathlib import Path
import runpy
import unittest


POLICY = runpy.run_path(str(Path(__file__).with_name("ci-timing.py")))
REPORT = POLICY["report"]
READ = POLICY["read_projection"]
REFUSED = POLICY["Refused"]
HEAD = "a" * 40
BASE = "b" * 40


def stamp(time):
    return "2026-12-27T00:" + time + "Z"


def job(ident, created, started, completed, conclusion="success", runner=10,
        run_id=100, attempt=1):
    return {
        "id": ident, "run_id": run_id, "run_attempt": attempt, "head_sha": HEAD,
        "name": f"job-{ident}", "created_at": stamp(created) if created else None,
        "started_at": stamp(started) if started else None,
        "completed_at": stamp(completed) if completed else None,
        "runner_id": runner, "status": "completed", "conclusion": conclusion,
    }


def run(jobs, ident=100, attempt=1, conclusion="success"):
    return {
        "id": ident, "workflow_id": 20, "name": "ordinary fixture", "head_sha": HEAD,
        "event": "pull_request", "run_attempt": attempt,
        "created_at": stamp("00:00"), "status": "completed",
        "conclusion": conclusion, "total_jobs": len(jobs), "jobs": jobs,
    }


def projection(*runs):
    return {"schema_version": 1, "head_sha": HEAD, "base_sha": BASE,
            "event": "pull_request", "runs": list(runs)}


def sample():
    return projection(run([
        job(1, "00:10", "00:30", "01:10"),
        job(2, "00:40", "00:50", "01:20", runner=11),
        job(3, "00:02", "00:02", "00:00", "skipped", None),
    ]))


class TimingTests(unittest.TestCase):
    def test_creation_admission_occupancy_and_overlap_are_distinct(self):
        result = REPORT(READ(json.dumps(sample()).encode("utf-8")))
        metrics = result["timing"]
        self.assertEqual(metrics["terminal_job_records"], 3)
        self.assertEqual(metrics["assigned_runner_jobs"], 2)
        self.assertEqual(metrics["no_recorded_runner_assignment_jobs"], 1)
        self.assertEqual(metrics["unassigned_timestamp_orders"], {"inconsistent": 1})
        self.assertEqual(metrics["runner_occupancy_seconds"], 70)
        self.assertEqual(metrics["rounded_up_occupancy_minutes_per_job_sum"], 2)
        self.assertEqual(metrics["peak_simultaneous_assigned_runner_jobs"], 2)
        self.assertEqual(metrics["workflow_creation_to_job_creation"]["median_seconds"], 25)
        self.assertEqual(metrics["job_creation_to_runner_start"]["median_seconds"], 15)
        self.assertEqual(metrics["job_creation_to_runner_start"]["p90_nearest_rank_seconds"], 20)
        self.assertEqual(result["last_runner_job_ids"], [2])
        self.assertEqual(result["selected_first_attempt_workflow_creation_to_last_runner_completion_seconds"], 80)
        self.assertEqual(result["runs"][0]["workflow_creation_to_last_runner_completion_seconds"], 80)
        self.assertNotIn("runner_occupancy_seconds", result["runs"][0]["jobs"][2])

    def test_attempt_two_and_cancelled_runner_do_not_claim_trigger_wall(self):
        result = REPORT(projection(
            run([job(1, "00:10", "00:30", "01:10")]),
            run([job(4, "01:20", "01:30", "01:40", "cancelled", 11, 100, 2)],
                attempt=2, conclusion="cancelled"),
        ))
        self.assertIsNone(result["selected_first_attempt_workflow_creation_to_last_runner_completion_seconds"])
        self.assertIsNone(result["runs"][1]["workflow_creation_to_last_runner_completion_seconds"])
        self.assertIsNone(result["runs"][1]["jobs"][0]["workflow_creation_to_job_creation_seconds"])
        self.assertEqual(result["timing"]["runner_occupancy_seconds"], 50)
        self.assertEqual(result["timing"]["job_conclusions"], {"cancelled": 1, "success": 1})
        self.assertEqual(result["timing"]["workflow_creation_to_job_creation"]["count"], 1)

    def test_same_run_attempt_identity_and_chronology(self):
        first = run([job(1, "00:10", "00:30", "01:10")])
        second = run([job(2, "01:10", "01:10", "01:20", attempt=2)], attempt=2)
        # Input ordering does not matter; touching assigned intervals are valid.
        accepted = REPORT(projection(second, first))
        self.assertEqual(accepted["timing"]["peak_simultaneous_assigned_runner_jobs"], 1)
        self.assertEqual([entry["run_attempt"] for entry in accepted["runs"]], [1, 2])
        for mutate in (
            lambda v: v.update(workflow_id=21),
            lambda v: v.update(name="different workflow"),
            lambda v: v.update(created_at=stamp("00:01")),
            lambda v: v["jobs"][0].update(created_at=stamp("00:59"), started_at=stamp("01:00")),
            lambda v: v["jobs"][0].update(created_at=stamp("00:01"), started_at=stamp("00:02"),
                                          completed_at=stamp("00:03")),
        ):
            changed = copy.deepcopy(second)
            mutate(changed)
            with self.assertRaises(REFUSED):
                REPORT(projection(first, changed))
        # A later attempt still cannot start from a job record created before
        # the original workflow. No first-attempt row is needed to check this.
        later = run([job(3, "00:10", "00:30", "01:10", attempt=2)], attempt=2)
        later["created_at"] = stamp("00:20")
        with self.assertRaises(REFUSED):
            REPORT(projection(later))
        # Unrelated runs may occupy different runners at the same time.
        independent = run([job(4, "00:10", "00:30", "01:10", runner=11, run_id=101)],
                          ident=101)
        self.assertEqual(REPORT(projection(first, independent))["timing"][
            "peak_simultaneous_assigned_runner_jobs"], 2)

    def test_half_open_boundaries_and_no_recorded_runner(self):
        result = REPORT(projection(run([
            job(1, "00:00", "00:10", "00:20"),
            job(2, "00:00", "00:20", "00:30"),
            job(3, "00:00", "00:20", "00:20"),
        ])))
        self.assertEqual(result["timing"]["peak_simultaneous_assigned_runner_jobs"], 1)
        only_skipped = REPORT(projection(run([
            job(1, None, None, None, "skipped", None)
        ], conclusion="skipped")))
        self.assertEqual(only_skipped["timing"]["assigned_runner_jobs"], 0)
        self.assertEqual(only_skipped["timing"]["unassigned_timestamp_orders"], {"unavailable": 1})
        self.assertIsNone(only_skipped["selected_first_attempt_workflow_creation_to_last_runner_completion_seconds"])
        self.assertEqual(only_skipped["last_runner_job_ids"], [])

    def test_projection_and_association_refusals(self):
        for mutate in (
            lambda v: v.update(schema_version=True),
            lambda v: v.update(base_sha=None),
            lambda v: v.update(event="workflow_run"),
            lambda v: v["runs"][0].update(total_jobs=4),
            lambda v: v["runs"][0].update(status="in_progress"),
            lambda v: v["runs"][0].update(head_sha=BASE),
            lambda v: v["runs"][0]["jobs"][0].update(run_attempt=2),
            lambda v: v["runs"][0]["jobs"][0].update(run_id=101),
            lambda v: v["runs"][0]["jobs"][0].update(head_sha=BASE),
            lambda v: v["runs"][0]["jobs"][1].update(id=1),
            lambda v: v["runs"].append(copy.deepcopy(v["runs"][0])),
            lambda v: v["runs"][0]["jobs"][0].update(extra="not part of projection"),
        ):
            value = sample()
            mutate(value)
            with self.assertRaises(REFUSED):
                REPORT(value)

    def test_runner_and_timestamp_refusals(self):
        for mutate in (
            lambda j: j.update(started_at=None),
            lambda j: j.update(completed_at=stamp("00:29")),
            lambda j: j.update(created_at=stamp("00:31")),
            lambda j: j.update(started_at="2026-12-27T00:00:30+00:00"),
            lambda j: j.update(created_at="2026-02-30T00:00:00Z"),
            lambda j: j.update(runner_id=None),
            lambda j: j.update(conclusion="skipped"),
            lambda j: j.update(conclusion="unknown"),
            lambda j: j.update(status="queued"),
        ):
            value = sample()
            mutate(value["runs"][0]["jobs"][0])
            with self.assertRaises(REFUSED):
                REPORT(value)

    def test_json_is_bounded_and_unambiguous(self):
        for raw in (b"", b'{"a":1,"a":2}', b'{"a":NaN}', b'\xff', b'{'):
            with self.assertRaises(REFUSED):
                READ(raw)


if __name__ == "__main__":
    unittest.main()
