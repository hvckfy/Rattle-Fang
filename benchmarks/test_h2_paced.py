import unittest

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

    def test_tail_floor(self):
        for pct, count in p.h.PERCENTILES.items():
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
