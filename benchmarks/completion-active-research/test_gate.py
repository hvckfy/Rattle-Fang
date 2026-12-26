#!/usr/bin/env python3
"""Finite source and receipt controls; actual compiler/native/ELF gates separate."""
import copy
from pathlib import Path
import re
import signal
import struct
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import dual_image as dual
import native_mutants as nm
import gate
import layout


class SourceAndCausalControls(unittest.TestCase):
    def test_exact_source_controls_marker_site(self):
        manifest=dual.load()
        old=dual.source_bytes("original",dual.PATH)
        candidate=dual.source_bytes("canonical",dual.PATH)
        equivalent=dual.source_bytes("equivalent",dual.PATH)
        prod=manifest["exact_reversible"]["production"]
        tst=manifest["exact_reversible"]["test"]
        self.assertEqual(candidate,dual.replace_once(dual.replace_once(old,prod["old"],prod["new"]),tst["old"],tst["new"]))
        self.assertEqual(equivalent,dual.replace_once(old,tst["old"],tst["new"]))
        self.assertEqual(dual.source_bytes("restored",dual.PATH),candidate)
        for kind in dual.NEGATIVES:
            row=manifest["variants"][kind]; raw=dual.source_bytes(kind,dual.PATH)
            self.assertEqual(raw,dual.replace_once(candidate,row["old"],row["new"]))
            lines=raw.decode().splitlines();marker=row["panic"]
            self.assertEqual(lines[marker["line"]-1][marker["column"]-1:marker["column"]+6],"assert!")
            self.assertIn('"'+marker["message"]+'"',lines[marker["line"]])
            self.assertEqual(raw.count(marker["message"].encode()),1)
        for kind in dual.KINDS:
            self.assertEqual(len(dual.roster(kind)),308)
        for bad in (b"nothing", b"a a"):
            with self.assertRaises(ValueError):
                dual.replace_once(bad,"a","b")

    def test_targeted_causal_receipt_only(self):
        manifest=dual.load()
        for kind in dual.NEGATIVES:
            m=manifest["variants"][kind]["panic"]
            header=f"panicked at src/pool/completion.rt:{m['line']}:{m['column']}:\n".encode()
            exact=header+m["message"].encode()+b"\n"
            self.assertEqual(nm.causal_panic(b"",exact,-signal.SIGILL,kind)["panic"],m)
            other=manifest["variants"][next(x for x in dual.NEGATIVES if x!=kind)]["panic"]
            near=((b"",exact,0),(b"",exact,132),(b"",exact,-signal.SIGTRAP),
                  (b"",exact,-signal.SIGKILL),(b"anything",exact,-signal.SIGILL),
                  (b"",header+b"last owner test did not finish\n",-signal.SIGILL),
                  (b"",header+b"last owner test did not observe a live source\n",-signal.SIGILL),
                  (b"",header+other["message"].encode()+b"\n",-signal.SIGILL),
                  (b"",exact+b"timeout: the monitored command dumped core\n",-signal.SIGILL),
                  (b"",exact.replace(b"src/pool/completion.rt",b"src/pool.rt"),-signal.SIGILL),
                  (b"",exact.replace(f":{m['line']}:".encode(),f":{m['line']+1}:".encode()),-signal.SIGILL),
                  (b"",exact.replace(f":{m['column']}:\n".encode(),b":1:\n"),-signal.SIGILL),
                  (b"",exact[:-1],-signal.SIGILL),(b"",exact+exact,-signal.SIGILL),
                  (b"",b"panicked: "+m["message"].encode()+b"\n",-signal.SIGILL))
            for stdout,stderr,code in near:
                with self.subTest(kind=kind,code=code),self.assertRaises(ValueError):
                    nm.causal_panic(stdout,stderr,code,kind)

    def test_exact_selected_plain_test_row(self):
        names=dual.roster("canonical")
        raw="".join(f"{n+1:016x} {name}\n" for n,name in enumerate(names)).encode()
        ident=f"{names.index(dual.TARGET)+1:016x}"
        self.assertEqual(nm.target_row(raw,names),ident)
        row=f"{ident} {dual.TARGET}".encode()
        for bad in (raw.replace(row+b"\n",row+b" panics 78\n"),
                    raw.replace(row+b"\n",b""),raw+row+b"\n",
                    raw.replace(row,ident.upper().encode()+b" "+dual.TARGET.encode()) if ident != ident.upper()
                    else raw.replace(row,b"Z"+row),
                    raw.replace(row,row+b" ignored")):
            with self.assertRaises(ValueError):
                nm.target_row(bad,names)

    def test_strict_build_not_generic_negative(self):
        build=b"INFO: Build completed successfully, 1 total action\n"
        self.assertEqual(nm.build_result(build,0)["exit"],0)
        for raw,code in ((build,1),(build+build,0),(build+b"INFO: Build completed, 1 test FAILED, 3 total actions\n",0),
                         (build+b"//:protocol_test FAILED in 1.0s\n",0),(build+b"ERROR: compiler failed\n",0)):
            with self.assertRaises(ValueError):
                nm.build_result(raw,code)

    def test_static_symbol_and_bounded_atomic_shape(self):
        line=f"0000000000010000 0000000000000009 t {layout.NAME}\n".encode()
        self.assertEqual(layout.symbol(line),(0x10000,9))
        for bad in (line+line,line.replace(b"drop",b"wrong"),b""):
            with self.assertRaises(ValueError):
                layout.symbol(bad)
        raw=(b"  10000:\tf0 48 0f b1 07 \tlock cmpxchg QWORD PTR [rdi],rax\n"
             b"  10005:\t66 90 \txchg ax,ax\n"
             b"  10007:\t87 0b \txchg DWORD PTR [rbx],ecx\n")
        code=bytes.fromhex("f0 48 0f b1 07 66 90 87 0b")
        actual=layout.instructions(raw,0x10000,len(code),code)
        self.assertEqual(actual["locked_memory_instructions"],2)
        self.assertEqual(actual["decoded_bytes"],9)
        self.assertTrue(actual["full_contiguous_file_backed_decode"])
        self.assertTrue(actual["atomic_instructions"][0]["locked_cmpxchg"])
        self.assertTrue(actual["atomic_instructions"][1]["implicit_memory_xchg"])
        for bad in (raw+b"  10009:\tc3 \tret\n",raw+raw,
                    raw[raw.index(b"\n")+1:],raw.replace(b"10005:",b"10006:"),
                    raw.replace(b"10005:",b"10004:"),raw.replace(b"66 90",b"66 91"),
                    raw.replace(b"xchg ax,ax",b"(bad)"),raw.replace(b"xchg ax,ax",b".byte 0x66"),
                    raw.replace(b"f0 48 0f b1 07 ",b""),
                    raw.replace(b"66 90 \t",b"66 90 "),raw.replace(b"xchg ax,ax",b"90"),
                    raw.replace(b"lock cmpxchg",b"cmpxchg"),
                    raw.replace(b"xchg DWORD PTR [rbx],ecx",b"xchg eax,ecx")):
            with self.assertRaises(ValueError):
                layout.instructions(bad,0x10000,len(code),code)
        with self.assertRaises(ValueError):
            layout.instructions(raw,0x10000,len(code),b"X"*len(code))
        prefixed=layout.memory_atomic(bytes.fromhex("f2 f0 48 0f b1 07"),
                                      "xacquire lock cmpxchg QWORD PTR [rdi],rax")
        self.assertTrue(prefixed["locked_cmpxchg"])
        self.assertIsNone(layout.memory_atomic(bytes.fromhex("48 b8 f0 00 00 00 00 00 00 00"),
                                              "movabs rax,0xf0"))
        for bad,text in ((b"\xf0\xf0\x87\x07","lock xchg DWORD PTR [rdi],eax"),
                         (b"\x66","data16"),(b"\x90","lock nop"),
                         (b"\x66\x90","data16 (bad)")):
            with self.assertRaises(ValueError):
                layout.memory_atomic(bad,text)

    def test_exact_file_backed_executable_symbol_range(self):
        code=bytes.fromhex("f0 48 0f b1 07 66 90 87 0b")
        def elf(flags=(5,),machine=62,stored=None,mem=None):
            count=len(flags);offset=64+56*count+8;size=len(code) if stored is None else stored
            ident=b"\x7fELF\x02\x01\x01"+b"\0"*9
            header=struct.pack("<HHIQQQIHHHHHH",2,machine,1,0x10000,64,0,0,64,56,count,0,0,0)
            rows=b"".join(struct.pack("<IIQQQQQQ",1,flag,offset,0x10000,0,
                                      size,size if mem is None else mem,1) for flag in flags)
            return ident+header+rows+b"\0"*8+code
        data=elf()
        self.assertEqual(layout.elf_symbol_bytes(data,0x10000,9),code)
        for bad in (elf((4,)),elf((5,5)),elf(machine=3),elf(stored=10),elf(stored=8,mem=9),
                    elf(stored=9,mem=8),data[:63],data[:-1],data[:5]+b"\x02"+data[6:]):
            with self.assertRaises(ValueError):
                layout.elf_symbol_bytes(bad,0x10000,9)
        for start,size in ((0x0ffff,9),(0x10000,10),(0x10009,1),(0x10000,0)):
            with self.assertRaises(ValueError):
                layout.elf_symbol_bytes(data,start,size)

    def test_static_reference_drift_refuses_even_if_reduced(self):
        for reference in (False,True):
            for old_lock in (False,True):
                for reduction in (False,True):
                    actual=layout.static_status(reference,old_lock,reduction)
                    self.assertEqual(actual,"old-reference-identity-drift-no-comparative-claim" if not reference
                                     else "static-atomic-reduction-observed" if old_lock and reduction
                                     else "static-reduction-not-established")
        with self.assertRaises(ValueError):
            layout.static_status(1,True,True)

    def test_exact_exchange_grammar_finite(self):
        self.assertEqual(gate.exchange_controls(),8)


if __name__=="__main__":
    unittest.main()
