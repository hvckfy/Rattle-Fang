import contextlib
import copy
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

import h2_paced as p


def seen(steal=0, throttled=0):
    """What a host with two control groups shows of the time it took. It has no throttling for the root."""
    return dict(steal={"0": 5 + steal, "1": 7, "2": 0, "3": 0}, throttled=[dict(nr_periods=9 + 2 * throttled, nr_throttled=2 + throttled, throttled_usec=50), p.UNAVAILABLE])


HOST = [seen(), seen(3, 1)]
PLACES = {cpu: dict(physical_package_id="0", core_id=str(cpu // 2), thread_siblings_list=f"{cpu // 2 * 2}-{cpu // 2 * 2 + 1}") for cpu in range(4)}


class Schedule(unittest.TestCase):
    def test_full_ladder(self):
        plan = list(p.calibration())
        self.assertEqual(len(plan), 76)
        for _, _, arm, case in plan:
            self.assertEqual(arm, "ordinary")
            case.check()
        self.assertEqual({(rep, placement) for rep, placement, _, _ in plan},
                         {(rep, placement) for rep in (1, 2) for placement in ("shared", "split")})
        # Each placement goes first for every second case, and for a case in one of the two repetitions.
        first = [placement for _, placement, _, _ in plan[::2]]
        self.assertEqual((first[:3], [one != two for one, two in zip(first[:19], first[19:])]), (["shared", "split", "shared"], [True] * 19))

    def test_limits(self):
        p.Case("max", 128, 6, batch=8, persistent=True).check()
        p.Case("last", 32, 1, idle=60).check()
        for case in (p.Case("lifetime", 129, 6, batch=8, persistent=True),
                     p.Case("rate", 32, 7, batch=8, persistent=True),
                     p.Case("idle", 32, 10, idle=61), p.Case("full", 32, 10, closing=65),
                     p.Case("partial", 31, 10), p.Case("blocked", 32, 10, closing=1, blocked=True)):
            with self.subTest(case=case), self.assertRaises(ValueError):
                case.check()

    def test_the_plan_with_open_connections(self):
        plan = list(p.persistent())
        for _, _, _, case in plan:
            case.check()
        warm, rows = [row for row in plan if not row[0]], [row for row in plan if row[0]]
        self.assertEqual([(placement, case.name) for _, placement, _, case in warm], [("shared", "warm"), ("split", "warm")])
        self.assertEqual(len(rows), 64)
        cells = {}
        for place, (rep, placement, arm, case) in enumerate(rows):
            self.assertEqual((case.hz, case.batch, case.persistent, case.staggered, case.length), (48, 1, True, True, 1024))
            # No connection is replaced. Each sample has enough streams for P99, and a copy's four samples have enough for P99.9.
            self.assertEqual(case.waves, case.length)
            self.assertGreaterEqual(case.waves * case.per_wave, 1000)
            self.assertGreaterEqual(4 * case.waves * case.per_wave, 10000)
            cells.setdefault((case.lanes, placement), []).append((rep, place % 4, arm))
        self.assertEqual(set(cells), {(lanes, placement) for lanes in (4, 16) for placement in ("shared", "split")})
        for found in cells.values():
            # Each copy once in each repetition and once in each place, and after each other copy once.
            self.assertEqual(len({(rep, arm) for rep, _, arm in found}), 16)
            self.assertEqual(len({(place, arm) for _, place, arm in found}), 16)
            order = [arm for _, _, arm in found]
            self.assertEqual(len({pair for first in range(0, 16, 4) for pair in zip(order[first:first + 3], order[first + 1:first + 4])}), 12)
        # The four cells take turns at the beginning of a repetition.
        self.assertEqual(len({(rows[first][3].name, rows[first][1]) for first in range(0, 64, 16)}), 4)

    def test_open_connections_have_their_limits(self):
        good = dict(waves=1024, hz=48, persistent=True, staggered=True)
        for more in (dict(), dict(lanes=16), dict(waves=12), dict(lanes=16, idle=48)):
            p.Case("good", **good | more).check()
        for more in (dict(hz=49), dict(waves=1025), dict(waves=2048), dict(lanes=8), dict(lanes=64), dict(lanes=16, idle=49), dict(persistent=False, waves=32), dict(batch=8)):
            with self.subTest(more=more), self.assertRaises(ValueError):
                p.Case("bad", **good | more).check()
        for more in (dict(lanes=16), dict(staggered=True)):
            with self.subTest(more=more), self.assertRaises(ValueError):
                p.Case("bad", 32, 10, **more).check()
            with self.subTest(more=more, closing=True), self.assertRaises(ValueError):
                p.Case("bad", 32, 10, closing=1, **more).check()

    def test_lanes_start_evenly_spread(self):
        case = p.Case("open", 1024, 48, persistent=True, staggered=True, lanes=16)
        starts = [case.offset(lane) for lane in range(16)]
        self.assertEqual(starts[0], 0)
        self.assertEqual({round((after - before) / (case.period / 16)) for before, after in zip(starts, starts[1:])}, {1})
        self.assertLess(starts[-1], case.period)
        self.assertEqual(case.window, 1025 * case.period)
        together = p.Case("wave", 32, 10)
        self.assertEqual(([together.offset(lane) for lane in range(4)], together.window), ([0] * 4, 32 * together.period))

    @staticmethod
    def host(number):
        """The counters go on from sample to sample."""
        return [seen(3 * number, number), seen(3 * number + 3, number + 1)]

    def open_rows(self):
        """What a run would record, with one value for each sample."""
        rows = []
        with unittest.mock.patch.object(p, "LIFETIME", 128):
            plan = list(p.persistent())
        for number, (rep, placement, arm, case) in enumerate(plan):
            copy = p.COPIES.index(arm)
            # The second of the four samples is the slowest one. The lateness differs from copy to copy.
            slow, late = 100000 * ((1, 2, 10, 1, 3)[rep] + 10 * copy), 200000 * (copy + 1)
            streams = [[lane, first, 2 * i + 1, (first + i) * case.period + case.offset(lane), (first + i) * case.period + case.offset(lane) + late, (first + i) * case.period + case.offset(lane) + late + slow]
                       for lane in range(case.lanes) for first in range(0, case.waves, case.length) for i in range(case.length)]
            end = max(stream[5] for stream in streams)
            data = dict(host=self.host(number), interval=dict(wall_ns=max(case.window, end) + 5_000_000, server_ns=10 ** 8, client_ns=10 ** 8, ticks=10), origin_ns=0, finish_ns=end, streams=streams,
                        occupied=[case.lanes] * (case.waves // case.length), idle_before=0, idle_after=0, queue=dict(limit=4096, waiting=0), queue_after=dict(limit=4096, waiting=0),
                        connections=[[lane, first, *((-7_000_000, -5_000_000) if case.persistent else (-2, -1)), end] for lane in range(case.lanes) for first in range(0, case.waves, case.length)])
            data.update(p.by_end(data))
            rows.append(dict(streams=data["streams"], errors=[], repetition=rep, placement=placement, arm=arm, case=p.asdict(case), data=data, plan=case))
        return rows

    def test_a_staggered_sample_and_the_summary(self):
        rows = self.open_rows()
        # Small samples have no P99.9 of their own.
        with unittest.mock.patch.dict(p.PERCENTILES, {99: 20, 99.9: 20}):
            for row in rows:
                row["metrics"] = p.summarize(row["plan"], row["data"])
            text = p.summary(rows)
        found = rows[5]["metrics"]
        self.assertEqual((found["requested_ops_s"], found["limited"], found["overrun_ns"]), (192, False, 0))
        self.assertEqual(text.count("| no |"), 64)
        # The samples of the first copy took 0.2, 1, 0.1 and 0.3 ms, and those of the others 1, 2 and 3 ms more.
        self.assertEqual(text.count("| send to response P99 ms, median of four samples | 0.250, 1.250, 2.250, 3.250 | 1200.00% | 0, 0, 0, 0 |"), 4)
        self.assertEqual(text.count("| send to response P99.9 ms, four samples together | 1.000, 2.000, 3.000, 4.000 | 300.00% | 0, 0, 0, 0 |"), 4)
        self.assertEqual(text.count("| late start P99.9 ms, four samples together | 0.200, 0.400, 0.600, 0.800 | 300.00% |"), 4)
        self.assertEqual(text.count("| due time to response P99.9 ms, four samples together | 1.200, 2.400, 3.600, 4.800 | 300.00% |"), 4)
        self.assertEqual(text.count("| server CPU us/stream, median of four samples |"), 4)
        rows[4]["metrics"].update(limited=True)
        rows[5]["metrics"].update(limited=True, client_saturated=True)
        with unittest.mock.patch.dict(p.PERCENTILES, {99: 20, 99.9: 20}):
            text = p.summary(rows)
        self.assertEqual((text.count("| no |"), text.count("| schedule |"), text.count("| client CPU |")), (62, 1, 1))
        # The mark is in the comparison too, for the copies whose samples these are.
        marks = [0] * 4
        for row in rows[4:6]:
            marks[p.COPIES.index(row["arm"])] += 1
        self.assertEqual(text.count(f"| {', '.join(map(str, marks))} |"), 6)
        self.assertEqual((text.count("| 192 | "), text.count(" | 3 | 1 / unavailable | no |"), found["stolen_ticks"], found["throttled_periods"]), (32, 62, 3, [1, "unavailable"]))
        self.assertIn(f" | {128 * 4 * p.SECOND / rows[5]['data']['interval']['wall_ns']:.2f} | ", text)
        # What the host doesn't show, and what is too little for a percentile, is no number.
        rows[5]["metrics"].update(stolen_ticks=p.UNAVAILABLE, throttled_periods=p.UNAVAILABLE)
        with unittest.mock.patch.dict(p.PERCENTILES, {99: 20, 99.9: 20}):
            text = p.summary(rows)
        self.assertEqual((text.count("| unavailable | unavailable |"), text.count("| 3 | 1 / unavailable |")), (1, 63))
        rows[5]["metrics"]["latency_ns"]["stream"]["p99.9"] = None
        with unittest.mock.patch.dict(p.PERCENTILES, {99: 20, 99.9: 20}):
            self.assertEqual((text.count(", n/a, "), p.summary(rows).count(", n/a, ")), (0, 1))
        # A stream that was due at another lane's time, and an overrun of the longer window.
        case, data = rows[5]["plan"], rows[5]["data"]
        late = dict(data, finish_ns=case.window + case.window // 50)
        self.assertTrue(p.summarize(case, late)["limited"])
        for lane, change in ((1, -1), (0, case.period // 4)):
            wrong = dict(data, streams=[[*row[:3], row[3] + change * (row[0] == lane), *row[4:]] for row in data["streams"]])
            with self.subTest(lane=lane), self.assertRaisesRegex(p.h.Failure, "stream schedule"):
                p.summarize(case, wrong)
        with self.assertRaisesRegex(p.h.Failure, "missing stream connection"):
            p.summarize(case, dict(data, connections=data["connections"][1:]))

    def test_the_far_tail(self):
        values = list(range(1, 10001))
        self.assertEqual(p.distribution(values)["p99.9"], 9990)
        self.assertEqual(p.distribution(values * 2)["p99.9"], 9990)
        self.assertIsNone(p.distribution(values[1:])["p99.9"])
        self.assertEqual([p.percentile(values, percent) for percent in p.h.PERCENTILES], [p.h.percentile(values, percent) for percent in p.h.PERCENTILES])

    def test_tail_floor(self):
        for pct, count in p.PERCENTILES.items():
            self.assertIsNone(p.distribution([5] * (count - 1))[f"p{pct}"])
            self.assertEqual(p.distribution([5] * count)[f"p{pct}"], 5)

    def test_distinguish_cpu_and_schedule_limits(self):
        case = p.Case("stream", 32, 100)
        interval = dict(wall_ns=p.SECOND, server_ns=75000000, client_ns=850000000)
        data = dict(host=HOST, interval=interval, origin_ns=0, finish_ns=32 * case.period,
                    streams=[[lane, 0, 2 * i + 1, i * case.period, i * case.period + 100, i * case.period + 900]
                             for lane in range(4) for i in range(32)], connections=[[lane, 0, 0, 0, 40 * case.period] for lane in range(4)])
        metrics = p.summarize(case, data)
        self.assertFalse(metrics["limited"])
        self.assertEqual(metrics["latency_ns"]["scheduled"]["p50"], 900)
        self.assertEqual(metrics["latency_ns"]["stream"]["p50"], 800)
        interval["client_ns"] += 1
        self.assertTrue(p.summarize(case, data)["client_saturated"])
        interval["client_ns"] = 1
        for r in data["streams"][30:32]:
            r[4] += case.period
            r[5] += case.period
        self.assertTrue(p.summarize(case, data)["limited"])
        data["streams"][0] = data["streams"][1]
        with self.assertRaises(p.h.Failure):
            p.summarize(case, data)
        data["streams"].pop()
        with self.assertRaises(p.h.Failure):
            p.summarize(case, data)


class Credit(unittest.TestCase):
    def test_blocked_data(self):
        class Client:
            def frame(self):
                return p.h.DATA, 1, 1, b"ok"

        with self.assertRaises(p.h.Failure):
            list(p.unblock(Client(), [1]))


    def client(self, *frames):
        replies = iter(frames)
        return types.SimpleNamespace(frame=lambda: next(replies), sock=unittest.mock.Mock())

    def test_only_the_expected_answers_release_and_count(self):
        """A blocked connection first acknowledges the window, then answers every stream with one header and, after the credit, two octets."""
        head, data, end = p.h.HEADERS, p.h.DATA, p.h.END_STREAM
        good = [(head, p.h.END_HEADERS, 1, b"\x20\x88"), (head, p.h.END_HEADERS, 3, b"\x20\x88"), (data, 0, 3, b"o"), (data, end, 3, b"k"), (data, end, 1, b"ok")]
        self.assertEqual(list(p.unblock(self.client(*good), (1, 3))), [3, 1])
        for place, wrong, reason in (
                (0, (data, p.h.END_HEADERS, 1, b"\x20\x88"), "nonterminal 200"), (0, (head, p.h.END_HEADERS | end, 1, b"\x20\x88"), "nonterminal 200"),
                (0, (head, p.h.END_HEADERS, 5, b"\x20\x88"), "nonterminal 200"), (0, (head, p.h.END_HEADERS, 1, b"\x20\x08\x03500"), "nonterminal 200"),
                (2, (head, 0, 3, b"o"), "after credit"), (2, (data, 0, 5, b"o"), "after credit"), (2, (data, 8, 3, b"o"), "after credit"),
                (2, (data, 0, 3, b"oka"), "exceeds credit"), (3, (data, end, 3, b"x"), "wrong body"), (3, (data, end, 3, b""), "wrong body")):
            with self.subTest(place=place, wrong=wrong), self.assertRaisesRegex(p.h.Failure, reason):
                list(p.unblock(self.client(*good[:place], wrong, *good[place + 1:]), (1, 3)))
        p.block_window(self.client((p.h.SETTINGS, p.h.ACK, 0, b"")))
        with self.assertRaisesRegex(p.h.Failure, "acknowledgement"):
            p.block_window(self.client((p.h.SETTINGS, 0, 0, b"")))


class Clock:
    """A clock of its own for each thread. Sleeping moves it, and nothing waits."""

    def __init__(self):
        self.local = threading.local()

    def monotonic_ns(self):
        return getattr(self.local, "now", 10 ** 12)

    def sleep(self, seconds):
        assert seconds > 0
        self.local.now = self.monotonic_ns() + round(seconds * p.SECOND)


class Measuring(unittest.TestCase):
    """The loop that sends and records, against clients that answer after a given time."""

    def run_lanes(self, case, answer, setup=0.02, fail=(), seen=0, cpus=None):
        clock, opened = Clock(), itertools.count()
        self.sent = {}

        class Client:
            def __init__(self, port):
                self.number, self.count = next(opened), 0
                clock.sleep(setup)
                if self.number in fail:
                    raise ConnectionResetError(f"lane {self.number}")
                self.sock = self

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def sendall(own, request):
                self.sent.setdefault(own.number, []).append(clock.monotonic_ns())

            def responses(self, ids):
                self.count += 1
                clock.sleep(answer(self.count))
                yield from ids

            def finish(self):
                pass

        load = unittest.mock.Mock(port=1, settle=lambda count: seen or count)
        data = self.data = dict(host=HOST, occupied=[], streams=[], connections=[], errors=[])

        def begin():
            now = clock.monotonic_ns()
            data.update(before=dict(wall_ns=now), origin_ns=now + 5_000_000)

        if not case.persistent:
            begin()
        with unittest.mock.patch.object(p, "time", clock), unittest.mock.patch.object(p.h, "Client", Client):
            p.run_streams(case, load, begin, data, cpus or os.sched_getaffinity(0))
        finish = max(row[5] for row in data["streams"])
        data.update(finish_ns=data["origin_ns"] + finish, interval=dict(wall_ns=case.window + 5_000_000, server_ns=2 * 10 ** 8, client_ns=10 ** 8))
        return data, p.summarize(case, data)

    def open(self, lanes=4, waves=256):
        return p.Case("open", waves, 48, persistent=True, staggered=True, lanes=lanes)

    def test_slow_answers_do_not_delay_the_next_send(self):
        for lanes in (4, 16):
            data, found = self.run_lanes(self.open(lanes), lambda count: 0.012)
            self.assertEqual((found["latency_ns"]["lag"]["maximum"], found["late_1ms"], found["missed"], found["limited"]), (0, 0, 0, False))
            self.assertAlmostEqual(found["sent_ops_s"], 48 * lanes, places=3)
            self.assertAlmostEqual(found["answered_ops_s"], 48 * lanes, places=3)
            self.assertEqual({row[5] - row[4] for row in data["streams"]}, {12_000_000})
            # The recorded send is the time at which the client did send.
            self.assertEqual(sorted(row[4] + data["origin_ns"] for row in data["streams"]), sorted(at for lane in self.sent.values() for at in lane))
            # Setup of the connections is over when the schedule starts.
            self.assertEqual({row[3] <= data["before"]["wall_ns"] - data["origin_ns"] for row in data["connections"]}, {True})

    def test_catching_up_stays_below_the_servers_rate(self):
        data, found = self.run_lanes(self.open(), lambda count: 0.2 if count == 50 else 0.0005)
        for sent in self.sent.values():
            gaps = [after - before for before, after in zip(sent, sent[1:])]
            self.assertGreaterEqual(min(gaps), p.SECOND // 56)
            self.assertLess(min(gaps), p.SECOND // 48)
        self.assertEqual(found["closest_sends_ns"], p.SECOND // 56)
        # The stall and everything it delayed stay visible, against the first due times.
        self.assertGreater(found["latency_ns"]["lag"]["maximum"], 150_000_000)
        self.assertTrue(found["missed"] and found["limited"] and found["late_1ms"] > found["missed"])
        self.assertEqual([row[3] for row in data["streams"] if row[0] == 0], [wave * self.open().period for wave in range(256)])
        self.assertLess(found["sent_ops_s"], 192.1)

    def test_answers_that_are_too_slow(self):
        _, found = self.run_lanes(self.open(), lambda count: 0.025)
        self.assertTrue(found["limited"])
        self.assertAlmostEqual(found["sent_ops_s"], 160, places=2)
        self.assertAlmostEqual(found["answered_ops_s"], 160, places=2)

    def test_the_rates_of_sending_and_of_answers_are_their_own(self):
        _, found = self.run_lanes(self.open(), lambda count: 0.001 if count == 1 else 0.012)
        self.assertAlmostEqual(found["sent_ops_s"], 192, places=3)
        self.assertAlmostEqual(found["answered_ops_s"], 4 * 255 / (255 / 48 + 0.011), places=3)

    def test_rotating_connections_keep_their_clock(self):
        case = p.Case("sequential", 64, 100)
        data, found = self.run_lanes(case, lambda count: 0.001, setup=0.001)
        self.assertEqual((len(data["connections"]), len(data["occupied"]), len(data["streams"])), (8, 2, 256))
        # The clocks start before the first connection here, and a setup within the lead delays nothing.
        self.assertEqual((min(row[2] for row in data["connections"]), found["latency_ns"]["lag"]["maximum"]), (-5_000_000, 0))
        # A setup longer than that does, and it shows.
        _, found = self.run_lanes(case, lambda count: 0.001, setup=0.012)
        self.assertEqual(found["latency_ns"]["lag"]["maximum"], 7_000_000)

    def test_the_connection_that_failed_is_named(self):
        with self.assertRaisesRegex(p.h.Failure, "4 of 4 connections failed"):
            with unittest.mock.patch.object(threading.Barrier, "wait", side_effect=threading.BrokenBarrierError):
                self.run_lanes(self.open(), lambda count: 0.001, fail=(2,))
        # The three connections that only waited for the one that failed are not causes.
        self.assertEqual(self.data["errors"], [["reset", "lane 2"]])

    def test_the_host_is_observed_outside_the_measured_time(self):
        """Once right before the clocks start and once right after they stop, for the CPUs of both sides."""
        steps, case = [], self.open()
        data = dict(server_cpus=[0, 1], client_cpus=[2, 3])
        load = unittest.mock.Mock(listeners=1, occupied=lambda: 0, settle=lambda count: 0)
        with unittest.mock.patch.object(p, "counters", lambda pid: steps.append("clock") or dict(wall_ns=0)), unittest.mock.patch.object(p.h, "Load", lambda *_, **__: load), \
                unittest.mock.patch.object(p, "taken", lambda cpus, groups: steps.append(sorted(cpus)) or len(steps)), unittest.mock.patch.object(p, "wait_until", lambda due: None), \
                unittest.mock.patch.object(p, "run_streams", lambda case, load, begin, data, cpus: begin()):
            p.exercise(1, 2, case, data, {2, 3})
        self.assertEqual((steps, data["host"]), ([[0, 1, 2, 3], "clock", "clock", [0, 1, 2, 3]], [1, 4]))

    def exercised(self, case=None, listeners=1, occupied=None, settle=None, silent=True, late=0):
        """One sample of nothing, with these sockets seen by the server."""
        case = case or p.Case("idle", 32, 100, idle=2)
        load = unittest.mock.Mock(listeners=listeners, occupied=lambda: case.idle if occupied is None else occupied, settle=settle or (lambda count: count))
        client = unittest.mock.MagicMock()
        client.__enter__.return_value.silent.return_value = silent
        data, begun = dict(server_cpus=[0], client_cpus=[1]), []
        clock = iter([dict(wall_ns=0), dict(wall_ns=late)])
        with unittest.mock.patch.object(p, "counters", lambda pid: next(clock)), unittest.mock.patch.object(p.h, "Load", lambda *_, **__: load), \
                unittest.mock.patch.object(p.h, "Client", lambda port: client), unittest.mock.patch.object(p, "taken", lambda *_: 0), \
                unittest.mock.patch.object(p, "wait_until", lambda due: None), \
                unittest.mock.patch.object(p, "run_streams", lambda case, load, begin, data, cpus: begun.append("origin_ns" in data) or case.persistent and begin()):
            p.exercise(1, 2, case, data, {1})
        return begun

    def test_sockets_that_do_not_belong_to_the_sample(self):
        """Connections that open anew have their clocks started before the first; those that stay open start them themselves."""
        self.assertEqual((self.exercised(), self.exercised(self.open())), ([True], [False]))
        for given, reason in ((dict(listeners=2), "only the listener"), (dict(occupied=1), "initial idle"), (dict(settle=lambda count: count - 1 if count else 0), "lost idle"),
                              (dict(silent=False), "lost idle"), (dict(late=time.monotonic_ns() + 10 ** 15), "stopped too late"), (dict(settle=lambda count: count or 1), "remain after")):
            with self.subTest(given), self.assertRaisesRegex(p.h.Failure, reason):
                self.exercised(**given)

    def closed(self, goaway=p.h.PROTOCOL_ERROR, ending="eof", error=None, occupied=4, settled=0):
        case = p.Case("closing", 1, 100, closing=4)
        client = unittest.mock.MagicMock(goaway=goaway, ending=ending, goaway_ns=1, ended_ns=2)
        client.__enter__.return_value = client
        client.offend.return_value = (0, error)
        data = dict(ends=[], occupied=[], cohorts=[])
        with unittest.mock.patch.object(p.h, "Client", lambda port: client), unittest.mock.patch.object(p, "wait_until", lambda due: 0):
            p.run_closes(case, unittest.mock.Mock(occupied=lambda: occupied, settle=lambda count: settled), 0, data)
        return data

    def test_a_cohort_ends_as_it_should(self):
        self.assertEqual({name: len(found) for name, found in self.closed().items()}, dict(ends=4, occupied=1, cohorts=1))
        for given, reason in ((dict(goaway=0), "close outcome"), (dict(ending="reset"), "close outcome"), (dict(error="reset"), "close outcome"),
                              (dict(occupied=3), "closing sockets"), (dict(settled=1), "previous cohort")):
            with self.subTest(given), self.assertRaisesRegex(p.h.Failure, reason):
                self.closed(**given)

    def sampled(self, queues=None, code=0, polled=None, mask=None, processes=None):
        """The frame of a sample around a stand-in for the server and for what is measured."""
        queue, now = dict(limit=8, waiting=0), [{0, 1, 2, 3}]
        queues, own = iter(queues or (queue, queue)), dict(pid=1, started=5, image="0" * 64, group=p.group_of())
        processes = iter([dict(own, **change) for change in processes or ({}, {})])
        server = unittest.mock.MagicMock(returncode=code, pid=1)
        server.__enter__.return_value = server
        server.poll.return_value, server.communicate.return_value = polled, (b"", None)
        found = {cpu: dict(physical_package_id="0", core_id=str(cpu)) for cpu in range(4)}
        with tempfile.TemporaryDirectory() as folder, unittest.mock.patch.object(p.os, "sched_setaffinity", lambda pid, cpus: now.__setitem__(0, set(cpus))), \
                unittest.mock.patch.object(p.os, "sched_getaffinity", lambda pid: now[0] if len(now[0]) == 4 or mask is None else mask), \
                unittest.mock.patch.object(p, "topology", lambda cpus: found), unittest.mock.patch.object(p.subprocess, "Popen", lambda *_, **__: server), \
                unittest.mock.patch.object(p, "observed_affinity", lambda pid, cpus: [sorted(cpus)]), unittest.mock.patch.object(p, "exercise", lambda *_: None), \
                unittest.mock.patch.object(p, "summarize", lambda *_: {}), unittest.mock.patch.object(p, "process", lambda pid: next(processes)), unittest.mock.patch.multiple(
                    p.h, kernel_counters=lambda: {}, kernel_change=lambda *_: {}, ready=lambda server: 1, observed_queue=lambda port: next(queues), memory_kib=lambda text: {}, create=True):
            return p.sample(Path("server"), self.open(), "split", Path(folder) / "log")["errors"]

    def test_a_sample_says_what_was_wrong_around_it(self):
        self.assertEqual(self.sampled(), [])
        full = dict(limit=8, waiting=1)
        for given, reason in ((dict(queues=[dict(limit=None)] * 2), "backlog unavailable"), (dict(queues=[dict(limit=8, waiting=0), full]), "queue changed"), (dict(mask={0}), "wrong client affinity"),
                              (dict(processes=[{}, dict(started=6)]), "another process"), (dict(processes=[{}, dict(image="1" * 64)]), "another process"), (dict(processes=[dict(group="other")] * 2), "another control group"),
                              (dict(code=1), "exit 1, running at the end"), (dict(polled=0), "exit 0, gone at the end")):
            with self.subTest(given):
                self.assertRegex(str(self.sampled(**given)), reason)

    def test_a_thread_on_another_cpu(self):
        with unittest.mock.patch.object(p.Path, "iterdir", lambda path: [Path("7"), Path("8")]), unittest.mock.patch.object(p.os, "sched_getaffinity", {7: {1, 0}, 8: {0, 1}}.get):
            self.assertEqual(p.observed_affinity(1, {0, 1}), [[0, 1], [0, 1]])
            with self.assertRaisesRegex(p.h.Failure, "affinity mismatch"):
                p.observed_affinity(1, {0})
        with unittest.mock.patch.object(p.Path, "iterdir", lambda path: []), self.assertRaisesRegex(p.h.Failure, "affinity mismatch"):
            p.observed_affinity(1, {0, 1})

    def test_blocked_connections_wait_for_their_credit(self):
        used = []
        with unittest.mock.patch.object(p, "block_window", lambda client: used.append("blocked")), \
                unittest.mock.patch.object(p, "unblock", lambda client, ids: used.append("credit") or client.responses(ids)):
            self.run_lanes(p.Case("credit", 32, 50, batch=8, blocked=True), lambda count: 0.001)
        self.assertEqual((used.count("blocked"), used.count("credit")), (32, 128))

    def test_the_streams_must_be_those_of_the_plan(self):
        """Each of them once, with its odd number on its connection, at its due time and in the order of time."""
        streams, last = "other streams than those", 1023

        def put(row, place, value):
            return lambda data: data["streams"][row].__setitem__(place, value)

        def moved(row, place, by):
            return lambda data: data["streams"][row].__setitem__(place, data["streams"][row][place] + by)

        def life(row, place, value):
            return lambda data: data["connections"][row].__setitem__(place, value)

        def swapped(first, second, places=slice(None)):
            def change(data):
                one, two = data["streams"][first], data["streams"][second]
                one[places], two[places] = two[places], one[places]
            return change

        def early(row):
            """A send at its due time that has not waited for the answer before it, or not long enough."""
            def change(data):
                before, own = data["streams"][row - 1], data["streams"][row]
                before[4:6] = [own[3] - 1_000, own[3] + 1_000] if before[0] == own[0] else before[4:6]
                own[4:6] = [own[3], own[3] + 2_000]
            return change
        opened, closed, eight = self.open(), p.Case("one", 64, 100), p.Case("eight", 64, 100, batch=8)
        for case, changes in (
                (opened, ((put(0, 0, 4), streams), (put(0, 0, -1), streams), (put(0, 1, 256), streams),
                          # Half of each of these is the number of the wave, so the metrics would be the same.
                          (put(0, 2, 0), streams), (put(1, 2, 2), streams), (put(last, 2, 510), streams), (put(0, 2, 3), streams), (put(0, 2, 513), streams), (put(0, 2, -1), streams),
                          (lambda data: data["streams"].__setitem__(0, data["streams"][1]), streams), (lambda data: data["streams"].pop(), "completed 1023 of 1024"),
                          (put(0, 3, 1), "schedule"), (moved(last, 4, -1), "schedule"), (moved(last, 5, -10 ** 9), "schedule"),
                          (swapped(3, 4, slice(3, 6)), "schedule"),
                          (early(5), "before the answer"), (lambda data: moved(5, 4, 3_000_000)(data) or moved(5, 5, 3_000_000)(data), "closer than the pace"),
                          (lambda data: data["connections"].pop(), "missing stream connection"), (life(0, 1, 4), "missing stream connection"), (life(1, 0, 0), "missing stream connection"),
                          (life(0, 3, 1), "before the answer"), (life(0, 2, 0), "opened before"), (lambda data: life(0, 4, data["streams"][255][5] - 1)(data), "after the end of its connection"))),
                (closed, ((put(0, 0, 4), streams), (put(0, 2, 0), streams), (put(0, 1, 32), streams), (early(5), "before the answer"), (life(0, 4, 0), "after the end of its connection"),
                          (lambda data: life(1, 2, data["connections"][0][4] - 1)(data), "opened before the one"), (lambda data: life(1, 3, data["streams"][32][4] + 1)(data), "before the answer"))),
                (eight, ((lambda data: data["streams"].__setitem__(0, data["streams"][1]), streams), (put(0, 2, 0), streams), (put(0, 2, 17), streams),
                         (lambda data: moved(3, 4, 1)(data), "before the answer")))):
            data, found = self.run_lanes(case, lambda count: 0.001)
            data["connections"].sort()
            data["streams"].sort(key=lambda row: row[0])
            self.assertEqual(p.summarize(case, data)["completed"], found["completed"])
            for number, (change, reason) in enumerate(changes):
                changed = copy.deepcopy(data)
                change(changed)
                with self.subTest(case=case.name, number=number), self.assertRaisesRegex(p.h.Failure, reason):
                    p.summarize(case, changed)

    def test_every_cohort_has_its_probe(self):
        case = p.Case("closing", 2, 100, closing=1)
        ends = [[wave, 0, 5, 6, None, 1, "eof"] for wave in range(2)]
        data = dict(host=HOST, interval=dict(wall_ns=case.window, server_ns=1, client_ns=1), origin_ns=0, finish_ns=case.window, ends=ends, cohorts=[[0, 1, 2, 3, 4, 5, 6]] * 2)
        self.assertEqual(p.summarize(case, data)["latency_ns"]["probe"]["count"], 2)
        with self.assertRaisesRegex(p.h.Failure, "missing probe"):
            p.summarize(case, dict(data, cohorts=data["cohorts"][:1]))

    def test_a_lane_needs_its_cpus_and_its_sockets(self):
        with self.assertRaisesRegex(p.h.Failure, "connections failed"):
            self.run_lanes(self.open(), lambda count: 0.001, cpus={999})
        self.assertIn("wrong worker CPU placement", str(self.data["errors"]))
        with self.assertRaisesRegex(p.h.Failure, "connections failed"):
            self.run_lanes(self.open(), lambda count: 0.001, seen=3)
        self.assertIn("expected 4 sockets, saw 3", str(self.data["errors"]))

    def test_cpu_is_of_the_right_process(self):
        _, found = self.run_lanes(self.open(), lambda count: 0.001)
        self.assertEqual((found["server_us"], found["client_us"]), (2 * 10 ** 8 / 1024 / 1000, 10 ** 8 / 1024 / 1000))
        self.assertAlmostEqual(found["completed_ops_s"], 1024 * p.SECOND / (self.open().window + 5_000_000))


class Host(unittest.TestCase):
    """What the host allows and takes. What it doesn't show is called unavailable, and is never a zero."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "a" / "b").mkdir(parents=True)
        self.process = self.root / "process"

    def groups(self, text):
        self.process.write_text(text)
        return p.control_groups(self.process, self.root)

    def test_the_groups_from_the_own_one_to_the_root(self):
        self.assertEqual(self.groups("0::/a/b\n"), [self.root / "a/b", self.root / "a", self.root])
        self.assertEqual(self.groups("0::/\n"), [self.root])
        for text in ("", "4:cpu:/a\n", "0::/../a\n", "0::/a\n0::/b\n"):
            self.assertEqual(self.groups(text), [], text)
        self.assertEqual(p.control_groups(self.root / "absent", self.root), [])

    def test_quota_and_cpus_of_each_group(self):
        (self.root / "a" / "cpu.max").write_text("150000 100000\n")
        (self.root / "a" / "cpuset.cpus.effective").write_text("0-2\n")
        (self.root / "a" / "b" / "cpu.max").write_text("\n")
        nothing = dict.fromkeys(p.LIMITS, "unavailable")
        (self.root / "a" / "b" / "cgroup.controllers").write_text("\n")
        self.assertEqual(p.cpu_limits(self.groups("0::/a/b\n")), [nothing | {"cgroup.controllers": ""}, nothing | {"cpu.max": "150000 100000", "cpuset.cpus.effective": "0-2"}, nothing])
        self.assertEqual(p.cpu_limits([]), "unavailable")

    def test_the_time_that_the_host_took(self):
        stat = self.root / "stat"
        stat.write_text("cpu  9 9 9 9 9 9 9 99 0 0\ncpu0 1 2 3 4 5 6 7 8 9 10\ncpu1 1 2 3 4 5 6 7 80 9 10\ncpu2 1 2 3\nintr 5\n")
        (self.root / "a" / "cpu.stat").write_text("usage_usec 1\nnr_periods 5\nnr_throttled 4\nthrottled_usec 300\n")
        (self.root / "cpu.stat").write_text("usage_usec 1\nnr_periods 5\n")
        found = p.taken({1, 0, 2, 3}, self.groups("0::/a\n"), stat)
        self.assertEqual(found, dict(steal={"0": 8, "1": 80, "2": "unavailable", "3": "unavailable"}, throttled=[dict(nr_periods=5, nr_throttled=4, throttled_usec=300), "unavailable"]))
        self.assertEqual(p.taken({0}, [], self.root / "absent"), dict(steal={"0": "unavailable"}, throttled="unavailable"))

    def test_what_a_sample_lost(self):
        self.assertEqual(p.lost(*HOST), dict(stolen_ticks=3, throttled_periods=[1, "unavailable"]))
        self.assertEqual(p.lost(seen(), seen()), dict(stolen_ticks=0, throttled_periods=[0, "unavailable"]))
        hidden = seen()
        hidden["steal"]["1"] = p.UNAVAILABLE
        for pair in ((hidden, seen()), (seen(), hidden)):
            self.assertEqual(p.lost(*pair), dict(stolen_ticks="unavailable", throttled_periods=[0, "unavailable"]))
        self.assertEqual(p.lost(dict(seen(), steal={}), dict(seen(), steal={}))["stolen_ticks"], "unavailable")
        # Each group for itself: the periods of the inner one can be among those of the outer one. A group that is shown once is not known.
        two = [dict(seen(), throttled=[dict(nr_periods=9 + both, nr_throttled=own, throttled_usec=50) for own in (both, 2 * both)]) for both in (1, 2)]
        self.assertEqual(p.lost(*two)["throttled_periods"], [1, 2])
        for pair in ((two[0], dict(two[1], throttled=[two[1]["throttled"][0], p.UNAVAILABLE])), (seen(), dict(two[1], throttled=[dict(nr_periods=9, nr_throttled=9, throttled_usec=99)] * 2))):
            self.assertEqual(p.lost(*pair)["throttled_periods"][1], "unavailable")
        for pair in ((seen(), dict(seen(9), throttled=p.UNAVAILABLE)), (dict(seen(), throttled=p.UNAVAILABLE), seen(9))):
            self.assertEqual(p.lost(*pair), dict(stolen_ticks=9, throttled_periods="unavailable"))
        # A group or a CPU less in one of the two, and a counter that goes back, is no host that is not known but a wrong record.
        for pair, reason in (((two[0], dict(two[1], throttled=two[1]["throttled"][:1])), "other control groups"), ((dict(two[0], throttled=two[0]["throttled"][:1]), two[1]), "other control groups"),
                             ((seen(), dict(seen(), steal={"0": 9})), "other CPUs"), ((seen(1), seen()), "went back"), ((seen(0, 1), seen()), "went back"),
                             *(((seen(), dict(seen(), throttled=[dict(seen()["throttled"][0], **{name: 1}), p.UNAVAILABLE])), "went back") for name in p.THROTTLE)):
            with self.subTest(reason), self.assertRaisesRegex(p.h.Failure, reason):
                p.lost(*pair)

    def test_a_counter_goes_on_over_all_samples(self):
        """Each counter for itself, against its last known value, wherever that was."""
        def sample(*observed):
            return dict(host=observed)
        group = dict(nr_periods=9, nr_throttled=5, throttled_usec=50)
        for name in p.THROTTLE:
            less, known = dict(group, **{name: group[name] - 1}), {}
            p.going_on(sample(dict(steal={}, throttled=[p.UNAVAILABLE, group]), dict(steal={}, throttled=p.UNAVAILABLE)), known)
            self.assertEqual(known, {(1, key): value for key, value in group.items()})
            for hidden in (p.UNAVAILABLE, [group, p.UNAVAILABLE]):
                p.going_on(sample(dict(steal={}, throttled=hidden)), known)
            with self.subTest(name), self.assertRaisesRegex(p.h.Failure, "went back"):
                p.going_on(sample(dict(steal={}, throttled=[group, less])), known)
        for value in (True, 1.0, "1", None):
            for observed in (dict(steal={"0": value}, throttled=p.UNAVAILABLE), dict(steal={}, throttled=[dict(group, nr_periods=value)])):
                with self.subTest(value=value), self.assertRaises((p.h.Failure, TypeError)):
                    p.going_on(sample(observed), {})

    def test_a_group_that_cannot_be_seen_has_no_hash(self):
        with unittest.mock.patch.object(p, "known", lambda path: p.UNAVAILABLE):
            self.assertEqual(p.group_of(), p.UNAVAILABLE)

    def test_the_limits_that_hold(self):
        none = p.UNAVAILABLE

        def group(quota, cpus=none, controllers="cpuset cpu io", kind="domain"):
            return {"cpu.max": quota, "cpuset.cpus.effective": cpus, "cgroup.type": kind, "cgroup.controllers": controllers}

        def root(cpus=none):
            return group(none, cpus, kind=none)
        for limits, quota, cpus in (
                ([group("max 100000", "0-1"), group("150000 100000", "0-3"), group("400000 100000"), root("0-7")], 1.5, "0-1"), ([group("max 100000"), root("0-3")], "max", "0-3"), ([root("0-3")], "max", "0-3"),
                ([group("100000 100000"), group("50000 100000"), root()], 0.5, none),
                # Without its file a group has no quota only if it can have none.
                ([group("100000 100000"), group(none, controllers="io pids"), root()], 1.0, none), ([group(none, controllers=""), group("100000 100000"), root()], 1.0, none), ([group("100000 100000"), group(none), root()], none, none), ([group("100000 100000"), group(none, controllers=none), root()], none, none),
                # What is above the last group that can be seen is not known, whatever that one says.
                *(([group("100000 100000", "0"), top], none, "0") for top in (group("max 100000"), group("50000 100000"), group(none), group(none, controllers="io"), group(none, controllers=none, kind=none))),
                ([group("max 100000", "0-3")], none, "0-3"), ([group(none, controllers=none, kind=none)], none, none), (none, none, none)):
            with self.subTest(limits):
                self.assertEqual(p.tightest(limits), dict(quota_cpus=quota, cpus=cpus))
        self.assertEqual(p.cpus_of("0-3,8,10-11"), {0, 1, 2, 3, 8, 10, 11})

    def test_a_process_and_what_it_runs(self):
        with p.subprocess.Popen([p.sys.executable, "-I", "-c", "input()"], stdin=p.subprocess.PIPE) as child, p.subprocess.Popen([p.sys.executable, "-I", "-c", "input()"], stdin=p.subprocess.PIPE) as other:
            # A process that has not started its program yet still runs that of its parent, which here is the same file.
            first, again, second = p.process(child.pid), p.process(child.pid), p.process(other.pid)
            for one in (child, other):
                one.communicate(b"\n")
        self.assertEqual((first, first["pid"], first["image"], first["group"]), (again, child.pid, p.sha256(p.sys.executable), p.group_of()))
        self.assertNotEqual((first["pid"], first["started"]), (second["pid"], second["started"]))
        self.assertRegex(first["group"], "^([0-9a-f]{64}|unavailable)$")

    def test_it_is_the_other_process_that_is_described(self):
        """A program that is not the one of these tests, in a control group that is not theirs."""
        program = Path(p.shutil.which("cat")).resolve()
        with p.subprocess.Popen([program], stdin=p.subprocess.PIPE) as child:
            groups = {f"/proc/{child.pid}/cgroup": "0::/theirs", "/proc/self/cgroup": "0::/ours"}
            with unittest.mock.patch.object(p, "known", groups.get):
                found, ours, limit = p.process(child.pid), p.group_of(), time.monotonic() + 10
                while found["image"] == p.sha256(p.sys.executable) and time.monotonic() < limit:
                    found = p.process(child.pid)
                self.assertEqual((found["pid"], found["image"], found["group"]), (child.pid, p.sha256(program), p.group_of(child.pid)))
            child.communicate(b"")
        self.assertNotEqual(found["group"], ours)
        # A hash of the path alone could be found again by trying every user.
        self.assertNotIn(found["group"], [hashlib.sha256(text).hexdigest() for text in (b"0::/theirs", b"0::/theirs\n")])

    def test_an_error_does_not_have_a_path(self):
        private = "/home/somebody/server"
        for error, text in ((FileNotFoundError(2, "No such file or directory", private), "No such file or directory"), (p.subprocess.TimeoutExpired([private], 10), "no end after 10 s"),
                            (ConnectionResetError("lane 2"), "lane 2"), (p.h.Failure("wrong body"), "wrong body")):
            self.assertEqual(p.said(error), [p.h.kind_of(error), text])

    def test_the_name_of_somebodys_machine_is_not_kept(self):
        for where, name in (("github-hosted", "GitHub Actions 7"), ("self-hosted", "unavailable"), (None, "unavailable")):
            with unittest.mock.patch.dict(os.environ, dict(RUNNER_NAME="GitHub Actions 7", **dict(RUNNER_ENVIRONMENT=where) if where else {}), clear=True):
                self.assertEqual((p.runner()["RUNNER_NAME"], p.runner()["RUNNER_ENVIRONMENT"]), (name, where or "unavailable"))

    def test_the_kind_of_processor(self):
        text = "processor\t: 0\nvendor_id\t: AuthenticAMD\ncpu family\t: 25\nmodel\t\t: 1\nmodel name\t: AMD EPYC 7763\n\nprocessor\t: 1\nstepping\t: 9\n"
        self.assertEqual(p.machine(text), {"vendor_id": "AuthenticAMD", "cpu family": "25", "model": "1", "model name": "AMD EPYC 7763", "stepping": "unavailable", "microcode": "unavailable"})

    def test_this_host(self):
        """The real files of the machine that runs the tests."""
        cpus = os.sched_getaffinity(0)
        self.assertEqual(len(p.control_groups()), len(p.place()["cpu_limits"]) if p.place()["cpu_limits"] != p.UNAVAILABLE else 0)
        first, last = p.taken(cpus, p.control_groups()), p.taken(cpus, p.control_groups())
        self.assertEqual(set(first["steal"]), set(map(str, cpus)))
        self.assertTrue(all(type(value) is int for value in first["steal"].values()))
        self.assertGreaterEqual(p.lost(first, last)["stolen_ticks"], 0)

    def test_placements_follow_the_cores(self):
        self.assertEqual(p.placements(PLACES), {"shared": ({0, 1, 2, 3},) * 2, "split": ({0, 1}, {2, 3})})
        apart = {cpu: dict(found, core_id=str(cpu % 2)) for cpu, found in PLACES.items()}
        self.assertEqual(p.placements(apart)["split"], ({0, 2}, {1, 3}))
        for wrong, reason in (({cpu: PLACES[cpu] for cpu in range(3)}, "exactly four"), ({cpu: dict(found, core_id=str(min(cpu, 1))) for cpu, found in PLACES.items()}, "cannot separate"),
                              ({cpu: dict(found, core_id="0") for cpu, found in PLACES.items()}, "cannot separate")):
            with self.assertRaisesRegex(p.h.Failure, reason):
                p.placements(wrong)


class Records(unittest.TestCase):
    change = image = None

    def setUp(self):
        self.enterContext(unittest.mock.patch.object(p, "LIFETIME", 128))
        self.enterContext(unittest.mock.patch.dict(p.PERCENTILES, {99: 20, 99.9: 20}))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.groups = [self.root / "own", self.root]
        self.groups[0].mkdir()
        (self.root / "own" / "cpu.max").write_text("400000 100000\n")
        (self.root / "own" / "cgroup.type").write_text("domain\n")
        (self.root / "cgroup.controllers").write_text("cpuset cpu\n")
        (self.root / "cpuset.cpus.effective").write_text("0-3\n")

    host = staticmethod(Schedule.host)

    def fake(self, directory, bad=None, servers=1):
        """The whole command with four small samples for each cell instead of real ones."""
        rows, self.count = iter(Schedule.open_rows(self)), -1
        binaries = [directory / f"server-{number}" for number in range(servers)]
        for binary in binaries:
            binary.write_bytes(b"server")
        if self.change == "one of four":
            binary.write_bytes(b"other")

        def sample(path, case, placement, log):
            self.assertEqual(Path(path).read_bytes(), b"server")
            row = next(rows)
            arms.append(row["arm"])
            self.assertEqual((row["placement"], Path(path).name), (placement, row["arm"]))
            number = self.count = self.count + 1
            if number == bad:
                return dict(case=row["case"], placement=placement, errors=[["reset", "lane 2"], ["Failure", "1 of 4 connections failed"]])
            if self.change == number:
                (directory / "out-copies" / arms[-1]).write_bytes(b"other")
            # The clock of the host goes on too.
            began = (number + 1) * 10 ** 12
            row["data"].update(origin_ns=began, finish_ns=began + row["data"]["finish_ns"])
            before = dict(wall_ns=began - 5_000_000, server_ns=2, client_ns=3 + number * 10 ** 9, ticks=1)
            process = dict(pid=100 + number, started=7 + number, image=self.image or p.sha256(path), group=p.group_of())
            server_cpus, client_cpus = map(sorted, p.placements(PLACES)[placement])
            return dict(row["data"], case=row["case"], placement=placement, errors=[], alive=True, exit=0, process=[process] * 2, server_cpus=server_cpus, client_cpus=client_cpus, affinity_before=[server_cpus] * 2,
                        affinity_after=[server_cpus] * 2, before=before, after={name: value + before[name] for name, value in row["data"]["interval"].items()}, metrics=p.summarize(row["plan"], row["data"]))

        arms = []
        note = directory / "note"
        note.write_text("server commit=abc\n")
        with unittest.mock.patch.object(p, "sample", sample), contextlib.redirect_stdout(io.StringIO()) as output, \
                unittest.mock.patch.object(p, "topology", lambda cpus: PLACES), unittest.mock.patch.object(p.os, "sched_getaffinity", lambda pid: {0, 1, 2, 3}), \
                unittest.mock.patch.object(p, "control_groups", lambda: self.groups):
            p.main(["--persistent", "--provenance", str(note), *map(str, binaries), str(directory / "out")])
        return json.loads(output.getvalue().splitlines()[-1])

    def test_the_whole_command(self):
        with tempfile.TemporaryDirectory() as name:
            self.fake(Path(name))
            out = Path(name) / "out"
            meta = json.loads((out / "metadata.json").read_text())
            self.assertEqual(meta["binaries"], {arm: hashlib.sha256(b"server").hexdigest() for arm in p.COPIES})
            self.assertEqual((meta["declared"], meta["topology"], len(meta["plan"])), ({"server commit": "abc"}, {str(cpu): found for cpu, found in PLACES.items()}, 66))
            self.assertEqual((meta["servers_given"], set(meta["run"]), set(meta["machine"])), (1, {"GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "RUNNER_NAME", "RUNNER_ENVIRONMENT", "ImageOS", "ImageVersion"}, set(p.machine(""))))
            self.assertEqual(meta["cpu_limits"], [{"cpu.max": "400000 100000", "cpuset.cpus.effective": "unavailable", "cgroup.type": "domain", "cgroup.controllers": "unavailable"},
                                                  {"cpu.max": "unavailable", "cpuset.cpus.effective": "0-3", "cgroup.type": "unavailable", "cgroup.controllers": "cpuset cpu"}])
            self.assertEqual(meta["kernel"][0], os.uname().release)
            self.assertEqual(len((out / "samples.jsonl").read_text().splitlines()), 66)
            self.assertEqual((out / "summary.md").read_text().count("| no |"), 64)

    def test_a_host_that_shows_nothing(self):
        """The whole command with small samples, whose host has none of the files. That stays `unavailable` up to the replay."""
        self.groups, absent = [], self.root / "absent"
        self.host = lambda number: [p.taken({0, 1, 2, 3}, self.groups, absent)] * 2
        with tempfile.TemporaryDirectory() as name, unittest.mock.patch.object(p, "group_of", lambda pid="self": p.UNAVAILABLE):
            found = self.fake(Path(name))
            out = Path(name) / "out"
            self.assertTrue((out / "end.json").is_file())
            rows, text = [json.loads(line) for line in (out / "samples.jsonl").read_text().splitlines()], (out / "summary.md").read_text()
        self.assertEqual({(row["metrics"]["stolen_ticks"], row["metrics"]["throttled_periods"]) for row in rows}, {("unavailable",) * 2})
        self.assertEqual(text.count("| unavailable | unavailable | no |"), 64)
        self.assertEqual((found["samples_with_something_unavailable"], found["same_control_group"], found["tightest_limits"]),
                         (dict(stolen_ticks=66, throttled_periods=66), "unavailable", dict(quota_cpus="unavailable", cpus="unavailable")))

    def test_another_program_than_the_file(self):
        self.image = "0" * 64
        with tempfile.TemporaryDirectory() as name, self.assertRaisesRegex(p.h.Failure, "sample 0 did not run the original server"):
            self.fake(Path(name))

    def test_a_failed_sample_is_in_the_summary(self):
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaisesRegex(p.h.Failure, "invalid sample 40"):
                self.fake(Path(name), bad=40)
            text = (Path(name) / "out" / "summary.md").read_text()
        self.assertEqual((text.count("| no |"), text.count("| failed: reset: lane 2; Failure: 1 of 4 connections failed |")), (38, 1))
        self.assertEqual(text.count("incomplete: "), 4)

    def test_a_changed_server_stops_the_run(self):
        """During any sample, the last one included. A copy that isn't the original is refused before anything runs."""
        for self.change in (0, 9, 65):
            with self.subTest(self.change), tempfile.TemporaryDirectory() as name:
                with self.assertRaisesRegex(p.h.Failure, "copy-. is not the original server"):
                    self.fake(Path(name))
                self.assertEqual((self.count, len((Path(name) / "out" / "samples.jsonl").read_text().splitlines())), (self.change, self.change + 1))
        self.change = None
        with tempfile.TemporaryDirectory() as name, unittest.mock.patch.object(p.shutil, "copy", lambda path, to: to.write_bytes(b"other") and to):
            with self.assertRaisesRegex(p.h.Failure, "copy-1 is not the original server"):
                self.fake(Path(name))
            self.assertFalse((Path(name) / "out").exists())

    def test_a_run_whose_server_changed_at_the_end_is_not_replayed(self):
        """All samples are there without an error, and still the run did not end."""
        self.change = 65
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaisesRegex(p.h.Failure, "is not the original server"):
                self.fake(Path(name))
            self.assertEqual(len((Path(name) / "out" / "samples.jsonl").read_text().splitlines()), 66)
            with self.assertRaisesRegex(p.h.Failure, "did not end"):
                p.replay(Path(name) / "out")

    def test_an_earlier_run_is_left_alone(self):
        with tempfile.TemporaryDirectory() as name:
            out = Path(name) / "out"
            out.mkdir()
            for file in ("samples.jsonl", "summary.md"):
                (out / file).write_text("earlier")
            with self.assertRaisesRegex(p.h.Failure, "exists already"):
                self.fake(Path(name))
            self.assertEqual({path.name: path.read_text() for path in out.iterdir()}, {"samples.jsonl": "earlier", "summary.md": "earlier"})
            self.assertFalse((Path(name) / "out-copies").exists())

    def test_a_copy_that_waits_is_checked_too(self):
        """A copy that changes while it is not the one in use."""
        with tempfile.TemporaryDirectory() as name:
            server, other, out = (Path(name) / part for part in ("server", "other", "out"))
            server.write_bytes(b"server")
            other.write_bytes(b"server")

            def sample(*_):
                other.write_bytes(b"new")
                return dict(errors=[], metrics={}, process=[dict(image=p.sha256(server))])

            with unittest.mock.patch.object(p, "sample", sample), contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(p.h.Failure, "copy-2 is not the original server"):
                p.run([(1, "shared", "copy-1", p.Case("warm", 32, 100))], {"copy-1": server, "copy-2": other}, out, p.sha256(server))

    def test_four_servers_must_be_one_and_the_same(self):
        with tempfile.TemporaryDirectory() as name:
            self.assertEqual(self.fake(Path(name), servers=4)["servers_given"], 4)
        self.change = "one of four"
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaisesRegex(p.h.Failure, "not one and the same"):
                self.fake(Path(name), servers=4)
            self.assertFalse((Path(name) / "out").exists())

    def test_the_command_line(self):
        for words in (["one"], ["a", "b", "c", "d", "out"], ["--persistent", "a", "b", "out"], ["--persistent", "out"], ["a", "b", "out"], ["--replay", "a", "out"], ["--replay", "--persistent", "out"]):
            with self.subTest(words), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                p.main(words)

    def test_the_calibration_runs_the_one_server_itself(self):
        with tempfile.TemporaryDirectory() as folder, unittest.mock.patch.object(p, "run") as run:
            server = Path(folder).resolve() / "server"
            server.write_bytes(b"server")
            p.main([str(server), str(server.with_name("out"))])
        plan, binaries, directory, original, declared = run.call_args.args
        self.assertEqual((len(plan), binaries, directory, original, declared), (76, {"ordinary": server}, server.with_name("out"), hashlib.sha256(b"server").hexdigest(), {}))

    def test_only_the_whole_planned_run_is_accepted(self):
        """Each change of a run's files is refused for its own reason."""
        with tempfile.TemporaryDirectory() as name:
            first = self.fake(Path(name))
            out = Path(name) / "out"
            with contextlib.redirect_stdout(io.StringIO()) as output:
                p.main(["--replay", str(out)])
            self.assertEqual(json.loads(output.getvalue()), first)
            self.assertEqual(first["samples_sha256"], p.sha256(out / "samples.jsonl"))
            meta, rows, text = json.loads((out / "metadata.json").read_text()), [json.loads(line) for line in (out / "samples.jsonl").read_text().splitlines()], (out / "summary.md").read_text()
            end, samples = json.loads((out / "end.json").read_text()), p.sha256(out / "samples.jsonl")
            for gone in ("end.json",):
                (out / gone).unlink()
                with self.assertRaisesRegex(p.h.Failure, "did not end"):
                    p.replay(out)
        self.assertEqual((first["samples_with_something_unavailable"], first["same_control_group"], first["tightest_limits"]), (dict(stolen_ticks=0, throttled_periods=66), True, dict(quota_cpus=4.0, cpus="0-3")))
        self.assertEqual((first["samples"], first["streams"], first["server"], first["servers_given"]), (66, 32 * 128 * (4 + 16), hashlib.sha256(b"server").hexdigest(), 1))
        self.assertEqual(p.accept(meta, rows, text, end, samples), {key: value for key, value in first.items() if key != "samples_sha256"})

        def row(change):
            return lambda meta, rows: change(rows[2])

        def update(**new):
            return row(lambda found: found.update(new))

        def shorter(place):
            """The clocks stop before the last connection is closed, or right behind it and before the end of the window."""
            def change(found):
                last = found["origin_ns"] + max(row[4] for row in found["connections"])
                found.update(finish_ns=last - 1 if place == "finish" else last)
                wall = last if place == "window" else found["after"]["wall_ns"]
                if place == "window":
                    self.assertLess(last - found["origin_ns"], p.Case(**found["case"]).window)
                found["after"]["wall_ns"], found["interval"]["wall_ns"] = wall, wall - found["before"]["wall_ns"]
            return row(change)

        def longer(finish_ns=0, after=0):
            """The clocks go on for so many seconds, which makes the processes look less busy."""
            def change(found):
                found["finish_ns"] += finish_ns * p.SECOND
                found["after"]["wall_ns"] = max(found["after"]["wall_ns"], found["finish_ns"]) + after * p.SECOND
                found["interval"]["wall_ns"] = found["after"]["wall_ns"] - found["before"]["wall_ns"]
            return row(change)

        def used(**new):
            def change(found):
                for name, value in new.items():
                    found["interval"][name], found["after"][name] = value, found["before"][name] + value
            return row(change)

        def hidden_then_back(meta, rows):
            rows[3] = copy.deepcopy(rows[3])
            for part in rows[2]["host"]:
                part["steal"]["0"] = p.UNAVAILABLE
            for part in rows[3]["host"]:
                part["steal"]["0"] = 1

        for change, reason in (
                (lambda meta, rows: meta["client"].update({"h2_paced.py": "0" * 64}), "client that measured"),
                (lambda meta, rows: meta["plan"].pop(), "another plan"),
                (lambda meta, rows: meta["plan"][5][3].update(hz=49), "another plan"),
                (lambda meta, rows: meta["binaries"].update({"copy-3": "0" * 64}), "not one and the same"),
                (lambda meta, rows: meta["binaries"].pop("copy-3"), "not one and the same"),
                (lambda meta, rows: meta.update(original="0" * 64), "not one and the same"),
                (lambda meta, rows: meta.update(original="x", binaries=dict.fromkeys(p.COPIES, "x")), "not one and the same"),
                (lambda meta, rows: rows.pop(), "65 of 66 samples"),
                (lambda meta, rows: rows.append(rows[5]), "67 of 66 samples"),
                (lambda meta, rows: rows.__setitem__(3, rows[2]), "sample 3 is not that of the plan"),
                *((update(**new), "sample 2 is not that of the plan") for new in (dict(sequence=3), dict(repetition=2), dict(placement="other"), dict(arm="copy-9"), dict(case=dict(rows[2]["case"], hz=49)))),
                *((update(**new), "sample 2 failed") for new in (dict(errors=[["reset", ""]]), dict(alive=False), dict(exit=1))),
                *((update(**new), "sample 2 ran on other CPUs") for new in (dict(server_cpus=[0]), dict(client_cpus=[0]), dict(affinity_before=[]), dict(affinity_before=[[0]]), dict(affinity_after=[]), dict(affinity_after=[[0]]))),
                (row(lambda found: found["after"].update(server_ns=5)), "another interval"),
                (update(host=[rows[2]["host"][0]] * 2), "other metrics"),
                (update(host=[seen(), seen(3, 1)]), "went back"), (row(lambda found: found["host"][1]["throttled"].pop()), "what the host took"), (update(host=[dict(seen(), throttled=p.UNAVAILABLE)] * 2), "what the host took"),
                (row(lambda found: [part["throttled"].pop() for part in found["host"]]), "what the host took"),
                (row(lambda found: found["process"].pop()), "another program or process"), *((row(lambda found, new=new: found["process"][1].update(new)), "another program or process") for new in (dict(pid=9), dict(started=99), dict(image="0" * 64), dict(group="x"))),
                *((row(lambda found, new=new: [part.update(new) for part in found["process"]]), "another program or process") for new in (dict(image="0" * 64), dict(group="x"), dict(group=p.UNAVAILABLE))),
                (update(process=rows[1]["process"]), "of one process"), (lambda meta, rows: meta.update(group="0" * 64), "another control group"),
                (row(lambda found: [found[part].update(wall_ns=found[part]["wall_ns"] - 10 ** 12) for part in ("before", "after")] and found.update(origin_ns=found["origin_ns"] - 10 ** 12, finish_ns=found["finish_ns"] - 10 ** 12)), "began before"),
                (lambda meta, rows: meta.update(affinity=[0, 1, 2]), "topology"), (lambda meta, rows: meta["topology"].pop("3"), "topology"), (lambda meta, rows: meta["cpu_limits"][1].update({"cpuset.cpus.effective": "0-2"}), "control group does not"),
                (lambda meta, rows: meta["cpu_limits"].pop(0), "what the host took"),
                *((update(host=host), "what the host took") for host in ([dict(seen(), steal={})] * 2, [seen(6, 2)] * 3)),
                *((update(**new), "another listener queue") for new in (dict(queue=dict(limit=1, waiting=0)), dict(queue=dict(limit=None), queue_after=dict(limit=None)))),
                *((update(**new), "connections open") for new in (dict(idle_before=1), dict(idle_after=1), dict(idle_before=1, idle_after=1), dict(occupied=[3]), dict(occupied=[]))),
                *((row(lambda found, new=new: found["connections"].__setitem__(1, new)), reason) for new, reason in (
                    ([0, 0, -2, -1, 2], "missing stream connection"), ([1, 9, -2, -1, 2], "missing stream connection"), ([1, 0, -5_000_000, -7_000_000, rows[2]["connections"][1][4]], "opened before"),
                    ([1, 0, -7_000_000, -5_000_000, -3], "after the end"), ([1, 0, -7_000_000, -4_999_999, rows[2]["connections"][1][4]], "opened at another time"), ([1, 0, -10 ** 12, -5_000_000, rows[2]["connections"][1][4]], "opened at another time"))),
                (row(lambda found: found["connections"].pop()), "missing stream connection"), (row(lambda found: found["streams"][0].__setitem__(2, 0)), "other streams"),
                *((update(**new), "ended before") for new in (dict(finish_ns=rows[2]["origin_ns"]), dict(origin_ns=rows[2]["origin_ns"] + 1), dict(origin_ns=rows[2]["origin_ns"] - 1))),
                (row(lambda found: [found[name].update(wall_ns=found[name]["wall_ns"] - 1) for name in ("before", "after")]), "ended before"),
                *((shorter(place), "ended before") for place in ("finish", "window")), (row(lambda found: found.update(finish_ns=found["after"]["wall_ns"] + 1)), "ended before"), (longer(finish_ns=6), "measured for longer"),
                *((lambda meta, rows, ticks=ticks: meta.update(ticks=ticks), "no kernel counts") for ticks in (0, 10 ** 9, "100", True)), (longer(after=2), "measured for longer"),
                *((used(**new), "no process can have") for new in (dict(server_ns=-1), dict(client_ns=-1), dict(ticks=-1), dict(ticks=1.5), dict(server_ns=1.5), dict(server_ns=10 ** 12), dict(client_ns=10 ** 12), dict(server_ns=8 * 10 ** 9, client_ns=8 * 10 ** 9), dict(ticks=10 ** 6))),
                (row(lambda found: [found[part].update(client_ns=found[part]["client_ns"] - 2 * 10 ** 9 + 10 ** 6) for part in ("before", "after")]), "began before"),
                *((row(lambda found, new=new: [part.update(new) for part in found["process"]]), "started before the one before it") for new in (dict(started=7), dict(pid=0), dict(pid=-4), dict(pid="9"))),
                (row(lambda found: found["streams"].__setitem__(slice(3, 5), found["streams"][4:2:-1])), "in another order"), (row(lambda found: found["connections"].reverse()), "in another order"),
                *((update(queue=queue, queue_after=queue), "queue that cannot be") for queue in (dict(limit=0, waiting=0), dict(limit=5, waiting=6), dict(limit=5, waiting=-1), dict(limit="5", waiting=0))),
                *((lambda meta, rows, new=new: meta.update(new), "does not name its boot") for new in (dict(boot="somebody"), dict(boot=7), dict(group="/user/somebody"), dict(boot=None))),
                (row(lambda found: found["host"][1]["steal"].update({"0": 10 ** 8})), "lost more time"), (row(lambda found: [part["throttled"][0].update(nr_periods=20) for part in found["host"]]), "lost more time"),
                # A counter is compared with its last known value, also over a sample that does not have it, and at the end of the one before.
                (update(host=[seen(5, 2), seen(12, 3)]), "went back"), (update(host=[seen(9, 2), seen(8, 3)]), "went back"), (hidden_then_back, "went back"), (update(host=[seen(-60, 2), seen(12, 3)]), "went back"),
                (row(lambda found: found["metrics"].update(completed_ops_s=1)), "other metrics"),
                (row(lambda found: found["streams"][7].__setitem__(5, found["streams"][7][5] + 10 ** 6)), "other metrics"),
                (row(lambda found: [stream.__setitem__(0, 4) for stream in found["streams"] if stream[0] == 0]), "other streams"),
                (row(lambda found: found["streams"].__setitem__(7, found["streams"][6])), "other streams"), (row(lambda found: found["streams"].insert(7, list(found["streams"][6]))), "other streams|completed 513 of 512"),
                (row(lambda found: found["streams"].pop()), "completed 511 of 512")):
            changed = copy.deepcopy(meta), [copy.deepcopy(row) if number == 2 else row for number, row in enumerate(rows)]
            change(*changed)
            # The end speaks of the servers as changed, so that the change is refused for its own reason.
            # The metrics and the order are those of the changed record, so that nothing but its values can give it away.
            if reason not in ("other metrics", "in another order"):
                for own in changed[1][2:4]:
                    with contextlib.suppress(p.h.Failure, KeyError, TypeError, ValueError):
                        own.update(p.by_end(own))
                        own["metrics"] = json.loads(json.dumps(p.summarize(p.Case(**own["case"]), own)))
            with self.subTest(reason), self.assertRaisesRegex(p.h.Failure, reason):
                p.accept(*changed, text, dict(end, binaries=changed[0]["binaries"], **{name: changed[0][name] for name in ("boot", "group", "cpu_limits", "affinity")}), samples)
        for wrong in (dict(end, samples_sha256="0" * 64), dict(end, binaries=dict(end["binaries"], **{"copy-2": "0" * 64})), dict(end, boot="another"), dict(end, group="x"), dict(end, cpu_limits=[]), dict(end, affinity=[0]), {}):
            with self.assertRaisesRegex(p.h.Failure, "did not end with these"):
                p.accept(meta, rows, text, wrong, samples)
        with self.assertRaisesRegex(p.h.Failure, "another summary"):
            p.accept(meta, rows, text.replace("| no |", "| yes |", 1), end, samples)
