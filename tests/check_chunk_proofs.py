"""Check the chunk decoder's contracts and theorems against isolated changes in a temporary copy of Fang."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECODER = "src/protocol/chunks.rt"
DIGITS = "src/chunk_size.rt"
SPEC = "specs/Chunks.antt"
THEOREMS = ("proofs/Chunks.antt", "proofs/ChunkBodies.antt")

# Wrong production decisions, with the specification fixed. The contract of the named function must refuse each one.
CASES = [
    (DIGITS, "hex", "b'A'..=b'F'", "b'A'..=b'G'"),
    (DIGITS, "hex", "byte - b'A' + 10", "byte - b'A' + 11"),

    (DECODER, "quoted", " || byte == 127", ""),
    (DECODER, "quoted", r"byte != b'\t' && ", ""),
    (DECODER, "quoted", "if escaped { return Some(Place::Quoted); }", ""),
    (DECODER, "quoted", r"byte == b'\\'", "byte == b'/'"),
    (DECODER, "step", "matches!(place, Place::Escaped)", "false"),
    (DECODER, "step", "if matches!(place, Place::Start | Place::BeforeName | Place::BeforeValue) { return None; }", ""),
    # An extension without the value that its equals sign announces.
    (DECODER, "step", "Place::Start | Place::BeforeName | Place::BeforeValue", "Place::Start | Place::BeforeName"),
    (DECODER, "step", "Place::Name | Place::AfterName) { return Some(Place::BeforeValue); }",
        "Place::Name) { return Some(Place::BeforeValue); }"),
    (DECODER, "step", "if matches!(place, Place::Start) { return None; }", ""),
    (DECODER, "step", "if matches!(place, Place::Name | Place::AfterName) { return Some(Place::AfterName); }", ""),
    (DECODER, "step", "return Some(Place::Gap);", "return Some(Place::Digits);"),
    (DECODER, "step", "if hex(byte).is_some()", "if token(byte)"),
    (DECODER, "step", "matches!(place, Place::BeforeValue) { return", "matches!(place, Place::BeforeValue | Place::Value) { return"),
    (DECODER, "step", "if !token(byte) { return None; }", ""),
    (DECODER, "step", "Place::BeforeName | Place::Name)", "Place::BeforeName | Place::AfterName | Place::Name)"),
    (DECODER, "continues", "token(byte)", "true"),
    (DECODER, "continues", "byte != b'\"' && ", ""),
    (DECODER, "size_digit", "Place::Digits)", "Place::Digits | Place::Gap)"),
    (DECODER, "grown", "return None;", "return Some(0);"),
    (DECODER, "read_line", "continues(place, byte)", "matches!(place, Place::Name | Place::Value)"),
    (DECODER, "read_line", "size = grown(size, digit, left);", ""),
    # The size is refused before the rest of the line is checked.
    (DECODER, "read_line", "size = grown(size, digit, left);",
        "size = grown(size, digit, left); if size.is_none() { return Err(ChunkError::TooLarge); }"),
    (DECODER, "read_line", "Place::Digits | Place::Name", "Place::Digits | Place::Gap | Place::Name"),
    (DECODER, "read_line", "Place::Value | Place::Closed", "Place::Value | Place::Quoted | Place::Closed"),
    (DECODER, "read_line", "None => Err(ChunkError::TooLarge)", "None => Err(ChunkError::Malformed)"),

    (DECODER, "new", "body_limit / BYTES_PER_OVERHEAD", "body_limit / 8"),
    (DECODER, "new", "scaled > CHUNK_OVERHEAD_LIMIT", "scaled < CHUNK_OVERHEAD_LIMIT"),
    (DECODER, "push", "ChunkState::DataCr } else", "ChunkState::Size } else"),
    (DECODER, "push", "self.overhead >= self.overhead_limit", "self.overhead > self.overhead_limit"),
    (DECODER, "push", "self.overhead_limit { return Err(ChunkError::TooLarge); }",
        "self.overhead_limit { return Err(ChunkError::Malformed); }"),
    (DECODER, "push", "self.overhead += 1;", ""),
    (DECODER, "push", ">= CHUNK_LINE_LIMIT", "> CHUNK_LINE_LIMIT"),
    (DECODER, "push", "CHUNK_LINE_LIMIT { return Err(ChunkError::TooLarge); }",
        "CHUNK_LINE_LIMIT { return Err(ChunkError::Malformed); }"),
    (DECODER, "push", r"self.line[len - 1] == b'\r'", r"self.line[len - 1] == b'\n'"),
    (DECODER, "push", "if returned { return Err(ChunkError::Malformed); }", ""),
    (DECODER, "push", "if !returned { return Err(ChunkError::Malformed); }", ""),
    (DECODER, "push", "let _ = self.line.pop();", ""),
    (DECODER, "push", "let used = body.len();", "let used = 0;"),
    (DECODER, "push", "self.line.clear();", ""),
    (DECODER, "push", "if size == 0 { ChunkState::FinalCr } else { ChunkState::Data(size) }", "ChunkState::Data(size)"),
    (DECODER, "push", "{ Ok(false) } else { Err(ChunkError::Malformed) }", "{ Ok(false) } else { Ok(false) }"),
    (DECODER, "push", r"if byte != b'\r' { return Err(ChunkError::Malformed); }", ""),
    (DECODER, "push", r"if byte == b'\n' { Ok(true) }", "if byte != 0 { Ok(true) }"),
    (DECODER, "push", "Ok(true)", "Ok(false)"),
]

# The same mistake in the code and in the specification. The contracts agree with it, so only a theorem can refuse it.
SHARED_CASES = [
    ("only_a_correct_body_is_decoded", "line_taken",
        ("push", ">= CHUNK_LINE_LIMIT", "> CHUNK_LINE_LIMIT"),
        ("cond (leb line_limit (length c.line))", "cond (ltb line_limit (length c.line))")),
    ("framing_is_within_its_budget", "counted_at",
        ("push", "self.overhead += 1;", ""),
        ("record c { overhead = c.overhead + 1 }", "c")),
    ("only_a_correct_body_is_decoded", "final_return_told",
        ("push", r"if byte != b'\r' { return Err(ChunkError::Malformed); }", ""),
        ("cond (eqb b 13) (onward c State.FinalLf) (Err Error.Malformed)", "onward c State.FinalLf")),
    ("a_correct_body_is_decoded", "data_stored",
        ("push", "ChunkState::DataCr } else", "ChunkState::Size } else"),
        ("(cond (eqb n 1) State.DataCr", "(cond (eqb n 1) State.Size")),
]

EQUIVALENT = (DECODER, "read_line", "if continues(place, byte) { continue; }", "")


def bazel(work, command, *arguments):
    run = subprocess.run(
        ["bazel", command, "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], *arguments],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    # The checker follows each error with its place. Paths are relative to the package.
    errors = re.findall(r"^error: (.*)\n +--> (\S+?):(\d+):\d+$", run.stdout, re.MULTILINE)
    complete = len(errors) == len(re.findall(r"^error: ", run.stdout, re.MULTILINE))
    return run, errors if complete else []


def trial(work):
    """The checker's quick run over the decoder alone. An error there is also one in the full build, but only
    the full build accepts code."""
    return bazel(work, "run", "//:fang.dev", "--", "--only", "protocol-chunks", "--only", "chunk_size-hex")


def refused(run, errors, functions):
    """Whether the contract of each of these functions refused the code, and nothing else did."""
    goal = re.compile(r"`(?:protocol-chunks|chunk_size)-(?:impl-Chunks-)?(\w+)` has goals that its tactic doesn't prove")
    found = [goal.match(message) for message, _, _ in errors]
    return run.returncode != 0 and all(found) and {match[1] for match in found} == set(functions)


def rounds():
    """The cases, with at most one for each function in a round. A function is checked against the contracts of
    those that it calls and not against their code, so mistakes in different functions don't hide each other."""
    waiting = {}
    for case in CASES:
        waiting.setdefault(case[1], []).append(case)
    for number in range(max(map(len, waiting.values()))):
        yield [cases[number] for cases in waiting.values() if number < len(cases)]


