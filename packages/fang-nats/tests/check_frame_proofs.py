"""Check the NATS wire contracts against isolated changes in a temporary package."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]

# Keep the specifications fixed. Only the equivalent guard should build.
CASES = [
    ("tokens", None, "value.len() > MAX_SUBJECT_BYTES", "MAX_SUBJECT_BYTES < value.len()"),
    ("tokens", "subject_byte", "byte < 33", "byte < 10"),
    ("tokens", "subject_byte", "byte > 126", "byte > 127"),
    ("tokens", "step", "Part::Tail => None", "Part::Tail => Some(Part::Start)"),
    ("tokens", "step", "b'*' | b'>' => None", "b'*' | b'>' => Some(Part::Literal)"),
    ("tokens", "subject_valid", "value.len() > MAX_SUBJECT_BYTES", "value.len() >= MAX_SUBJECT_BYTES"),
    ("tokens", "subject_valid", "Part::Start => false", "Part::Start => true"),
    ("tokens", "number", "value.len() > MAX_DECIMAL_BYTES", "value.len() >= MAX_DECIMAL_BYTES"),
    ("tokens", "number", "byte > b'9'", "byte > b':'"),
    ("tokens", "number", "10 * n as u128", "9 * n as u128"),
    ("tokens", "number", "next > u64::MAX as u128", "next >= u64::MAX as u128"),
    ("tokens", "size", "n > limit as u64", "n >= limit as u64"),
    ("tokens", "publish_frame", "subject_valid(subject, false)", "subject_valid(subject, true)"),
    ("tokens", "publish_frame", "!subject_valid(inbox, false)", "inbox.is_empty()"),
    ("tokens", "publish_frame", "payload.len() > MAX_PAYLOAD_BYTES", "payload.len() >= MAX_PAYLOAD_BYTES"),
    ("tokens", "publish_frame", "payload.len().to_string()", "subject.len().to_string()"),
    ("tokens", "publish_frame", "out.extend_from_bytes(payload);",
        r'if !payload.starts_with(b"\x00") { out.extend_from_bytes(payload); }'),
    ("tokens", "publish_frame", r'out.extend_from_bytes(b"PUB ");', r'out.extend_from_bytes(b"PUB \r\n");'),

    ("lines", "end", r"byte != b'\n'", r"byte != b'\r'"),
    ("lines", "end", r"if byte == b'\n' { return Err(Error::Protocol); }", ""),
    ("lines", "end", "count == MAX_LINE_BYTES", "count > MAX_LINE_BYTES"),
    ("lines", "end", "Err(Error::Incomplete)", "Err(Error::Protocol)"),
    ("lines", "separator", r"byte == b'\t'", r"byte == b'\n'"),
    ("lines", "run", "separator(byte) != spaces", "separator(byte) == spaces"),
    ("lines", "word", "rest.split_at(run(rest, true)).1", "rest"),
    ("lines", "fields", "byte > 126", "byte > 127"),
    ("lines", "equals_op", "byte - 32", "byte - 31"),
    ("lines", "trim_end", "if !separator(byte) { used = count; }", "if separator(byte) { used = count; }"),

    ("lines", "info_object", 'text.ends_with(b"}")', '!text.is_empty()'),
    ("lines", "terminator", r'trailer == b"\r\n".as_slice()', r'trailer == b"\n\r".as_slice()'),

    ("headers", "text_byte", "byte != 127", "byte != 128"),
    ("headers", "description", "!text_byte(byte)", r"byte != b'\t' && !text_byte(byte)"),
    ("headers", "status_line", 'b"NATS/1.0"', 'b"NATS/1.1"'),
    ("headers", "status_line", "code < 100", "code < 99"),
    ("headers", "status_line", ' && !suffix.starts_with(b" ")', ' && !suffix.starts_with(b"0")'),
    ("headers", "name_byte", "byte != b':'", "byte != b';'"),
    ("headers", "step", r"Field::FieldLf => if byte == b'\n'", r"Field::FieldLf => if byte == b'\r'"),
    ("headers", "step", "Field::Done => None", "Field::Done => Some(Field::Done)"),
    ("headers", "valid_fields", "matches!(field, Field::Done)",
        "matches!(field, Field::Done) || matches!(field, Field::Start)"),
    ("headers", "header_status", "headers.len() > MAX_HEADER_BYTES", "headers.len() >= MAX_HEADER_BYTES"),
    ("headers", "header_status", "!valid_fields(rest.split_at(2).1)", "rest.is_empty()"),

    ("protocol", "envelope", "subject_valid(name, false)", "subject_valid(name, true)"),
    ("protocol", "envelope", "if sid == 0 { return Err(Error::Protocol); }", ""),
    ("protocol", "envelope", "size(payload, MAX_PAYLOAD_BYTES)", "size(payload, MAX_PAYLOAD_BYTES + 1)"),
    ("protocol", "envelope", "size(field, MAX_HEADER_BYTES)", "size(field, MAX_PAYLOAD_BYTES)"),
    ("protocol", "envelope", "count < 12 || count > total", "count < 11 || count > total"),
    ("protocol", "envelope", "count < 12 || count > total", "count < 12"),
    ("protocol", "message", "!rest.is_empty() || first.is_empty()", "first.is_empty()"),
    ("protocol", "message", "Some(first), Some(second), third", "Some(first), Some(third), second"),
    ("protocol", "control", "line.len() > MAX_LINE_BYTES", "line.len() >= MAX_LINE_BYTES"),
    ("protocol", "control", "return message(rest, true);", "return message(rest, false);"),
    ("protocol", "body", "payload: payload.to_vec()", "payload: headers.to_vec()"),
    ("protocol", "body", "sid: envelope.sid", "sid: 1"),
    ("protocol", "decode", "Ok((frame, next))", "Ok((frame, bytes.len()))"),
    ("protocol", "decode", "rest.len() < count", "rest.len() <= count"),
    ("protocol", "decode", "rest.len() < count { return Err(Error::Incomplete); }",
        "rest.len() < count { return Err(Error::Protocol); }"),
    ("protocol", "decode", "Ok((frame, next + count))", "Ok((frame, next + 2))"),
]


def check(work, module, method, target):
    print(f"Requesting only {target}", flush=True)
    # The test crate can fail in parallel with the library. Let Bazel
    # finish both so the dependent control must show the production error.
    flags = ["--keep_going"] if target != "//:fang_nats" and method is not None else []
    run = subprocess.run(
        ["bazel", "build", *flags, "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], target],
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
        # A return in a branch can include the arm name before the clause.
        wire = re.search(r"\breturns\S*-clause-wire\b", run.stdout)
        library_failed = "Checking the theorem of //:fang_nats failed:" in run.stdout
        blocked = f"Target {target} failed to build" in run.stdout
        if (matches and len(matches) == len(errors) and failures
                and (target == "//:fang_nats" or (library_failed and blocked))
                and (method != "decode" or wire)
                and all("error executing RattleTheorem command" in line for line in failures)):
            print(matches[0])
            if target != "//:fang_nats":
                print(f"Library theorem failure blocked {target}")
            if method == "decode":
                print(f"Rejected at {wire.group()}")
            return
    print(run.stdout)
    raise SystemExit("Unexpected build failure")


def edit(work, source, module, method, before, after):
    original = source.read_text()
    if original.count(before) != 1:
        raise SystemExit(f"Expected one occurrence of {before!r} in {source.name}")
    print(f"{module}-{method or 'control'}: {before!r} -> {after!r}", flush=True)
    source.write_text(original.replace(before, after))
    check(work, module, method, "//:fang_nats")
    # Repeat the equivalent change and the weakened invariant through
    # the fixture alone. A direct library request cannot cause this failure.
    if method is None or source.name == "Invariants.antt":
        check(work, module, method, "//tests:fault_integration")
    source.write_text(original)


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(PACKAGE / name, work / name)
        for name in ("src", "specs", "proofs", "tests"):
            shutil.copytree(PACKAGE / name, work / name)
        for module, method, before, after in CASES:
            edit(work, work / f"src/{module}.rt", module, method, before, after)

        # Keep a well-typed loop record but remove the decimal fold relation.
        edit(work, work / "proofs/Invariants.antt", "tokens", "number",
             "decimal_fold now.n now.byte-iterator ≡ number now.value.now", "now.n ≡ now.n")


if __name__ == "__main__":
    main()
