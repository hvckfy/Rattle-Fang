"""Match the source catalog against tracked top-level package module declarations."""

import ast
import re
import subprocess
from pathlib import Path


ROW = re.compile(
    r"\| \[([^\]]+)\]\(\.\./packages/([^/]+)/README\.md\) "
    r"\| `([^`]+)` \| `([^`]+)` \| (Present|Absent) \| [^|]+ \|"
)


def module_identity(source):
    calls = [
        node.value for node in ast.parse(source).body
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name) and node.value.func.id == "module"
    ]
    if len(calls) != 1:
        raise ValueError("expected one module declaration")
    values = {kw.arg: kw.value for kw in calls[0].keywords}
    if not all(
        isinstance(values.get(k), ast.Constant) and isinstance(values[k].value, str)
        and values[k].value for k in ("name", "version")
    ):
        raise ValueError("expected literal nonempty name and version")
    return values["name"].value, values["version"].value


def catalog_identities(document):
    entries = {}
    for line in document.splitlines():
        if line.startswith("| [") and "../packages/" in line:
            match = ROW.fullmatch(line)
            if not match:
                raise ValueError(f"malformed package row: {line}")
            label, directory, name, version, _ = match.groups()
            if label != directory or directory in entries:
                raise ValueError(f"duplicate or mismatched package row: {directory}")
            entries[directory] = (name, version)
    return entries


def mismatches(modules, entries):
    errors = []
    for directory in sorted(modules.keys() | entries.keys()):
        if directory not in entries:
            errors.append(f"{directory}: missing catalog row")
        elif directory not in modules:
            errors.append(f"{directory}: no tracked top-level module")
        elif modules[directory] != entries[directory]:
            errors.append(f"{directory}: expected {modules[directory]}, found {entries[directory]}")
    return errors


def main():
    tracked = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    paths = [
        Path(name) for name in tracked
        if name.startswith("packages/") and name.endswith("/MODULE.bazel")
        and len(Path(name).parts) == 3
    ]
    modules = {
        path.parent.name: module_identity(path.read_text(encoding="utf-8"))
        for path in paths
    }
    entries = catalog_identities(Path("docs/PACKAGE_EXTENSIONS.md").read_text(encoding="utf-8"))
    errors = mismatches(modules, entries)
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Checked {len(modules)} top-level package declarations.")


if __name__ == "__main__":
    main()
