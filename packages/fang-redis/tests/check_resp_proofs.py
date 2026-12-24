"""Check the production RESP contracts against one refactoring and isolated defects."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]

# Each edit starts from the original package. Only the first should build.
CASES = [
    ("framing", None, "out.len() > rest.len()", "rest.len() < out.len()"),
    ("framing", "take", "out.copy_from_slice(source);", "if out.len() > 1 { out.copy_from_slice(source); }"),
    ("framing", "take", "*rest = suffix;", "if !suffix.is_empty() { *rest = suffix; }"),
    ("framing", "exact", "!rest.is_empty()", "rest.len() > 1"),
    ("framing", "impl-Budget-new", "limit.min(MAX_FRAME_BYTES)", "limit.min(MAX_FRAME_BYTES - 1)"),
    ("framing", "impl-Budget-used", "self.limit - self.left", "self.limit"),
    ("framing", "impl-Budget-charge", "self.left -= count;", "self.left -= 0;"),
    ("framing", "impl-Budget-node", "self.nodes -= 1;", "self.nodes -= 0;"),
    ("framing", "impl-Budget-allocate", "vec![0; count]", "vec![0; 0]"),
    ("framing", "impl-Budget-bulk", "self.left - count < 2", "self.left - count < 1"),
    ("framing", "impl-Budget-children", "count > self.nodes", "count > MAX_ARRAY_ITEMS"),
    ("framing", "descend", "depth >= MAX_NESTING", "depth > MAX_NESTING"),
    ("framing", "crlf", r"first != b'\r' || second != b'\n'", r"first != b'\r' && second != b'\n'"),
    ("framing", "line_byte", "line.len() >= MAX_LINE_BYTES", "line.len() > MAX_LINE_BYTES"),
    ("framing", "impl-Pending-push", "let complete = values.len() == total;", "let complete = false;"),
    ("framing", "kind", "b'$' => Ok(Kind::Bulk)", "b'!' => Ok(Kind::Bulk)"),
    ("resp", "impl-Decoder-S-read", "self.budget.charge(out.len())?;", ""),
    ("resp", "impl-Decoder-S-line", "framing::crlf(b, self.byte()?)?;", ""),
    ("resp", "impl-Decoder-S-value", "self.budget.node(depth)?;", ""),
    ("resp", "impl-Decoder-S-value", "self.value(next)?", "self.value(depth)?"),
    # These edits preserve the reply's structural budgets or the error bound.
    # The exact response, error or suffix must still be checked.
    ("resp", "impl-Decoder-S-byte", "Ok(b[0])", "Ok(if b[0] == 0 { 1 } else { b[0] })"),
    ("resp", "impl-Decoder-S-value", "Ok(Reply::Simple(self.line()?))",
        "Ok(Reply::Bulk(Some(self.line()?)))"),
    ("resp", "impl-Decoder-S-value", "Ok(Reply::Integer(integer(&self.line()?)?))",
        "{ let n = integer(&self.line()?)?; Ok(Reply::Integer(if n == 0 { 1 } else { n })) }"),
    ("resp", "impl-Decoder-S-value", "Ok(Reply::Bulk(Some(value)))",
        "if !value.is_empty() { value[0] = 0; } Ok(Reply::Bulk(Some(value)))"),
    ("resp", "impl-Decoder-S-value", "None => return Ok(Reply::Array(None)),",
        "None => return Ok(Reply::Array(Some(Vec::new()))),"),
    ("resp", "impl-Decoder-S-value", "match framing::kind(self.byte()?)? {",
        "let marker = framing::kind(self.byte()?); if marker.is_err() { let _ = self.byte(); } match marker? {"),
    ("resp", "read_reply_bounded", "let value = decoder.value(0)?;",
        "let value = match decoder.value(0) { Ok(value) => value, Err(_) => return Err(Error::Protocol) };",
        "returns-in-Err-clause-wire"),
    ("resp", "read_reply_bounded", "decoder.budget.used()", "0"),
    ("resp", "read_reply_bounded", "decoder.budget.used()", "limit.min(MAX_FRAME_BYTES)"),
    ("resp", "decode", "framing::exact(source.bytes)?;", ""),
    ("decimal", "digits", "byte > b'9'", "byte > b':'"),
    ("decimal", "digits", "10 * value as u128", "9 * value as u128"),
    ("decimal", "digits", "next > limit as u128", "next >= limit as u128"),
    ("decimal", "signed", "i64::MAX as u64 + 1", "i64::MAX as u64"),
    ("decimal", "integer", "return signed(rest, true);", "return signed(rest, false);"),
    ("decimal", "length", 'b"-1".as_slice()', 'b"-0".as_slice()'),
    ("command", "append", "out.extend_from_bytes(bytes);", ""),
    ("command", "header", 'count.to_string().as_bytes())?;\n    append(out, b"\\r\\n")',
                          'count.to_string().as_bytes())?;\n    append(out, b"\\n\\r")'),
    ("command", "bulk", "header(out, b'$', bytes.len())?;", "header(out, b'$', 0)?;"),
    ("command", "bulk", "bytes.len() > MAX_VALUE_BYTES", "bytes.len() >= MAX_VALUE_BYTES"),
    ("command", "valid", "fields.len() > MAX_COMMAND_ARGS", "fields.len() >= MAX_COMMAND_ARGS"),
    ("command", "append_command", "header(out, b'*', fields.len())?;", "header(out, b'*', 0)?;"),
    ("command", "append_command", "header(out, b'*', fields.len())?;",
        "if fields.len() == 1 { return Err(Error::Limit); }\n    header(out, b'*', fields.len())?;"),
    ("command", "encode_command", "Ok(out)", "Ok(Vec::new())"),
]


def check(work, module, method, goal=None):
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang_redis"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if run.returncode == 0:
        if method is not None:
            raise SystemExit(f"Accepted the defect in {module}-{method}")
        print("Equivalent guard accepted")
        return
    if method is not None and run.returncode == 1:
        # The library and its test build can report the same failed proof.
        # Every diagnostic must name the intended theorem and source file.
        expected = f"error: `{module}-{method}` has goals that its tactic doesn't prove"
        errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
        matches = re.findall(
            "^" + re.escape(expected) + r"\n +--> src/" + re.escape(module) + r"\.rt:\d+:\d+$",
            run.stdout, re.MULTILINE,
        )
        failures = [line for line in run.stdout.splitlines()
                    if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
        # A goal mentioned before the first error or in another diagnostic
        # cannot establish why this method was rejected.
        reports = re.split(r"^error: ", run.stdout, flags=re.MULTILINE)[1:]
        if (matches and len(matches) == len(errors) and failures
                and (goal is None or all(goal in report for report in reports))
                and all("error executing RattleTheorem command" in line for line in failures)):
            print(matches[0])
            if goal is not None:
                print(f"Rejected at {goal}")
            return
    print(run.stdout)
    raise SystemExit("Unexpected build failure")


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(PACKAGE / name, work / name)
        for name in ("src", "specs", "proofs", "tests"):
            shutil.copytree(PACKAGE / name, work / name)
        for module, method, before, after, *goals in CASES:
            source = work / f"src/{module}.rt"
            original = source.read_text()
            if original.count(before) != 1:
                raise SystemExit(f"Expected one occurrence of {before!r} in {module}.rt")
            print(f"{module}-{method or 'control'}: {before!r} -> {after!r}", flush=True)
            source.write_text(original.replace(before, after))
            check(work, module, method, *goals)
            source.write_text(original)


if __name__ == "__main__":
    main()
