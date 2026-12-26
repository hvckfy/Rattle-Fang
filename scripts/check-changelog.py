"""Check the structure of CHANGELOG.md and its newest version against MODULE.bazel."""

import re
from pathlib import Path


GROUPS = (
    "Breaking changes", "Added", "Changed", "Deprecated", "Fixed", "Security",
    "Optional packages and tools",
)
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"({NUMBER})\.({NUMBER})\.({NUMBER})")
HEADING = re.compile(r"(#{1,6})(?:[ \t]+(.*?))?[ \t]*")
LIST_MARKER = r"(?:[-+*]|[0-9]{1,9}[.)])(?=[ \t]|$)"
BLOCK_PREFIX = re.compile(rf"[ \t]*(?:(?:>|{LIST_MARKER})[ \t]*)*")
FENCE = re.compile(r"(`{3,}|~{3,})(.*)")
UNDERLINE = re.compile(r" {0,3}(?:=+|-+|(?:[*_-][ \t]*){3,})[ \t]*")
TOOLCHAIN = re.compile(
    rf", built and checked with Rattle `([0-9a-f]{{40}})` and Bazel `({NUMBER}\.{NUMBER}\.{NUMBER})`\."
)
# Both tags predate the changelog. Keep their sections and their original build pins.
BACKFILL_VERSIONS = ("0.1.0", "0.2.0")
BACKFILL_TOOLCHAIN = ("3237c1496bb7566637d2bacf51c67d8c984d4e56", "9.3.1")
MODULE_CALL = re.compile(r"(?:^|[^A-Za-z0-9_.])module\s*\(")
MODULE_ARGUMENTS = re.compile(r"(?:^|[^A-Za-z0-9_.])module\s*\(([^)]*)\)")
VERSION_KEY = re.compile(r"(?:^|[\s(,])version\s*=")
VERSION_VALUE = re.compile(r'(?:^|[\s(,])version\s*=\s*"([^"]*)"\s*(?:,|$)')


def module_version(text):
    """Return the one canonical version of the single module() call, as package-source.sh reads it."""
    joined = " ".join(line.partition("#")[0] for line in text.split("\n"))
    call = MODULE_ARGUMENTS.search(joined)
    if len(MODULE_CALL.findall(joined)) != 1 or not call:
        return None
    value = VERSION_VALUE.search(call[1])
    if len(VERSION_KEY.findall(call[1])) != 1 or not value or not VERSION.fullmatch(value[1]):
        return None
    return value[1]


def release_error(version, lines):
    if len(lines) != 1:
        return "must have one canonical release line"
    line = lines[0]
    link = f"[v{version}](https://github.com/hvckfy/Rattle-Fang/releases/tag/v{version})"
    prefix = f"Release {link}"
    if not line.startswith(prefix) or line.count(link) != 1:
        return f"must link its release tag v{version} once"
    pins = TOOLCHAIN.fullmatch(line, len(prefix))
    if not pins:
        return "must end its release line with ', built and checked with Rattle `<40 hex digits>` and Bazel `X.Y.Z`.'"
    if version in BACKFILL_VERSIONS and pins.groups() != BACKFILL_TOOLCHAIN:
        return f"must use the toolchain of tag v{version}"
    return None


def outside_code(lines, errors):
    """Yield fence openers for item validation, skipping their code and aligned closers."""
    fence = None
    for number, line in enumerate(lines, 2):
        stripped = line.strip(" \t")
        if not stripped:
            continue
        if fence:
            if fence.fullmatch(stripped):
                if line.rstrip(" \t") != indent + stripped:
                    errors.append(f"CHANGELOG.md:{number}: closing code fence must align with its opener")
                fence = None
            elif not line.startswith(indent):
                errors.append(f"CHANGELOG.md:{number}: code must stay inside the list item")
            continue
        prefix = BLOCK_PREFIX.match(line)[0]
        body = line[len(prefix):]
        marker = FENCE.fullmatch(body)
        if marker and (marker[1][0] == "~" or "`" not in marker[2]):
            if prefix in ("", "- ", "  "):
                fence = re.compile(rf"{marker[1][0]}{{{len(marker[1])},}}")
                opened = number
                indent = " " * len(prefix)
            else:
                errors.append(f"CHANGELOG.md:{number}: unsupported code fence prefix")
        yield number, line, body
    if fence:
        errors.append(f"CHANGELOG.md:{opened}: unclosed code fence")


