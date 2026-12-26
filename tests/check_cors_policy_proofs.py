"""Hosted-only rejection controls for the CORS policy decisions.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_head_lines_proofs import ANSWERS, INPUTS, ROOT, build, enclosing, replace_one, require_rejection


# A wrong decision in one function, with the specification unchanged: the
# file, the function as its contract names it, the edit and what it breaks.
CASES = (
    ("src/cors/lists.rt", "cors-lists-has",
     "known.as_slice() == item", "known.as_slice().eq_ignore_ascii_case(item)", "origins compared without case"),
    ("src/cors/lists.rt", "cors-lists-has_sole",
     "fields.len() == 1 && ", "fields.len() >= 1 && ", "first of several fields decides"),
    ("src/cors/lists.rt", "cors-lists-member_length",
     "if byte == b',' {", "if byte == b';' {", "names split at another byte"),
    ("src/cors/field_list.rt", "cors-field_list-impl-FieldList-contains_members",
     "if !name.is_empty() && !self.contains(name)", "if !self.contains(name)", "empty member refused"),
    ("src/cors/field_list.rt", "cors-field_list-impl-FieldList-push",
     "item.len() > room - separator", "item.len() > room", "separator not charged"),
    ("src/cors/origins.rt", "cors-origins-impl-Origins-allow_any",
     "if self.credentials || ", "if ", "wildcard with credentials"),
    ("src/cors/origins.rt", "cors-origins-impl-Origins-answer",
     "Some(false) => Some(WILDCARD),", "Some(false) => None,", "wildcard policy answers nothing"),
    ("src/protocol/whitespace.rt", "protocol-whitespace-ows",
     "byte == b' ' || byte == b'\\t'", "byte == b' '", "tab kept"),
)


def contract_of(source, function, answers):
    """The contract of `function` rejects, or a step of the answer written for one of its goals."""
    message = f"`{function}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        if path == ANSWERS:
            return (enclosing(answers, line) or "").startswith(function + "-")
        return found == message and path == source
    return accepted


def main():
    snapshot = subprocess.check_output(["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60)
    with tempfile.TemporaryDirectory(prefix="fang-cors-policy-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        answers = (work / ANSWERS).read_text(encoding="utf-8")
        if build(work).returncode != 0:
            raise AssertionError("the unchanged sources did not prove")

        for source, function, old, new, description in CASES:
            path = work / source
            original = path.read_text(encoding="utf-8")
            path.write_text(replace_one(original, old, new, source), encoding="utf-8")
            print(f"{function} ({description}): {old!r} -> {new!r}", flush=True)
            require_rejection(build(work, negative=True), function, contract_of(source, function, answers))
            print(f"both production and test theorem reject {function} at its contract: {description}", flush=True)
            path.write_text(original, encoding="utf-8")


if __name__ == "__main__":
    main()
