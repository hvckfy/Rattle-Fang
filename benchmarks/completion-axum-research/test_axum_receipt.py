#!/usr/bin/env python3
"""Synthetic log/ELF refusal controls, not actual build evidence."""
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import axum_receipt as a


class AxumControls(unittest.TestCase):
    def test_exact_original_source_roster(self):
        identity=a.source_pins()
        self.assertEqual({name: row["git_blob"] for name,row in identity.items()},a.PINS)

    def test_locked_release_log_envelope(self):
        good=[b"rustc 1.100.1 (synthetic)\nhost: x86_64-unknown-linux-gnu\nrelease: 1.100.1\n",
              b"cargo 1.100.1 (synthetic)\n",
              b"   Compiling axum v0.8.9\n    Finished \x60release\x60 profile [optimized] target(s) in 28.17s\n",
              b"axum-server v0.0.0 (/synthetic)\n+-- axum v0.8.9\n"]
        a.validate_logs(*good)
        bad_cases=((0,b"rustc 1.100.0 (synthetic)\nhost: x86_64-unknown-linux-gnu\nrelease: 1.100.1\n"),
                   (1,b"cargo 1.100.0 (synthetic)\n"),
                   (2,b"   Compiling axum v0.8.9\n"),
                   (2,b"error: failed\n"+good[2]),
                   (2,good[2]+b"unexpected tail\n"),
                   (2,good[2]+good[2]),
                   (3,b"axum-server v0.0.0 (/synthetic)\n+-- axum v0.8.8\n"))
        for index,value in bad_cases:
            args=list(good);args[index]=value
            with self.subTest(index=index),self.assertRaises(ValueError):
                a.validate_logs(*args)

    def test_elf_header_not_executable_acceptance(self):
        header=bytearray(65)
        header[:7]=b"\x7fELF\x02\x01\x01"
        header[16:18]=b"\x03\0"
        header[18:20]=b"\x3e\0"
        struct.pack_into("<Q",header,24,64)
        a.elf(bytes(header))
        for index in (4,5,16,18,24):
            bad=bytearray(header);bad[index]=0
            with self.subTest(index=index),self.assertRaises(ValueError):a.elf(bytes(bad))
        with self.assertRaises(ValueError):a.elf(bytes(header[:64]))


if __name__=="__main__":
    unittest.main()
