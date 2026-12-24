#!/usr/bin/env python3
"""Ratchet identity/coverage regression fixtures. Run from the CI test harness."""
import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location("lint_ratchet", Path(__file__).with_name("ratchet.py"))
ratchet = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ratchet)


def finding(line, *, rule="RL001", symbol="BadName", severity="error"):
    return {"rule": rule, "symbol": symbol, "severity": severity, "line": line, "column": 4}


def row(blob, coverage="supported-subset", findings=(), suppressed=()):
    return {"blob": blob * 40, "coverage": coverage, "findings": list(findings),
            "suppressions": list(suppressed)}


class RatchetTests(unittest.TestCase):
    def test_existing_finding_moves_when_comments_are_added(self):
        # Both rows describe the same bad declaration; only its source position moved.
        before = {"a.rt": row("a", findings=[finding(2)])}
        after = {"a.rt": row("b", findings=[finding(7)])}
        self.assertEqual(ratchet.compare_rows(before, after), {
            "introduced_definite": [], "no_longer_reported": [],
            "manual_source_reviews": [], "invalid_inputs": []})

    def test_duplicate_symbol_multiplicity_and_path(self):
        before = {"a.rt": row("a", findings=[finding(2)])}
        after = {"a.rt": row("b", findings=[finding(2), finding(6)]),
                 "moved.rt": row("a", findings=[finding(2)])}
        new = ratchet.compare_rows(before, after)["introduced_definite"]
        self.assertEqual([(x["path"], x["rule"], x["symbol"], x["count"]) for x in new],
                         [("a.rt", "RL001", "BadName", 1), ("moved.rt", "RL001", "BadName", 1)])

    def test_coverage_regression_never_fixes_findings_or_passes(self):
        old = row("a", findings=[finding(2)])
        new = row("b", "unsupported", [finding(4, rule="RL090", symbol="-", severity="warning")])
        delta = ratchet.compare_rows({"a.rt": old}, {"a.rt": new})
        self.assertFalse(delta["no_longer_reported"])
        self.assertFalse(delta["introduced_definite"])
        self.assertEqual(delta["manual_source_reviews"][0]["before"], "supported-subset")
        self.assertEqual(delta["manual_source_reviews"][0]["after"], "unsupported")
        narrow = ratchet.compare_rows({"a.rt": old}, {"a.rt": row("b", "declaration-headers-only")})
        self.assertTrue(narrow["manual_source_reviews"])
        self.assertFalse(narrow["no_longer_reported"])
        hidden = ratchet.compare_rows({"a.rt": old},
                                      {"a.rt": row("b", suppressed=[finding(9, severity="suppressed")])})
        self.assertTrue(hidden["manual_source_reviews"])
        self.assertFalse(hidden["no_longer_reported"])

    def test_new_or_changed_headers_only_is_manual_without_a_definite_error(self):
        new = row("b", "declaration-headers-only")
        for prior, before in (("absent", {}), ("declaration-headers-only",
                              {"a.rt": row("a", "declaration-headers-only")}),
                              ("unsupported", {"a.rt": row("a", "unsupported")})):
            delta = ratchet.compare_rows(before, {"a.rt": new})
            self.assertFalse(delta["introduced_definite"])
            self.assertEqual(delta["manual_source_reviews"], [{
                "path": "a.rt", "reason": "changed-source-headers-only",
                "before": prior, "after": "declaration-headers-only"}])
        self.assertFalse(ratchet.compare_rows({"a.rt": new}, {"a.rt": new})
                         ["manual_source_reviews"])

    def test_new_and_existing_unsupported_source(self):
        for before in ({}, {"a.rt": row("a", "unsupported")}):
            self.assertTrue(ratchet.compare_rows(before, {"a.rt": row("b", "unsupported")})
                            ["manual_source_reviews"])
        self.assertFalse(ratchet.compare_rows({"a.rt": row("a", "unsupported")},
                                              {"a.rt": row("a", "unsupported")})["manual_source_reviews"])

    def test_invalid_is_an_error_and_suppressions_need_review(self):
        data = ratchet.compare_rows({}, {"a.rt": row("b", "invalid")})
        self.assertEqual(data["invalid_inputs"][0]["path"], "a.rt")
        scoped = finding(7, severity="suppressed")
        data = ratchet.compare_rows({}, {"a.rt": row("b", suppressed=[scoped])})
        self.assertEqual(data["manual_source_reviews"][0]["reason"], "additional-scoped-suppression")

    def test_same_blob_cannot_change_report(self):
        with self.assertRaisesRegex(ValueError, "different rows"):
            ratchet.compare_rows({"a.rt": row("a")}, {"a.rt": row("a", "unsupported")})


if __name__ == "__main__":
    unittest.main()
