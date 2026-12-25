"""Hosted-only rejection controls for HTML text escaping and the MIME lookup.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit. The
build and the attribution of its diagnostics are those of the request-head
line controls.
"""
import importlib.util
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile

_SPEC = importlib.util.spec_from_file_location(
    "check_head_lines_proofs", Path(__file__).with_name("check_head_lines_proofs.py"))
controls = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(controls)

ESCAPING = "src/html/escaping.rt"
LOOKUP = "src/mime/lookup.rt"
SPEC = "specs/Html.antt"
THEOREMS = "proofs/Html.antt"

# A wrong decision in one function, with the specification unchanged. The
# contract of that function must reject it, and nothing else may fail.
CONTRACTS = (
    (ESCAPING, "html-escaping-escape", "    if std::str::from_utf8(bytes).is_err() { return None; }\n", "",
     "invalid UTF-8 accepted"),
    (ESCAPING, "html-escaping-escape", "            b'\\'' => b\"&#x27;\",\n", "", "apostrophe kept"),
    (ESCAPING, "html-escaping-escape", "                if out.len() == cap { return None; }\n", "",
     "plain byte past the cap"),
    (ESCAPING, "html-escaping-escape", "if entity.len() > cap - out.len()", "if entity.len() >= cap - out.len()",
     "entity that fits exactly refused"),
    (LOOKUP, "mime-lookup-last_extension", "while start > 0 {", "while start > 1 {", "leading dot missed"),
    (LOOKUP, "mime-lookup-last_extension", "name.split_at(start).1", "name.split_at(start - 1).1",
     "dot kept in the extension"),
    (LOOKUP, "mime-lookup-media_type", 'b"image/svg+xml"', 'b"text/html"', "wrong media type"),
    (LOOKUP, "mime-lookup-media_type", 'b"application/octet-stream"', 'b"text/html"', "wrong fallback"),
)

# The same mistake in the code and in the specification. The contracts agree
# with it, so only the named theorem can reject it.
PAIRED = ("escaped_is_inert", ("            b'\\'' => b\"&#x27;\",\n", ""),
          ("(cond (eqb byte 34) quot (cond (eqb byte 39) apos [ byte ]))", "(cond (eqb byte 34) quot [ byte ])"),
          "apostrophe kept")

EQUIVALENT = ("if bytes.len() > cap", "if cap < bytes.len()")


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *controls.INPUTS], cwd=controls.ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-html-mime-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {name: (work / name).read_text(encoding="utf-8") for name in (ESCAPING, LOOKUP, SPEC)}
        proofs = (work / THEOREMS).read_text(encoding="utf-8")

        def plant(name, old, new):
            changed = controls.replace_one(originals[name], old, new, name)
            (work / name).write_text(changed, encoding="utf-8")

        def restore():
            for name, text in originals.items():
                (work / name).write_text(text, encoding="utf-8")

        try:
            plant(ESCAPING, *EQUIVALENT)
            if controls.build(work).returncode != 0:
                raise AssertionError("equivalent guard did not prove")
            print("equivalent guard accepted", flush=True)
            restore()

            for source, function, old, new, description in CONTRACTS:
                plant(source, old, new)
                print(f"{function} ({description}): {old!r} -> {new!r}", flush=True)
                message = f"`{function}` has goals that its tactic doesn't prove"
                controls.require_rejection(
                    controls.build(work, negative=True), function,
                    lambda found, path, _line: found == message and path == source)
                print(f"both production and test theorem reject {function}: {description}", flush=True)
                restore()

            theorem, code, specified, description = PAIRED
            plant(ESCAPING, *code)
            plant(SPEC, *specified)
            print(f"{theorem} ({description}): the code and the specification alike", flush=True)
            controls.require_rejection(
                controls.build(work, negative=True), theorem,
                lambda _found, path, line: path == THEOREMS and controls.enclosing(proofs, line) == theorem)
            print(f"the contract accepts it; both production and test theorem reject {theorem}", flush=True)
            restore()

            if controls.build(work).returncode != 0:
                raise AssertionError("restored original did not prove")
            print(f"restored original accepted; rejected {len(CONTRACTS)} contract defects and 1 paired defect",
                  flush=True)
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
