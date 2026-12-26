"""Hosted-only rejection controls for HTML text escaping and the MIME lookup.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit. The
build and the attribution of its diagnostics are those of the request-head
line controls. The native run of a positive control is that of the readiness
identity controls: it compares the published test program with its verdict byte
by byte, requires `--no-fallback` and an empty axiom ledger, and matches the
results with the configured test list.
"""
import argparse
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


def sibling(name, path):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


controls = sibling("check_head_lines_proofs", "check_head_lines_proofs.py")
native = sibling("check_readiness_proofs", "readiness_identity/check_proofs.py")

ESCAPING = "src/html/escaping.rt"
LOOKUP = "src/mime/lookup.rt"
SPEC = "specs/Html.antt"
THEOREMS = "proofs/Html.antt"

# Every native test of the two modules: a missing, renamed or new one fails.
TESTS = (
    "fang::html::escapes_entities_and_preserves_other_utf8",
    "fang::html::every_ascii_byte_is_kept_or_spelled_as_its_entity",
    "fang::html::expansion_is_bounded_for_each_entity_width",
    "fang::html::invalid_utf8_is_rejected",
    "fang::html::output_is_bounded_by_body_limit",
    "fang::mime::documented_extensions_ignore_ascii_case",
    "fang::mime::only_the_last_extension_is_considered",
    "fang::mime::unmatched_names_use_the_binary_fallback",
)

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
    (LOOKUP, "mime-lookup-is_spelled", "    extension.eq_ignore_ascii_case(name)\n",
     "    !extension.eq_ignore_ascii_case(name)\n", "comparison inverted"),
    (LOOKUP, "mime-lookup-media_type", 'b"image/svg+xml"', 'b"text/html"', "wrong media type"),
    (LOOKUP, "mime-lookup-media_type", 'b"application/octet-stream"', 'b"text/html"', "wrong fallback"),
)

# The same mistake in the code and in the specification. The contracts agree
# with it, so only the named theorem can reject it.
PAIRED = ("escaped_is_inert", ("            b'\\'' => b\"&#x27;\",\n", ""),
          ("(cond (eqb byte 34) quot (cond (eqb byte 39) apos [ byte ]))", "(cond (eqb byte 34) quot [ byte ])"),
          "apostrophe kept")

EQUIVALENT = (
    (ESCAPING, "if bytes.len() > cap", "if cap < bytes.len()"),
    (LOOKUP, "while start > 0 {", "while 0 < start {"),
)


def contract_of(function, source, answers):
    """The contract of `function` rejects, or the answer written for that contract."""
    message = f"`{function}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        if path == controls.ANSWERS:
            return (controls.enclosing(answers, line) or "").startswith(function + "-")
        return found == message and path == source
    return accepted


def accept(work, description):
    """Prove the snapshot, publish its verdict and run exactly the expected tests of the two modules."""
    if controls.build(work).returncode != 0:
        raise AssertionError(f"{description} did not prove")
    evidence = {"sources": {name: hashlib.sha256((work / name).read_bytes()).hexdigest()
                            for name in (ESCAPING, LOOKUP, SPEC)}}
    run = native.test(work, evidence=evidence)
    if run.returncode != 0:
        raise AssertionError(f"{description} did not pass its native tests")
    ran = sorted(re.findall(r"^ok[ \t]+(fang::(?:html|mime)::\S+)$", run.stdout, re.MULTILINE))
    if ran != sorted(TESTS):
        raise AssertionError(f"wrong native tests of the two modules for {description}: {ran}")
    evidence["tests"] = ran
    print(f"{description} accepted: " + json.dumps(evidence, sort_keys=True), flush=True)
    return evidence


def main(record):
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *controls.INPUTS], cwd=controls.ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-html-mime-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {name: (work / name).read_text(encoding="utf-8") for name in (ESCAPING, LOOKUP, SPEC)}
        proofs = (work / THEOREMS).read_text(encoding="utf-8")
        answers = (work / controls.ANSWERS).read_text(encoding="utf-8")

        def plant(name, old, new):
            changed = controls.replace_one(originals[name], old, new, name)
            (work / name).write_text(changed, encoding="utf-8")

        def restore():
            for name, text in originals.items():
                (work / name).write_text(text, encoding="utf-8")

        try:
            for change in EQUIVALENT:
                plant(*change)
            equivalent = accept(work, "equivalent guards")
            restore()

            for source, function, old, new, description in CONTRACTS:
                plant(source, old, new)
                print(f"{function} ({description}): {old!r} -> {new!r}", flush=True)
                controls.require_rejection(
                    controls.build(work, negative=True), function, contract_of(function, source, answers))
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

            restored = accept(work, "restored original")
            print(f"rejected {len(CONTRACTS)} contract defects and 1 paired defect", flush=True)
            record.write_text(json.dumps({
                "snapshot_sha256": hashlib.sha256(snapshot).hexdigest(),
                "equivalent": equivalent, "restored": restored,
                "rejected": [[function, description] for _, function, _, _, description in CONTRACTS]
                            + [[theorem, description]],
            }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, required=True)
    main(parser.parse_args().record)
