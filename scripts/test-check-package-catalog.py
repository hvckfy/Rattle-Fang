"""Negative and positive fixtures for the source catalog identity check."""

import runpy
import unittest
from pathlib import Path


CHECK = runpy.run_path(str(Path(__file__).with_name("check-package-catalog.py")))
identity = CHECK["module_identity"]
catalog = CHECK["catalog_identities"]
mismatches = CHECK["mismatches"]


class CatalogTests(unittest.TestCase):
    def test_module_declaration(self):
        self.assertEqual(identity('module(\n    name = "a", version = "1.2.3",\n)\n'), ("a", "1.2.3"))
        with self.assertRaises(ValueError):
            identity('module(name = "a")')
        with self.assertRaises(ValueError):
            identity('module(name = "a", version = VERSION)')

    def test_catalog_rows(self):
        row = "| [a](../packages/a/README.md) | `a` | `1.2.3` | Absent | Experimental source |"
        self.assertEqual(catalog(row), {"a": ("a", "1.2.3")})
        with self.assertRaises(ValueError):
            catalog(row + "\n" + row)
        with self.assertRaises(ValueError):
            catalog(row.replace("[a]", "[b]"))
        with self.assertRaises(ValueError):
            catalog(row.replace("Absent", "Unknown"))

    def test_inventory(self):
        modules = {"a": ("a", "1.2.3")}
        self.assertEqual(mismatches(modules, modules), [])
        self.assertEqual(mismatches(modules, {}), ["a: missing catalog row"])
        self.assertEqual(mismatches({}, modules), ["a: no tracked top-level module"])
        self.assertEqual(len(mismatches(modules, {"a": ("a", "0.0.0")})), 1)


if __name__ == "__main__":
    unittest.main()