def enclosing(work, path, line):
    """The proof that holds a line of a proof file."""
    heads = re.findall(r"^(?:abbrev )?(?:pub )?([a-z]\w*) : ", "\n".join((work / path).read_text().splitlines()[:int(line)]), re.MULTILINE)
    return heads[-1] if heads else None


def replace_once(text, before, after, where):
    if text.count(before) != 1:
        raise SystemExit(f"Expected one occurrence of {before!r} in {where}")
    return text.replace(before, after)


def change(work, source, function, before, after):
    """Replace text within one function."""
    path = work / source
    text = path.read_text()
    parts = re.split(rf"(?m)^((?: {{4}})?(?:pub(?:\(\w+\))? )?fn {function}\b.*\n)", text)
    if len(parts) != 3:
        raise SystemExit(f"Expected one function {function} in {source}")
    end = "\n    }\n" if parts[1].startswith(" ") else "\n}\n"
    body, rest = parts[2].split(end, 1)
    path.write_text(parts[0] + parts[1] + replace_once(body, before, after, function) + end + rest)
    print(f"{function}: {before!r} -> {after!r}", flush=True)


def stop(run, words):
    print(run.stdout)
    raise SystemExit(words)


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(ROOT / name, work / name)
        for name in ("src", "specs", "proofs"):
            shutil.copytree(ROOT / name, work / name)
        originals = {name: (work / name).read_text() for name in (DECODER, DIGITS, SPEC)}

        def restore():
            for name, text in originals.items():
                (work / name).write_text(text)

        run, _ = trial(work)
        if run.returncode != 0:
            stop(run, "The unchanged decoder fails")
        for cases in rounds():
            for case in cases:
                change(work, *case)
            functions = [case[1] for case in cases]
            run, errors = trial(work)
            if not refused(run, errors, functions):
                stop(run, "Not refused by exactly the contracts of " + ", ".join(functions))
            print("Each contract refuses its own.", flush=True)
            restore()

        for theorem, lemma, (function, before, after), (specified, instead) in SHARED_CASES:
            change(work, DECODER, function, before, after)
            (work / SPEC).write_text(replace_once(originals[SPEC], specified, instead, SPEC))
            run, errors = trial(work)
            places = {enclosing(work, path, line) for _, path, line in errors if path in THEOREMS}
            if run.returncode == 0 or lemma not in places or any(path not in THEOREMS for _, path, _ in errors):
                stop(run, f"Not refused by {lemma}, which {theorem} needs")
            print(f"The contracts accept it. {lemma} refuses it, which {theorem} needs", flush=True)
            restore()

        # The full build decides: it refuses a wrong decoder, and accepts an equivalent and the restored one.
        change(work, *CASES[-1])
        run, errors = bazel(work, "build", "//:fang")
        if not refused(run, errors, [CASES[-1][1]]):
            stop(run, "The build does not refuse a wrong decoder at its contract")
        restore()
        change(work, *EQUIVALENT)
        run, _ = bazel(work, "build", "//:fang")
        if run.returncode != 0:
            stop(run, "The build refuses an equivalent decoder")
        restore()
        run, _ = bazel(work, "build", "//:fang")
        if run.returncode != 0:
            stop(run, "The build refuses the restored decoder")
        print(f"Refused {len(CASES) + len(SHARED_CASES)} wrong decoders. Accepted the equivalent and the restored one.")


if __name__ == "__main__":
    main()
