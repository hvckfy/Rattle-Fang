"""Semantic controls for the HTTP/2 field mapping and list fold.

Both theorem actions must reject each changed decision. Use the same
snapshot for equivalent spellings and the restored native protocol test.
"""
import importlib.util
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile


def load(name, relative):
    loader = importlib.util.spec_from_file_location(name, Path(__file__).parent / relative)
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    return module


proof = load("close", "check_http2_close.py")
native = load("readiness", "readiness_identity/check_proofs.py")
SOURCE = "src/http2_fields/bounds.rt"
# Extend the selected source set for this checker only. The shared checker
# binds it to both theorem owners and the exact generated native test list.
native.FANG_SOURCE_PATHS = tuple(dict.fromkeys((*native.FANG_SOURCE_PATHS,
    SOURCE, "src/http2_fields.rt", "src/hpack_context.rt", "src/hpack.rt")))
CASES = (
    ("list_room", "if count > MAX_FIELDS { return None; }", "if count >= MAX_FIELDS { return None; }"),
    ("list_room", "Some(ceiling.min(MAX_LIST_BYTES))", "Some(ceiling)"),
    ("debit_field", "crate::hpack_context::field_cost(name, value)", "crate::hpack_context::field_cost(name, 0)"),
    ("debit_field", "if cost > left { return None; }", "if cost >= left { return None; }"),
    ("debit_field", "Some(left - cost)", "Some(left)"),
    ("body_progress", "current.checked_add(additional)", "current.checked_add(0)"),
    ("body_progress", "if total > limit { return Err(Error::Limit); }", "if total >= limit { return Err(Error::Limit); }"),
    ("body_progress", "if total > limit { return Err(Error::Limit); }", "if total > limit { return Err(Error::Malformed); }"),
    ("body_progress", "if total > size { return Err(Error::Malformed); }", "if total >= size { return Err(Error::Malformed); }"),
    ("complete_length", "Some(size) => body == size,", "Some(size) => body <= size,"),
    ("value_octet", "byte == b'\\t' || (byte >= b' ' && byte != 127)", "byte == b'\\n' || (byte >= b' ' && byte != 127)"),
    ("value_octet", "byte == b'\\t' || (byte >= b' ' && byte != 127)", "byte == b'\\t' || (byte >= b' ' && byte != 126)"),
    ("trailer_prefix_forbidden", "name.starts_with(b\"if-\")", "name.starts_with(b\"if\")"),
    ("trailer_prefix_forbidden", "name.starts_with(b\"sec-websocket-\")", "name.starts_with(b\"sec-websocketx-\")"),
    ("list_cost", "Some(limit - left)", "Some(limit)"),
    ("value_valid", "if first && trailing", "if first && !trailing"),
    ("value_valid", "    !trailing\n}", "    true\n}"),
    ("set_pseudo", "regular || slot.is_some()", "regular && slot.is_some()"),
    ("join_cookie", 'first.extend_from_bytes(b"; ");', 'first.extend_from_bytes(b", ");'),
    ("status_code", "first > b'5'", "first > b'6'"),
    ("response_policy", "allow_body: !bodyless", "allow_body: true"),
)
EQUIVALENTS = (
    ("list_room", "if count > MAX_FIELDS { return None; }", "if MAX_FIELDS < count { return None; }"),
    ("body_progress", "if total > size { return Err(Error::Malformed); }", "if size < total { return Err(Error::Malformed); }"),
)


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *proof.INPUTS], cwd=proof.ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-http2-fields-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        path = work / SOURCE
        original = path.read_text(encoding="utf-8")

        def positive(text, name):
            path.write_text(text, encoding="utf-8")
            if proof.build(work).returncode:
                raise AssertionError(f"failed positive proof control: {name}")
            evidence = {}
            if native.test(work, evidence).returncode or not evidence.get("native_roster"):
                raise AssertionError(f"failed native control: {name}")

        try:
            positive(original, "original")
            combined = original
            for name, old, new in EQUIVALENTS:
                changed = proof.replace_one(original, old, new, SOURCE)
                positive(changed, name)
                combined = proof.replace_one(combined, old, new, SOURCE)
            positive(combined, "combined")
            for name, old, new in CASES:
                path.write_text(proof.replace_one(original, old, new, SOURCE), encoding="utf-8")
                goal = "http2_fields-bounds-" + name
                diagnostic = f"`{goal}` has goals that its tactic doesn't prove"
                print(f"{goal}: {old!r} -> {new!r}", flush=True)
                proof.require_rejection(proof.build(work, negative=True), goal,
                                        lambda message, location, line: message == diagnostic and location == SOURCE)
            positive(original, "restored")
            if path.read_bytes() != original.encode():
                raise AssertionError("did not restore the original tested source")
            print(f"Both theorem actions rejected {len(CASES)} field mutations", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
