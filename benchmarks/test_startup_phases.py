import unittest

from startup_phases import phases


MS = 1_000_000


def traced():
    workers = []
    for started in (2 * MS, 53 * MS):
        requests = []
        start = started
        for i in range(5):
            row = dict(start_ns=start, exchange_start_ns=start + 3 * MS,
                       first_response_byte_ns=start + 5 * MS, validated_ns=start + 6 * MS)
            if i in (0, 4):
                row.update(dial_start_ns=start + MS, dial_end_ns=start + 2 * MS)
            start += 6 * MS
            if i in (3, 4):
                row.update(close_start_ns=start, close_end_ns=start + MS)
                start += MS
            requests.append(row)
        workers.append(dict(ready_ns=-1, released_ns=MS, started_ns=started, completed_ns=start, requests=requests))
    return dict(errors=[], elapsed_ns=100 * MS, connections=4, latency_ns=[6 * MS] * 10, workers=workers)


def scheduled():
    # Each worker sends eight requests. The four preopened sockets carry 4, 3, 2 and 1.
    dial = [0] * 32
    for worker, reconnects in enumerate(((4,), (3, 7), (2, 6), (1, 5))):
        for request in reconnects:
            dial[worker * 8 + request] = MS
    return dict(errors=[], elapsed_ns=40 * MS, connections=11, latency_ns=[6 * MS, 3 * MS] + [2 * MS] * 30,
                blocked_ns=[0, 2 * MS] + [0] * 30, late_ns=[MS // 4] * 32, dial_ns=dial)


class StartupPhasesTests(unittest.TestCase):
    def test_original_batch_and_stable_tail_cut(self):
        raw = dict(errors=[], elapsed_ns=100 * MS, connections=4096, latency_ns=[MS] * 65536)
        result = phases(raw, 1024, 64, 16, trace=False, rate=0, stagger_ms=0)
        self.assertEqual({k: v["count"] for k, v in result.items()},
                         dict(initial=1024, reconnect=3072, last=4096, interior=57344))
        # 656 tied requests cover ten workers and the first 16 requests of the next.
        self.assertEqual({k: v["tail_count"] for k, v in result.items()},
                         dict(initial=11, reconnect=30, last=41, interior=574))
        self.assertIsNone(result["initial"]["dial"])
        self.assertIsNone(result["interior"]["exchange"])

    def test_tail_rounds_up_and_prefers_earlier_requests(self):
        for count, interior in ((100, 0), (101, 1)):
            raw = dict(errors=[], elapsed_ns=200 * MS, connections=7, latency_ns=[MS] * count)
            result = phases(raw, 1, count, 16, trace=False, rate=0, stagger_ms=0)
            with self.subTest(count=count):
                self.assertEqual({k: v["tail_count"] for k, v in result.items()},
                                 dict(initial=1, reconnect=0, last=0, interior=interior))

    def test_untraced_nearest_ranks_and_slowest_request(self):
        raw = dict(errors=[], elapsed_ns=150 * MS, connections=4, latency_ns=[n * MS for n in range(1, 17)])
        result = phases(raw, 2, 8, 4, trace=False, rate=0, stagger_ms=0)
        self.assertEqual(result["interior"]["p50_ms"], 7)
        self.assertEqual(result["interior"]["p95_ms"], 15)
        self.assertEqual(result["reconnect"]["p99_ms"], 13)
        self.assertEqual(result["last"]["tail_count"], 1)

    def test_stagger_and_single_request_final_connection(self):
        result = phases(traced(), 2, 5, 4, trace=True, rate=0, stagger_ms=50)
        self.assertEqual(result["initial"]["worker_start_late"],
                         dict(count=2, p50_ms=2, p95_ms=3, p99_ms=3))
        self.assertEqual(result["initial"]["dial"]["p99_ms"], 1)
        self.assertEqual(result["reconnect"]["dial"]["count"], 2)
        self.assertEqual(result["last"]["count"], 2)
        self.assertIsNone(result["last"]["dial"])
        self.assertEqual(result["interior"]["exchange"]["p99_ms"], 3)
        self.assertEqual(result["interior"]["ttfb"]["p50_ms"], 2)

    def test_preopened_batches_and_actual_lateness(self):
        result = phases(scheduled(), 4, 8, 4, trace=False, rate=1000, stagger_ms=0)
        self.assertEqual({k: v["count"] for k, v in result.items()},
                         dict(initial=4, reconnect=7, last=9, interior=12))
        self.assertIsNone(result["initial"]["dial"])
        self.assertIsNone(result["reconnect"]["exchange"])
        self.assertIsNone(result["reconnect"]["ttfb"])
        self.assertEqual(result["reconnect"]["dial"]["count"], 7)
        self.assertEqual(result["reconnect"]["exchange_residual"]["p50_ms"], 0.75)
        self.assertEqual(result["interior"]["blocked"]["p99_ms"], 2)
        self.assertEqual(result["interior"]["late"]["p50_ms"], 0.25)
        self.assertEqual(result["interior"]["dispatch_delay"]["p99_ms"], 2.25)
        self.assertEqual(result["reconnect"]["dispatch_delay"]["p99_ms"], 0.25)

    def test_neighbors_of_the_pinned_client_share_a_first_length(self):
        # Four workers send four requests each, at most two on a connection. The preopened sockets carry 2, 2, 1 and 1.
        raw = dict(errors=[], elapsed_ns=20 * MS, connections=10, latency_ns=[2 * MS] * 16, blocked_ns=[0] * 16,
                   late_ns=[0] * 16, dial_ns=[0, 0, MS, 0] * 2 + [0, MS, 0, MS] * 2)
        result = phases(raw, 4, 4, 2, trace=False, rate=1000, stagger_ms=0)
        self.assertEqual({k: v["count"] for k, v in result.items()}, dict(initial=4, reconnect=6, last=6, interior=0))

    def test_rejects_partial_and_inconsistent_timelines(self):
        for change in (lambda r: r["workers"].pop(), lambda r: r["latency_ns"].pop(),
                       lambda r: r.update(errors=["failed"]), lambda r: r.update(connections=3),
                       lambda r: r["workers"][0]["requests"].pop(),
                       lambda r: r["workers"][1].update(started_ns=MS),
                       lambda r: r["workers"][0].update(completed_ns=30 * MS)):
            raw = traced()
            change(raw)
            with self.assertRaises(ValueError):
                phases(raw, 2, 5, 4, trace=True, rate=0, stagger_ms=50)
        for index, field, value in ((0, "dial_end_ns", 6 * MS), (1, "dial_start_ns", 0),
                                    (1, "close_start_ns", 0), (2, "first_response_byte_ns", None),
                                    (2, "validated_ns", 21 * MS), (3, "close_end_ns", 0),
                                    (4, "start_ns", 26 * MS)):
            raw = traced()
            raw["workers"][0]["requests"][index][field] = value
            with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                phases(raw, 2, 5, 4, trace=True, rate=0, stagger_ms=50)

    def test_rejects_wrong_rate_boundaries_and_missing_parts(self):
        for field, index, value in (("dial_ns", 0, 1), ("dial_ns", 11, 0), ("late_ns", 1, 3 * MS),
                                    ("blocked_ns", 1, 0), ("late_ns", 2, -1), ("latency_ns", 2, True)):
            raw = scheduled()
            raw[field][index] = value
            with self.subTest(field=field, index=index), self.assertRaises(ValueError):
                phases(raw, 4, 8, 4, trace=False, rate=1000, stagger_ms=0)
        raw = scheduled()
        raw["blocked_ns"].pop()
        with self.assertRaises(ValueError):
            phases(raw, 4, 8, 4, trace=False, rate=1000, stagger_ms=0)