def check(text, declared):
    """Return the diagnostics for a changelog and the number of its version sections."""
    errors = []
    sections = []
    section = group = None
    lines = text.split("\n")

    def close_group():
        if group and not group["entries"]:
            errors.append(f'CHANGELOG.md:{group["line"]}: group "{group["name"]}" has no entries')

    def close_section():
        close_group()
        if not section or section["version"] is None:
            return
        name, line = section["name"], section["line"]
        if not section["groups"]:
            errors.append(f"CHANGELOG.md:{line}: version {name} has no entries")
        error = release_error(name, section["releases"])
        if error:
            errors.append(f"CHANGELOG.md:{line}: version {name} {error}")

    if lines[0] != "# Changelog":
        errors.append('CHANGELOG.md:1: the first line must be "# Changelog"')
    for number, line, body in outside_code(lines[1:], errors):
        heading = HEADING.fullmatch(line)
        if heading:
            level, title = len(heading[1]), heading[2] or ""
            if level == 2:
                close_section()
                group = None
                version = VERSION.fullmatch(title)
                section = {"name": title, "line": number, "version": None, "releases": [], "groups": []}
                if not sections and title != "Unreleased":
                    errors.append(f'CHANGELOG.md:{number}: the first section must be "## Unreleased"')
                if title == "Unreleased":
                    if sections:
                        errors.append(f'CHANGELOG.md:{number}: "## Unreleased" must be the first section')
                elif not version:
                    errors.append(f'CHANGELOG.md:{number}: section "{title}" is not a canonical version X.Y.Z')
                else:
                    # Canonical decimal parts compare numerically by digit count, then spelling.
                    section["version"] = tuple((len(part), part) for part in version.groups())
                    above = next((item for item in reversed(sections) if item["version"]), None)
                    if above and section["version"] >= above["version"]:
                        errors.append(
                            f'CHANGELOG.md:{number}: version {title} must be lower than {above["name"]}, '
                            "the version above it"
                        )
                sections.append(section)
            elif level == 3:
                close_group()
                group = {"name": title, "line": number, "entries": 0}
                if not section:
                    errors.append(f'CHANGELOG.md:{number}: group "{title}" is outside a section')
                elif title not in GROUPS:
                    errors.append(f'CHANGELOG.md:{number}: unknown group "{title}"')
                else:
                    if section["groups"] and GROUPS.index(title) <= GROUPS.index(section["groups"][-1]):
                        errors.append(f'CHANGELOG.md:{number}: group "{title}" is repeated or out of order')
                    section["groups"].append(title)
            else:
                errors.append(f"CHANGELOG.md:{number}: only ## sections and ### groups are supported")
            continue
        if not body and line.lstrip(" \t").startswith("-"):
            errors.append(f"CHANGELOG.md:{number}: empty list item")
            continue
        entry = re.match(r"- \S", line)
        if group and entry:
            group["entries"] += 1
        if HEADING.fullmatch(body):
            errors.append(f"CHANGELOG.md:{number}: a heading must start in the first column")
        elif re.match(r"<[A-Za-z!/?]", body):
            # An HTML block or comment would hide the lines that follow it from a reader.
            errors.append(f"CHANGELOG.md:{number}: a line must not start with raw HTML")
        elif UNDERLINE.fullmatch(line) or UNDERLINE.fullmatch(body):
            errors.append(f"CHANGELOG.md:{number}: setext headings and thematic breaks are not supported")
        elif group:
            if not entry and not (line.startswith("  ") and group["entries"]):
                errors.append(f'CHANGELOG.md:{number}: expected a "- " item in group "{group["name"]}"')
        elif re.match(LIST_MARKER, line.lstrip(" \t>")):
            errors.append(f"CHANGELOG.md:{number}: list item outside a group")
        elif section and section["version"] and line.startswith("Release "):
            section["releases"].append(line)
        elif section and (section["version"] or section["name"] == "Unreleased"):
            errors.append(f"CHANGELOG.md:{number}: expected a ### group")
    close_section()

    versions = [item for item in sections if item["version"]]
    if declared is None:
        errors.append("MODULE.bazel: expected one module() call with one canonical version X.Y.Z")
    elif not versions:
        errors.append(f"CHANGELOG.md: no section for version {declared} of MODULE.bazel")
    elif versions[0]["name"] != declared:
        errors.append(
            f'CHANGELOG.md:{versions[0]["line"]}: the newest version {versions[0]["name"]} '
            f"is not version {declared} of MODULE.bazel"
        )
    # Check history after parsing succeeds so a malformed heading gets its own diagnostic.
    if not errors:
        present = {item["name"] for item in versions}
        for version in BACKFILL_VERSIONS:
            if version not in present:
                errors.append(f"CHANGELOG.md: missing published version {version}")
    return errors, len(versions)


def read_file(name):
    path = Path(name)
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"{name}: expected a regular file")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise SystemExit(f"{name}: expected UTF-8") from error
    except OSError as error:
        raise SystemExit(f"{name}: {error}") from error
    if text.startswith("\ufeff"):
        raise SystemExit(f"{name}: unexpected byte order mark")
    return text


def main():
    errors, versions = check(read_file("CHANGELOG.md"), module_version(read_file("MODULE.bazel")))
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Checked CHANGELOG.md: {versions} version sections below Unreleased; no errors.")


if __name__ == "__main__":
    main()
