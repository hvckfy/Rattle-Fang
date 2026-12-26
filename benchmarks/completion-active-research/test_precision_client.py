#!/usr/bin/env python3
"""Finite source transform controls for the fixed research precision client."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import precision_client as p


class PrecisionSource(unittest.TestCase):
    def test_exact_single_pacing_replacement(self):
        src=(p.HERE.parent/"client/main.go").read_bytes()
        tst=(p.HERE.parent/"client/main_test.go").read_bytes()
        new,tests=p.transform(src,tst)
        self.assertEqual(new.replace(p.NEW.encode(),p.OLD.encode()),src)
        self.assertEqual(tests,tst+p.ADD_TEST.encode())
        self.assertIn(b"200 * time.Microsecond",new)
        for bad in (src+b"\n",src.replace(p.OLD.encode(),b"time.Sleep(0)"),src.replace(p.OLD.encode(),p.OLD.encode()*2)):
            with self.assertRaises(ValueError):
                p.transform(bad,tst)
        with self.assertRaises(ValueError):
            p.transform(src,tst+b"\n")

if __name__=="__main__":
    unittest.main()
