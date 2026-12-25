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
        for more in (dict(), dict(lanes=16), dict(waves=3072), dict(waves=12), dict(lanes=16, idle=48)):
            p.Case("good", **good | more).check()
        for more in (dict(hz=49), dict(waves=1025), dict(waves=1536), dict(lanes=8), dict(lanes=64), dict(lanes=16, idle=49), dict(persistent=False, waves=32), dict(batch=8)):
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
            slow = 1000000 * ((rep or 1) + 10 * p.COPIES.index(arm))
            streams = [[lane, first, 2 * i + 1, (first + i) * case.period + case.offset(lane), (first + i) * case.period + case.offset(lane) + 5, (first + i) * case.period + case.offset(lane) + slow]
                       for lane in range(case.lanes) for first in range(0, case.waves, case.length) for i in range(case.length)]
            data = dict(interval=dict(wall_ns=case.window, server_ns=10 ** 8, client_ns=10 ** 8), origin_ns=0, finish_ns=case.window, streams=streams,
                        connections=[[lane, first, 0, 1, 2] for lane in range(case.lanes) for first in range(0, case.waves, case.length)])
            rows.append(dict(streams=streams, repetition=rep, placement=placement, arm=arm, case=p.asdict(case), data=data, plan=case))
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
        # The copies' medians are 2.5, 12.5, 22.5 and 32.5 ms, and their slowest samples took 4, 14, 24 and 34 ms, all but the 5 ns before the send.
        self.assertEqual(text.count("| stream P99 ms | 2.500, 12.500, 22.500, 32.500 | 1200.00% |"), 4)
        self.assertEqual(text.count("| stream P99.9 ms, four samples together | 4.000, 14.000, 24.000, 34.000 | 750.00% |"), 4)
        self.assertEqual(text.count("| server CPU us/stream |"), 4)
        rows[5]["metrics"].update(limited=True)
        rows[6]["metrics"].update(limited=True, client_saturated=True)
        with unittest.mock.patch.dict(p.PERCENTILES, {99: 20, 99.9: 20}):
            text = p.summary(rows)
        self.assertEqual((text.count("| no |"), text.count("| schedule |"), text.count("| client CPU |")), (62, 1, 1))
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
