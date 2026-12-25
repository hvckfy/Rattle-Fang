import contextlib
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import unittest.mock

import h2_paced as p


class Schedule(unittest.TestCase):
    def test_full_ladder(self):
        plan = list(p.calibration())
        self.assertEqual(len(plan), 76)
        for _, _, arm, case in plan:
            self.assertEqual(arm, "ordinary")
            case.check()
        self.assertEqual({(rep, placement) for rep, placement, _, _ in plan},
                         {(rep, placement) for rep in (1, 2) for placement in ("shared", "split")})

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

    def open_rows(self):
        """What a run would record, with one value for each sample."""
        rows = []
        for rep, placement, arm, case in p.persistent():
            case = p.Case(case.name, 64, 48, persistent=True, staggered=True, lanes=case.lanes) if rep else case
            copy = p.COPIES.index(arm)
            # The second of the four samples is the slowest one. The lateness differs from copy to copy.
            slow, late = 1000000 * ((1, 2, 10, 1, 3)[rep] + 10 * copy), 200000 * (copy + 1)
            streams = [[lane, first, 2 * i + 1, (first + i) * case.period + case.offset(lane), (first + i) * case.period + case.offset(lane) + late, (first + i) * case.period + case.offset(lane) + late + slow]
                       for lane in range(case.lanes) for first in range(0, case.waves, case.length) for i in range(case.length)]
            data = dict(interval=dict(wall_ns=case.window, server_ns=10 ** 8, client_ns=10 ** 8), origin_ns=0, finish_ns=case.window, streams=streams,
                        connections=[[lane, first, 0, 1, 2] for lane in range(case.lanes) for first in range(0, case.waves, case.length)])
            rows.append(dict(streams=streams, errors=[], repetition=rep, placement=placement, arm=arm, case=p.asdict(case), data=data, plan=case))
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
        # The samples of the first copy took 2, 10, 1 and 3 ms, and those of the others 10, 20 and 30 ms more.
        self.assertEqual(text.count("| send to response P99 ms, median of four samples | 2.500, 12.500, 22.500, 32.500 | 1200.00% | 0, 0, 0, 0 |"), 4)
        self.assertEqual(text.count("| send to response P99.9 ms, four samples together | 10.000, 20.000, 30.000, 40.000 | 300.00% | 0, 0, 0, 0 |"), 4)
        self.assertEqual(text.count("| late start P99.9 ms, four samples together | 0.200, 0.400, 0.600, 0.800 | 300.00% |"), 4)
        self.assertEqual(text.count("| due time to response P99.9 ms, four samples together | 10.200, 20.400, 30.600, 40.800 | 300.00% |"), 4)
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
        data = dict(interval=interval, origin_ns=0, finish_ns=32 * case.period,
                    streams=[[lane, 0, 2 * i + 1, i * case.period, i * case.period + 100, i * case.period + 900]
                             for lane in range(4) for i in range(32)], connections=[[lane, 0, 0, 1, 2] for lane in range(4)])
        metrics = p.summarize(case, data)
        self.assertFalse(metrics["limited"])
        self.assertEqual(metrics["latency_ns"]["scheduled"]["p50"], 900)
        self.assertEqual(metrics["latency_ns"]["stream"]["p50"], 800)
        interval["client_ns"] += 1
        self.assertTrue(p.summarize(case, data)["client_saturated"])
        interval["client_ns"] = 1
        for r in data["streams"][:2]:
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

    def run_lanes(self, case, answer, setup=0.02, fail=()):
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

        load = unittest.mock.Mock(port=1, settle=lambda count: count)
        data = dict(occupied=[], streams=[], connections=[], errors=[])

        def begin():
            now = clock.monotonic_ns()
            data.update(before=dict(wall_ns=now), origin_ns=now + 5_000_000)

        if not case.persistent:
            begin()
        with unittest.mock.patch.object(p, "time", clock), unittest.mock.patch.object(p.h, "Client", Client):
            p.run_streams(case, load, begin, data, os.sched_getaffinity(0))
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

    def test_cpu_is_of_the_right_process(self):
        _, found = self.run_lanes(self.open(), lambda count: 0.001)
        self.assertEqual((found["server_us"], found["client_us"]), (2 * 10 ** 8 / 1024 / 1000, 10 ** 8 / 1024 / 1000))
        self.assertAlmostEqual(found["completed_ops_s"], 1024 * p.SECOND / (self.open().window + 5_000_000))


class Records(unittest.TestCase):
    def fake(self, directory, bad=None):
        """The whole command with four small samples for each cell instead of real ones."""
        rows = iter(Schedule.open_rows(self))
        binary = directory / "server"
        binary.write_bytes(b"server")

        def sample(path, case, placement, log):
            self.assertEqual(Path(path).read_bytes(), b"server")
            row = next(rows)
            self.assertEqual((row["placement"], Path(path).name), (placement, row["arm"]))
            number = self.count = getattr(self, "count", -1) + 1
            if number == bad:
                return dict(case=row["case"], placement=placement, errors=[["reset", "lane 2"], ["Failure", "1 of 4 connections failed"]])
            if number == 9 and self.change:
                (directory / "out-copies" / "copy-1").write_bytes(b"other")
            return dict(case=row["case"], placement=placement, errors=[], streams=row["streams"], metrics=p.summarize(row["plan"], row["data"]))

        note = directory / "note"
        note.write_text("server commit=abc\n")
        with unittest.mock.patch.object(p, "sample", sample), unittest.mock.patch.dict(p.PERCENTILES, {99: 20, 99.9: 20}), contextlib.redirect_stdout(io.StringIO()), \
                unittest.mock.patch.object(p, "topology", lambda cpus: {0: {"core_id": "0"}}):
            p.main(["--persistent", "--provenance", str(note), str(binary), str(directory / "out")])

    def test_the_whole_command(self):
        self.change = False
        with tempfile.TemporaryDirectory() as name:
            self.fake(Path(name))
            out = Path(name) / "out"
            meta = json.loads((out / "metadata.json").read_text())
            self.assertEqual(meta["binaries"], {arm: hashlib.sha256(b"server").hexdigest() for arm in p.COPIES})
            self.assertEqual((meta["declared"], meta["topology"], len(meta["plan"])), ({"server commit": "abc"}, {"0": {"core_id": "0"}}, 66))
            self.assertEqual(meta["kernel"][0], os.uname().release)
            self.assertEqual(len((out / "samples.jsonl").read_text().splitlines()), 66)
            self.assertEqual((out / "summary.md").read_text().count("| no |"), 64)

    def test_a_failed_sample_is_in_the_summary(self):
        self.change = False
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaisesRegex(p.h.Failure, "invalid sample 40"):
                self.fake(Path(name), bad=40)
            text = (Path(name) / "out" / "summary.md").read_text()
        self.assertEqual((text.count("| no |"), text.count("| failed: reset: lane 2; Failure: 1 of 4 connections failed |")), (38, 1))
        self.assertEqual(text.count("incomplete: "), 4)

    def test_a_changed_server_stops_the_run(self):
        self.change = True
        with tempfile.TemporaryDirectory() as name, self.assertRaisesRegex(p.h.Failure, "binary changed"):
            self.fake(Path(name))
