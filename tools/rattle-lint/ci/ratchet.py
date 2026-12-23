#!/usr/bin/env python3
"""Compare already-validated native lint inventory rows produced by the reviewed tool.

Identity is (exact path, stable rule, exact symbol), with multiplicity. Lines,
columns and display messages are evidence, not identity. This is not a proof
checker, an exemption generator or a statement about unexamined declarations.
"""
from collections import Counter

DEFINITE = frozenset(("RL001", "RL002", "RL003", "RL004"))
ANALYZED_SUBSETS = frozenset(("supported-subset", "declaration-headers-only"))
COVERAGE = ANALYZED_SUBSETS | {"invalid", "excluded", "unsupported"}


def count_rows(rows, *, suppressed=False):
    items = Counter()
    for entry in rows:
        rule, symbol = entry["rule"], entry["symbol"]
        if suppressed:
            if rule not in DEFINITE | {"RL000"} or entry["severity"] != "suppressed":
                raise ValueError("unexpected suppressed rule/severity")
        elif rule not in DEFINITE:
            if rule not in {"RL090", "RL091", "RL092"}:
                raise ValueError("unexpected coverage rule")
            continue
        elif entry["severity"] != "error":
            raise ValueError("unexpected definite severity")
        items[(rule, symbol)] += 1
    return items


def added_counts(old, new):
    return [{"rule": r, "symbol": s, "count": n}
            for (r, s), n in sorted((new - old).items())]


def compare_rows(before, after):
    """Inputs contain *all* selected blobs (old/new) read by the same base tool."""
    new_findings, resolved, manual, failures = [], [], [], []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        # Do not grant rename credit: path is part of the obligation's identity.
        older = count_rows(old["findings"]) if old else Counter()
        newer = count_rows(new["findings"]) if new else Counter()
        for row in added_counts(older, newer):
            new_findings.append(dict(path=path, **row))
        # A narrower projection can hide names rather than fix them. A new
        # suppression is not a fix either. Count only an unmasked disappearance
        # at the same or broader analyzed scope; the label is not a proof.
        narrower = bool(old and new and old["coverage"] == "supported-subset"
                        and new["coverage"] == "declaration-headers-only")
        if new and new["coverage"] in ANALYZED_SUBSETS and not narrower:
            masked = count_rows(new["suppressions"], suppressed=True)
            previously_masked = count_rows(old["suppressions"], suppressed=True) if old else Counter()
            for row in added_counts(newer + (masked - previously_masked), older):
                resolved.append(dict(path=path, **row))
        if not new:
            continue  # Deleted source is not proof that its findings were fixed.
        if (old is not None and old["coverage"] not in COVERAGE) or new["coverage"] not in COVERAGE:
            raise ValueError("unknown lint coverage class")
        if old and old["blob"] == new["blob"]:
            if old != new:
                raise ValueError("reviewed tool returned different rows for the same blob/path")
            continue
        prior = old["coverage"] if old else "absent"
        current = new["coverage"]
        if current == "invalid":
            failures.append(dict(path=path, reason="invalid-or-limited-input"))
        elif current not in ANALYZED_SUBSETS:
            manual.append(dict(path=path, reason="changed-source-not-fully-covered",
                               before=prior, after=current))
        elif old and prior == "supported-subset" and current == "declaration-headers-only":
            manual.append(dict(path=path, reason="narrower-declaration-only-coverage",
                               before=prior, after=current))
        elif current == "declaration-headers-only":
            # A change in the opaque body can have no naming signal at all.
            # Even newly gained header coverage is not a full-file clearance.
            manual.append(dict(path=path, reason="changed-source-headers-only",
                               before=prior, after=current))
        suppressed_old = count_rows(old["suppressions"], suppressed=True) if old else Counter()
        for row in added_counts(suppressed_old, count_rows(new["suppressions"], suppressed=True)):
            manual.append(dict(path=path, reason="additional-scoped-suppression", **row))
    return {"introduced_definite": new_findings, "no_longer_reported": resolved,
            "manual_source_reviews": manual, "invalid_inputs": failures}
