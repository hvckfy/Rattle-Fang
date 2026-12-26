#!/usr/bin/env python3
"""Finite refusal controls; these do not substitute for actual CI mutants."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import native_mutants as m


class MutantEvidenceControls(unittest.TestCase):
    def fixture(self):
        names=[f"fang::fixture_{i:03d}" for i in range(320)]
        expected=names[11:13]
        body=[]
        for name in names:
            if name in expected:
                body.extend(("panicked at src/pool/completion.rt:1:1:","assertion failed",
                             "timeout: the monitored command dumped core",f"FAILED  {name}: panicked"))
            else:
                body.append("ok      "+name)
        body.append("318 passed, 2 failed")
        body=("\n".join(body)+"\n").encode()
        path=b"/home/runner/work/_temp/mutant/execroot/_main/bazel-out/k8-fastbuild/testlogs/protocol_test/test.log"
        raw=(b"FAIL: //:protocol_test (Exit 1) (see "+path+b")\n"+
             b"INFO: From Testing //:protocol_test:\n"+
             b"==================== Test output for //:protocol_test:\n"+body+
             b"================================================================================\n"+
             b"INFO: Build completed, 1 test FAILED, 3 total actions\n"+
             b"//:protocol_test FAILED in 1.0s\n  "+path+b"\n"+
             b"Executed 1 out of 1 test: 1 fails locally.\n")
        test_log=b"Executing tests from //:protocol_test\n-----------------------------------------------------------------------------\n"+body
        return names,expected,raw,test_log

    def test_exact_native_failure_and_corruptions(self):
        names,wanted,raw,test_log=self.fixture()
        result=m.native_failure(raw,3,names,wanted,test_log)
        self.assertEqual(result["failed"],wanted)
        self.assertEqual(result["native_count"],320)
        self.assertEqual(result["terminal_status_order"],["build-failed-test","target-failed","test-log-path","executed-one-failed-locally"])
        terminal=b"INFO: Build completed, 1 test FAILED, 3 total actions\n"
        alternative=raw.replace(terminal,b"")+terminal
        self.assertEqual(m.native_failure(alternative,3,names,wanted,test_log)["terminal_status_order"],
                         ["target-failed","test-log-path","executed-one-failed-locally","build-failed-test"])
        for exit in (0,1,2,4,False):
            with self.assertRaises(ValueError):
                m.native_failure(raw,exit,names,wanted,test_log)
        bad=[
            (raw.replace(b"318 passed, 2 failed",b"319 passed, 1 failed"),test_log),
            (raw.replace(b": panicked\n",b": timed out\n",1),test_log.replace(b": panicked\n",b": timed out\n",1)),
            (raw.replace(b": panicked\n",b": ran out of room\n",1),test_log.replace(b": panicked\n",b": ran out of room\n",1)),
            (raw.replace(b"panicked at src/pool/completion.rt:1:1:\nassertion failed\n",b"",1),
             test_log.replace(b"panicked at src/pool/completion.rt:1:1:\nassertion failed\n",b"",1)),
            (raw.replace(wanted[0].encode(),wanted[1].encode(),1),test_log.replace(wanted[0].encode(),wanted[1].encode(),1)),
            (raw.replace(b"ok      fang::fixture_003\n",b"",1),test_log.replace(b"ok      fang::fixture_003\n",b"",1)),
            (raw.replace(b"ok      fang::fixture_003\n",b"ignored fang::fixture_003\n",1),
             test_log.replace(b"ok      fang::fixture_003\n",b"ignored fang::fixture_003\n",1)),
            (raw+b"Executed 1 out of 1 test: 1 fails locally.\n",test_log),
            (raw+b"INFO: Build completed successfully, 2 total actions\n",test_log),
            (raw.replace(b"FAILED in 1.0s\n",b"FAILED in 1.0s\r\n"),test_log),
            (raw+b"INFO: Build completed, 1 test FAILED, 3 total actions\n",test_log),
            (raw+b"INFO: Build completed, malformed\n",test_log),
            (raw+b"[8 / 9] INFO: Build completed successfully, 2 total actions\n",test_log),
            (raw+b"Executed 1 out of 1 tests: malformed\n",test_log),
            (raw+b"//:protocol_test FAILED in malformed\n",test_log),
            (raw+b"//:protocol_test FAILED in 1.0s\n",test_log),
            (raw+b"//:different_test PASSED in 1.0s\n",test_log),
            (raw+raw.split(b"\n",1)[0]+b"\n",test_log),
            (raw+next(line+b"\n" for line in raw.splitlines() if line.startswith(b"  /")),test_log),
            (raw.replace(terminal,b"").replace(b"Executed 1 out of 1 test:",terminal+b"Executed 1 out of 1 test:"),test_log),
            (raw+b"INFO: //:protocol_test malformed\n",test_log),
            (raw+b"  /other/testlogs/protocol_test/test.log\n",test_log),
            (raw.replace(b"  /home/",b"  /wrong/home/",1),test_log),
            (raw.replace(b"(Exit 1)",b"(Exit 132)"),test_log),
            (raw.replace(b"INFO: From Testing //:protocol_test:\n",
                         b"INFO: From Testing //:protocol_test:\nINFO: From Testing //:protocol_test:\n"),test_log),
            (raw.replace(b"==================== Test output",b"=== Test output"),test_log),
            (raw.replace(b"================================================================================\n",b"====\n"),test_log),
            (raw.replace(b"timeout: the monitored command dumped core",b"timeout: sending signal TERM to command",1),
             test_log.replace(b"timeout: the monitored command dumped core",b"timeout: sending signal TERM to command",1)),
            (raw.replace(b"FAILED in",b"(cached) FAILED in"),test_log),
            (raw.replace(b"1 fails locally",b"1 fails to build"),test_log),
            (raw.replace(b"INFO: Build completed",b"ERROR: compiler failed\nINFO: Build completed"),test_log),
            (raw.replace(b"INFO: Build completed, 1 test FAILED",b"ERROR: Build did NOT complete successfully"),test_log),
            (raw.replace(b"FAILED in 1.0s",b"PASSED in 1.0s"),test_log),
            (raw,test_log+b"unrelated\n"),
            (raw,test_log.replace(b"-----------------------------------------------------------------------------\n",b"missing\n")),
        ]
        for log,physical in bad:
            with self.assertRaises(ValueError):
                m.native_failure(log,3,names,wanted,physical)
        with self.assertRaises(ValueError):
            m.native_failure(raw,3,names,[names[10]],test_log)

    def test_actual_build_exit_and_terminal_shape(self):
        valid=b"INFO: Build completed successfully, 2 total actions\n"
        self.assertEqual(m.build_result(valid,0)["exit"],0)
        for raw,code in ((valid,1),(valid,False),(valid,b""),(valid+valid,0),
                         (b"ERROR: unrelated\n"+valid,0),(b"INFO: Build did NOT complete successfully\n",0),
                         (valid+b"INFO: Build completed, 1 test FAILED, 3 total actions\n",0),
                         (valid+b"INFO: Build completed, malformed\n",0),
                         (valid.replace(b"\n",b"\r\n"),0),
                         (valid+b"Executed 1 out of 1 test: 1 fails locally.\n",0),
                         (valid+b"Executed malformed\n",0),
                         (valid+b"//:protocol_test PASSED in 1.0s\n",0),
                         (valid+b"//:protocol_test malformed\n",0),
                         (valid+b"FAIL: //:protocol_test malformed\n",0),
                         (valid+b"INFO: From Testing //:protocol_test:\n",0)):
            with self.assertRaises(ValueError):
                m.build_result(raw,code)

    def test_exact_materialized_roster_and_manifest(self):
        names=m.static_roster()
        self.assertEqual(len(names),320)
        self.assertEqual(len(m.manifest(names)),22)
        source=("".join(f"{n:016x} {name}\n" for n,name in enumerate(names,1))).encode()
        self.assertEqual(m.parse_list(source,names),list(names))
        first=f"0000000000000001 {names[0]}".encode()
        with_expected=source.replace(first+b"\n",first+b" panics 6162\n",1)
        with_empty=source.replace(first+b"\n",first+b" panics \n",1)
        self.assertEqual(m.parse_list(with_expected,names),list(names))
        self.assertEqual(m.parse_list(with_empty,names),list(names))
        for bad in (source+b"0000000000000001 fang::unknown\n",
                    source.replace(b"0000000000000001 ",b"0000000000000002 ",1),
                    source.replace(names[0].encode(),names[1].encode(),1),
                    source.split(b"\n",1)[1],source[:-1],source.replace(b"\n",b"\r\n"),
                    source.replace(first+b"\n",first+b" \n",1),
                    source.replace(first+b"\n",first+b" panics\n",1),
                    source.replace(first+b"\n",first+b" panics 6\n",1),
                    source.replace(first+b"\n",first+b" panics 6A\n",1),
                    source.replace(first+b"\n",first+b" ignored\n",1),
                    source.replace(b"0000000000000001 ",b"1 ",1),
                    source.replace(b"000000000000000a ",b"000000000000000A ",1)):
            with self.assertRaises(ValueError):
                m.parse_list(bad,names)

    def test_only_empty_optional_io_image_is_bound(self):
        self.assertEqual(m.empty_io_image(b""),{"bytes":0,"sha256":m.sha(b"")})
        for bad in (b"\x00",b"\x7fELF",b"unexpected"):
            with self.assertRaises(ValueError):
                m.empty_io_image(bad)


if __name__=="__main__":
    unittest.main()
