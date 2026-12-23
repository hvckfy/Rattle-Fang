#!/usr/bin/env python3
"""Read selected *literal* Starlark rule arguments as inert syntax. Never evaluate them."""
import ast
import re

FIELDS = {"axioms", "unproved", "proved", "proves_on_build", "fallback"}
KEY = re.compile(r"[A-Za-z0-9@_./:+-]{1,256}\Z")
DYNAMIC = ("dynamic",)
ABSENT = ("absent",)


def simple_string(node):
    return node.value if (isinstance(node, ast.Constant) and type(node.value) is str
                          and KEY.fullmatch(node.value)) else None


def literal(field, node):
    if field in {"axioms", "unproved"}:
        if not isinstance(node, (ast.List, ast.Tuple)) or len(node.elts) > 1024:
            return DYNAMIC
        values = [simple_string(item) for item in node.elts]
        if any(value is None for value in values):
            return DYNAMIC
        return ("strings", tuple(sorted(set(values))))
    if isinstance(node, ast.Constant) and type(node.value) is bool:
        return ("bool", node.value)
    return DYNAMIC


def literal_rules(raw):
    """Only direct top-level named calls; macros/control flow require manual review."""
    if len(raw) > 131072:
        return {}, True
    try:
        # Python's overlapping expression syntax is used only for the subset
        # we explicitly recognize. No eval/exec/import or Starlark runtime.
        tree = ast.parse(raw.decode("utf-8"), mode="exec")
        if sum(1 for _ in ast.walk(tree)) > 16384:
            return {}, True
    except (SyntaxError, UnicodeError, RecursionError, ValueError):
        return {}, True
    rules = {}
    uncertain = False
    for statement in tree.body:
        if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
                and isinstance(statement.value.func, ast.Name)):
            uncertain = True
            continue
        call = statement.value
        if call.func.id == "load":
            # Imports and transitive wrapper definitions are not resolved here.
            continue
        kwargs = {k.arg: k.value for k in call.keywords}
        if (None in kwargs or len(kwargs) != len(call.keywords) or call.args
                or not simple_string(kwargs.get("name"))):
            uncertain = True
            continue
        name = (call.func.id, simple_string(kwargs["name"]))
        if name in rules:
            return {}, True
        fields = {}
        for field in sorted(FIELDS & kwargs.keys()):
            fields[field] = literal(field, kwargs[field])
            uncertain |= fields[field] == DYNAMIC
        rules[name] = fields
    return rules, uncertain


def compare_literals(path, before, after):
    """All changed policy inputs still require human review, including opaque ones."""
    old, old_unknown = literal_rules(before)
    new, new_unknown = literal_rules(after)
    items = []
    for key in sorted(old.keys() | new.keys()):
        was, now = old.get(key, {}), new.get(key, {})
        for field in sorted(was.keys() | now.keys()):
            left, right = was.get(field, ABSENT), now.get(field, ABSENT)
            if left == right:
                continue
            entry = {"path": path, "rule_kind": key[0], "target": key[1],
                     "field": field, "before": left, "after": right,
                     "classification": "literal-policy-change"}
            if DYNAMIC in (left, right):
                entry["classification"] = "dynamic-expression-review"
            elif (field in {"axioms", "unproved"} and left[0] == "strings"
                  and right[0] == "strings" and set(right[1]) - set(left[1])):
                entry["classification"] = "new-literal-trust-entries"
            elif field in {"proved", "proves_on_build"} and left == ("bool", True) and right == ("bool", False):
                entry["classification"] = "literal-proof-check-disabled"
            elif field == "fallback" and left == ("bool", False) and right == ("bool", True):
                entry["classification"] = "literal-fallback-enabled"
            items.append(entry)
    return {"changes": items, "outside_literal_subset": bool(old_unknown or new_unknown)}
