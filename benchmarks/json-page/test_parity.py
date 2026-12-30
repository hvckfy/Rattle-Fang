"""Pure checks for the fresh borrowed-page fixture and sample schedule."""
import importlib.util
import itertools
import json
from pathlib import Path
import unittest
from uuid import UUID

spec = importlib.util.spec_from_file_location("parity", Path(__file__).with_name("parity.py"))
parity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parity)


class Tests(unittest.TestCase):
    def test_matched_borrowed_fields(self):
        for kind in ("page-plain", "page-escaped"):
            self.assertEqual(parity.expected_page(kind, 0), b"[]")
            encoded = parity.expected_page(kind, 100)
            rows = json.loads(encoded)
            self.assertEqual(json.loads(parity.expected_page(kind, 1)), rows[:1])
            self.assertEqual(len({UUID(row["id"]) for row in rows}), 100)
            self.assertEqual(len({UUID(row["host"]["id"]) for row in rows}), 1)
            self.assertNotIn(b"\\u0000", encoded)
            self.assertEqual(b"\\u0001" in encoded, kind == "page-escaped")
            self.assertEqual(b"\\u000a" in encoded, kind == "page-escaped")
            for index, row in enumerate(rows):
                self.assertEqual(row["idx"], index)
                self.assertEqual(row["timestamp"], 1_700_000_000_000_000_000 + index)
                self.assertEqual(row["host"]["name"], "")
                self.assertEqual(len(row["data"]["data"].encode("utf-8")), 750)
        for args in (("bad", 0), ("page-plain", 2), ("page-escaped", -1)):
            with self.assertRaises(ValueError):
                parity.expected_page(*args)

    def test_balanced_pairs(self):
        jobs = list(parity.schedule())
        self.assertEqual(len(set(jobs)), 108)
        self.assertEqual(len(jobs), 108)
        cells = set(itertools.product(("page-plain", "page-escaped"), (0, 1, 100)))
        for cell in cells:
            orders = []
            for pair in range(6):
                group = [job for job in jobs if job[:3] == (*cell, pair)]
                self.assertEqual([job[3] for job in group], [0, 1, 2])
                orders.append(tuple(job[4] for job in group))
            self.assertEqual(set(orders), set(itertools.permutations(("buffer", "fixed", "nested"))))


if __name__ == "__main__":
    unittest.main()
