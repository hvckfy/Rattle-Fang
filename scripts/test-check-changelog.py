"""Exercise the changelog checker with accepted and rejected changelogs in a temporary directory."""

import subprocess
import sys
import tempfile
from pathlib import Path


checker = Path(__file__).with_name("check-changelog.py").resolve()
failures = []

MODULE = 'module(\n    name = "fang",\n    version = "{}",\n)\n\nbazel_dep(name = "rattle")\n'
RATTLE = "3237c1496bb7566637d2bacf51c67d8c984d4e56"


def released(version, body="### Added\n\n- First entry.\n", rattle=RATTLE, bazel="9.3.1"):
    link = f"[v{version}](https://github.com/hvckfy/Rattle-Fang/releases/tag/v{version})"
    return f"## {version}\n\nRelease {link}, built and checked with Rattle `{rattle}` and Bazel `{bazel}`.\n\n{body}"


def changelog(*sections, title="# Changelog\n\nIntroduction with a [link](docs/VERSIONING.md).\n\n"):
    return title + "\n".join(sections)


UNRELEASED = "## Unreleased\n\n### Added\n\n- An entry\n  that continues.\n\n  - A nested item.\n"
EMPTY = "## Unreleased\n"
BAD_TOOLCHAIN = "must end its release line with ', built and checked with Rattle `<40 hex digits>` and Bazel `X.Y.Z`.'"
HISTORY = (released("0.2.0"), released("0.1.0"))
ACCEPTED = [
    # (MODULE.bazel version, changelog)
    ("0.2.0", changelog(EMPTY, released("0.2.0", "### Added\n\n- The limit is\n  < 64 KiB per call.\n"), released("0.1.0"))),
    ("0.2.0", changelog(UNRELEASED, *HISTORY)),
    ("0.2.0", changelog(EMPTY, *HISTORY)),
    ("0.2.0", changelog(EMPTY, released("0.2.0"), released("0.1.1"), released("0.1.0"))),
    ("0.3.0", changelog(EMPTY, released("0.3.0", rattle="a" * 40, bazel="10.0.0"),
                         released("0.2.0"), released("0.1.0"))),
    ("10.0.20", changelog(EMPTY, released("10.0.20"), released("9.12.3"), *HISTORY)),
    ("0.2.0", changelog(
        "## Unreleased\n\n### Breaking changes\n\n- One.\n\n### Added\n\n- Two.\n\n### Changed\n\n- Three.\n\n"
        "### Deprecated\n\n- Four.\n\n### Fixed\n\n- Five.\n\n### Security\n\n- Six.\n\n"
        "### Optional packages and tools\n\n- Seven.\n",
        *HISTORY)),
    ("0.2.0", changelog(
        "## Unreleased\n\n### Added\n\n- An example:\n\n  ```rattle\n  ## not a section\n  ### Unknown\n  ```\n",
        *HISTORY)),
    ("0.2.0", changelog(EMPTY, released("0.2.0", "### Fixed\n\n- One.\n- Two.\n"), released("0.1.0"))),
    ("0.2.0", changelog(
        "## Unreleased\n\n### Added\n\n- A longer fence:\n\n  ````\n  ```\n  ## 0.0.9\n  ````\n",
        *HISTORY)),
    ("0.2.0", changelog(
        "## Unreleased\n\n### Added\n\n- Another marker:\n\n  ```\n  ~~~\n  ## 0.0.9\n  ```\n",
        *HISTORY)),
    ("0.2.0", changelog(EMPTY, released("0.2.0", "### Added\n\n- ```rattle``` is inline code.\n"), released("0.1.0"))),
    ("0.2.0", changelog(EMPTY, released("0.2.0", "### Added\n\n- ```rattle\n  ## Text\n  ````\n- Two.\n"), released("0.1.0"))),
    ("0.2.0", changelog(EMPTY, released("0.2.0", "### Added\n\n- ~~~\n  <!--\n\n  # Text\n  ~~~\n"), released("0.1.0"))),
]
REJECTED = [
    # (MODULE.bazel text or version, changelog, expected diagnostics)
    ("0.2.0", changelog(EMPTY, released("0.2.0")),
     ["CHANGELOG.md: missing published version 0.1.0"]),
    ("0.3.0", changelog(EMPTY, released("0.3.0"), released("0.1.0")),
     ["CHANGELOG.md: missing published version 0.2.0"]),
    ("0.3.0", changelog(EMPTY, released("0.3.0")),
     ["CHANGELOG.md: missing published version 0.1.0", "CHANGELOG.md: missing published version 0.2.0"]),
    ("0.2.0", changelog("## Unreleased\n\n### Added\n\n- Example\n\n  ```\n  ## 0.1.0\n  ```\n", released("0.2.0")),
     ["CHANGELOG.md: missing published version 0.1.0"]),
    ("0.1.0", "# Changes\n\n" + EMPTY + "\n" + released("0.1.0"),
     ['CHANGELOG.md:1: the first line must be "# Changelog"']),
    ("0.1.0", "",
     ['CHANGELOG.md:1: the first line must be "# Changelog"', "CHANGELOG.md: no section for version 0.1.0 of MODULE.bazel"]),
    ("0.1.0", changelog(released("0.1.0")),
     ['CHANGELOG.md:5: the first section must be "## Unreleased"']),
    ("0.1.0", changelog("Intro.\u2028## Unreleased\n", released("0.1.0")),
     ['CHANGELOG.md:7: the first section must be "## Unreleased"']),
    ("0.1.0", changelog(released("0.1.0"), EMPTY),
     ['CHANGELOG.md:5: the first section must be "## Unreleased"',
      'CHANGELOG.md:13: "## Unreleased" must be the first section']),
    ("0.1.0", changelog(EMPTY, released("0.1.0"), UNRELEASED),
     ['CHANGELOG.md:15: "## Unreleased" must be the first section']),
    ("0.1.0", changelog(EMPTY, released("0.1.0"), released("0.1.0")),
     ["CHANGELOG.md:15: version 0.1.0 must be lower than 0.1.0, the version above it"]),
    ("0.1.1", changelog(EMPTY, released("0.1.0"), released("0.1.1")),
     ["CHANGELOG.md:15: version 0.1.1 must be lower than 0.1.0, the version above it",
      "CHANGELOG.md:7: the newest version 0.1.0 is not version 0.1.1 of MODULE.bazel"]),
    ("0.10.0", changelog(EMPTY, released("0.9.0"), released("0.10.0")),
     ["CHANGELOG.md:15: version 0.10.0 must be lower than 0.9.0, the version above it",
      "CHANGELOG.md:7: the newest version 0.9.0 is not version 0.10.0 of MODULE.bazel"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("## 0.1.0", "## v0.1.0")),
     ['CHANGELOG.md:7: section "v0.1.0" is not a canonical version X.Y.Z',
      "CHANGELOG.md: no section for version 0.1.0 of MODULE.bazel"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("## 0.1.0", "## 0.1")),
     ['CHANGELOG.md:7: section "0.1" is not a canonical version X.Y.Z',
      "CHANGELOG.md: no section for version 0.1.0 of MODULE.bazel"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("## 0.1.0", "## 00.1.0")),
     ['CHANGELOG.md:7: section "00.1.0" is not a canonical version X.Y.Z',
      "CHANGELOG.md: no section for version 0.1.0 of MODULE.bazel"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("## 0.1.0", "## 0.1.0 (first release)")),
     ['CHANGELOG.md:7: section "0.1.0 (first release)" is not a canonical version X.Y.Z',
      "CHANGELOG.md: no section for version 0.1.0 of MODULE.bazel"]),
    ("0.2.0", changelog(UNRELEASED, released("0.1.0")),
     ["CHANGELOG.md:14: the newest version 0.1.0 is not version 0.2.0 of MODULE.bazel"]),
    ("0.1.0", changelog(EMPTY, released("0.2.0"), released("0.1.0")),
     ["CHANGELOG.md:7: the newest version 0.2.0 is not version 0.1.0 of MODULE.bazel"]),
    ("0.1.0", changelog(EMPTY),
     ["CHANGELOG.md: no section for version 0.1.0 of MODULE.bazel"]),
    ("0.1.0", changelog("- Stray.\n", EMPTY, released("0.1.0")),
     ["CHANGELOG.md:5: list item outside a group"]),
    ("0.1.0", changelog("> - Stray.\n", EMPTY, released("0.1.0")),
     ["CHANGELOG.md:5: list item outside a group"]),
    ("0.1.0", changelog("## Unreleased\n\n- Stray.\n", released("0.1.0")),
     ["CHANGELOG.md:7: list item outside a group"]),
    ("0.1.0", changelog("## Unreleased\n\n  * Stray.\n\n### Fixed\n\n- A fix.\n", released("0.1.0")),
     ["CHANGELOG.md:7: list item outside a group"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "- Stray.\n\n### Added\n\n- Good.\n")),
     ["CHANGELOG.md:11: list item outside a group"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("Release ", "1. Stray.\nRelease ")),
     ["CHANGELOG.md:9: list item outside a group"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "Not released.\n\n### Added\n\n- Good.\n")),
     ["CHANGELOG.md:11: expected a ### group"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("Release ", "Not released.\nRelease ")),
     ["CHANGELOG.md:9: expected a ### group"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("Release ", "Release duplicate.\nRelease ")),
     ["CHANGELOG.md:7: version 0.1.0 must have one canonical release line"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Removed\n\n- One.\n")),
     ['CHANGELOG.md:11: unknown group "Removed"', "CHANGELOG.md:7: version 0.1.0 has no entries"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### added\n\n- One.\n")),
     ['CHANGELOG.md:11: unknown group "added"', "CHANGELOG.md:7: version 0.1.0 has no entries"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Fixed\n\n- One.\n\n### Added\n\n- Two.\n")),
     ['CHANGELOG.md:15: group "Added" is repeated or out of order']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n### Added\n\n- Two.\n")),
     ['CHANGELOG.md:15: group "Added" is repeated or out of order']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n### Fixed\n\n- One.\n")),
     ['CHANGELOG.md:11: group "Added" has no entries']),
    ("0.1.0", changelog("## Unreleased\n\n### Added\n", released("0.1.0")),
     ['CHANGELOG.md:7: group "Added" has no entries']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\nA paragraph.\n")),
     ['CHANGELOG.md:13: expected a "- " item in group "Added"', 'CHANGELOG.md:11: group "Added" has no entries']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\nA paragraph.\n")),
     ['CHANGELOG.md:15: expected a "- " item in group "Added"']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n* One.\n")),
     ['CHANGELOG.md:13: expected a "- " item in group "Added"', 'CHANGELOG.md:11: group "Added" has no entries']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n  Indented first.\n")),
     ['CHANGELOG.md:13: expected a "- " item in group "Added"', 'CHANGELOG.md:11: group "Added" has no entries']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n```\ncode\n```\n")),
     ['CHANGELOG.md:15: expected a "- " item in group "Added"']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n```\n## 0.0.9\n")),
     ['CHANGELOG.md:15: expected a "- " item in group "Added"', "CHANGELOG.md:15: unclosed code fence"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n One space.\n")),
     ['CHANGELOG.md:15: expected a "- " item in group "Added"']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n\f  More.\n")),
     ['CHANGELOG.md:15: expected a "- " item in group "Added"']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n  ```\n  code\n```\n")),
     ["CHANGELOG.md:17: closing code fence must align with its opener"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- ```\ncode\n  ```\n")),
     ["CHANGELOG.md:14: code must stay inside the list item"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- ```\n  x\n")),
     ["CHANGELOG.md:13: unclosed code fence"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- > ```\n  > code\n  > ```\n")),
     ["CHANGELOG.md:13: unsupported code fence prefix", "CHANGELOG.md:15: unsupported code fence prefix"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "")),
     ["CHANGELOG.md:7: version 0.1.0 has no entries"]),
    ("0.1.0", changelog("### Added\n\n- One.\n", EMPTY, released("0.1.0")),
     ['CHANGELOG.md:5: group "Added" is outside a section']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n#### Detail\n")),
     ["CHANGELOG.md:15: only ## sections and ### groups are supported"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0"), "# Another title\n"),
     ["CHANGELOG.md:15: only ## sections and ### groups are supported"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n---\n")),
     ["CHANGELOG.md:15: setext headings and thematic breaks are not supported"]),
    ("0.1.0", changelog("## Unreleased\n\nHidden section\n-----\n", released("0.1.0")),
     ["CHANGELOG.md:7: expected a ### group",
      "CHANGELOG.md:8: setext headings and thematic breaks are not supported"]),
    ("0.1.0", changelog(EMPTY, "## 0.1.0\n\n### Added\n\n- One.\n"),
     ["CHANGELOG.md:7: version 0.1.0 must have one canonical release line"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("hvckfy/Rattle-Fang", "other/Rattle-Fang")),
     ["CHANGELOG.md:7: version 0.1.0 must link its release tag v0.1.0 once"]),
    ("0.1.1", changelog(EMPTY, released("0.1.1").replace("tag/v0.1.1", "tag/v0.1.0"), released("0.1.0")),
     ["CHANGELOG.md:7: version 0.1.1 must link its release tag v0.1.1 once"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("[v0.1.0]", "[the release]")),
     ["CHANGELOG.md:7: version 0.1.0 must link its release tag v0.1.0 once"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("Release ", "Release [v0.1.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0) and ")),
     ["CHANGELOG.md:7: version 0.1.0 must link its release tag v0.1.0 once"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", f"### Added\n\n- Rattle `{RATTLE}` and Bazel `9.3.1` only in an entry.\n")
               .replace(f", built and checked with Rattle `{RATTLE}` and Bazel `9.3.1`", "")),
     [f"CHANGELOG.md:7: version 0.1.0 {BAD_TOOLCHAIN}"]),
    ("0.1.0", changelog("## Unreleased\n\n ## 0.2.0\n", released("0.1.0")),
     ["CHANGELOG.md:7: a heading must start in the first column"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n\n  ### Fixed\n")),
     ["CHANGELOG.md:15: a heading must start in the first column"]),
    ("0.2.0", changelog(EMPTY, "<!--\n" + released("0.2.0") + "-->\n", released("0.1.0")),
     ["CHANGELOG.md:7: a line must not start with raw HTML", 'CHANGELOG.md:15: expected a "- " item in group "Added"']),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n  <details>\n")),
     ["CHANGELOG.md:14: a line must not start with raw HTML"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- <!--\n")),
     ["CHANGELOG.md:13: a line must not start with raw HTML"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- > 1. <!--\n")),
     ["CHANGELOG.md:13: a line must not start with raw HTML"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- ### Fixed\n")),
     ["CHANGELOG.md:13: a heading must start in the first column"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n  > - ## 0.2.0\n")),
     ["CHANGELOG.md:14: a heading must start in the first column"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- \n")),
     ["CHANGELOG.md:13: empty list item", 'CHANGELOG.md:11: group "Added" has no entries']),
    *(("0.1.0", changelog(EMPTY, released("0.1.0", f"### Added\n\n- {prefix}\n")),
       ["CHANGELOG.md:13: empty list item", 'CHANGELOG.md:11: group "Added" has no entries'])
      for prefix in ("-", "*", ">", "1.", "> 1) +\t")),
    ("0.1.0", changelog(EMPTY, released("0.1.0", "### Added\n\n- One.\n-\n")),
     ["CHANGELOG.md:14: empty list item"]),
    ("0.2.0", changelog(EMPTY, released("0.2.0"), released("0.1.0", rattle="a" * 40)),
     ["CHANGELOG.md:15: version 0.1.0 must use the toolchain of tag v0.1.0"]),
    ("0.2.0", changelog(EMPTY, released("0.2.0", bazel="9.3.2"), released("0.1.0")),
     ["CHANGELOG.md:7: version 0.2.0 must use the toolchain of tag v0.2.0"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", rattle=RATTLE[:39])),
     [f"CHANGELOG.md:7: version 0.1.0 {BAD_TOOLCHAIN}"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", rattle=RATTLE.upper())),
     [f"CHANGELOG.md:7: version 0.1.0 {BAD_TOOLCHAIN}"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", bazel="9.3")),
     [f"CHANGELOG.md:7: version 0.1.0 {BAD_TOOLCHAIN}"]),
    ("0.3.0", changelog(EMPTY, released("0.3.0").replace("built and checked", "not checked")),
     [f"CHANGELOG.md:7: version 0.3.0 {BAD_TOOLCHAIN}"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0").replace("and Bazel", f"and Rattle `{RATTLE}` and Bazel")),
     [f"CHANGELOG.md:7: version 0.1.0 {BAD_TOOLCHAIN}"]),
    ("0.1.0", changelog(EMPTY, released("0.1.0", f"### Added\n\n- Rattle `{RATTLE}` and Bazel `9.3.1` in an entry.\n")
               .replace("checked with Rattle", "checked with rattle")),
     [f"CHANGELOG.md:7: version 0.1.0 {BAD_TOOLCHAIN}"]),
    ('module(name = "fang")\n', changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: expected one module() call with one canonical version X.Y.Z"]),
    ('module(name = "fang", version = "0.1")\n', changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: expected one module() call with one canonical version X.Y.Z"]),
    ('module(name = "fang", version = "0.1.0", version = "0.1.0")\n', changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: expected one module() call with one canonical version X.Y.Z"]),
    ('module(name = "fang", version = VERSION)\n', changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: expected one module() call with one canonical version X.Y.Z"]),
    ('module(name = "fang", version = "0.1.0")\nmodule(name = "other", version = "0.1.0")\n',
     changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: expected one module() call with one canonical version X.Y.Z"]),
    ('# module(name = "old", version = "0.1.0")\nbazel_dep(name = "rattle", version = "0.1.0")\n',
     changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: expected one module() call with one canonical version X.Y.Z"]),
    ('# comment\u2028module(name = "fang", version = "0.1.0")\n', changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: expected one module() call with one canonical version X.Y.Z"]),
    ("\ufeff" + MODULE.format("0.1.0"), changelog(EMPTY, released("0.1.0")),
     ["MODULE.bazel: unexpected byte order mark"]),
    ("0.1.0", "\ufeff" + changelog(EMPTY, released("0.1.0")),
     ["CHANGELOG.md: unexpected byte order mark"]),
]
MODULE_FORMS = [
    # (MODULE.bazel, version read) for forms that package-source.sh accepts as well
    ('module(name = "fang", version = "1.2.3")\n', "1.2.3"),
    ('# module(name = "old", version = "9.9.9")\nmodule(version = "0.2.0", name = "fang")\n'
     'bazel_dep(name = "rattle", version = "7.0.0")\nlocal_path_override(module_name = "x", path = ".")\n', "0.2.0"),
]


def run(root, module, text):
    (root / "MODULE.bazel").write_text(module if "module" in module else MODULE.format(module), encoding="utf-8")
    (root / "CHANGELOG.md").write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, "-I", str(checker)], cwd=root, capture_output=True, text=True)


def reject_file(path, expected):
    result = subprocess.run([sys.executable, "-I", str(checker)], cwd=path.parent, capture_output=True, text=True)
    if result.returncode != 1 or result.stderr.strip() != f"{path.name}: {expected}":
        failures.append(f"{path.name} ({expected}) gave {result.returncode}: {result.stderr.strip()!r}")


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    for index, (module, text) in enumerate(ACCEPTED):
        result = run(root, module, text)
        if result.returncode != 0 or result.stderr:
            failures.append(f"accepted case {index} gave {result.returncode}: {result.stderr.strip()!r}")
    for index, (module, version) in enumerate(MODULE_FORMS):
        sections = HISTORY if version == "0.2.0" else (released(version), *HISTORY)
        result = run(root, module, changelog(EMPTY, *sections))
        if result.returncode != 0 or result.stderr:
            failures.append(f"module form {index} gave {result.returncode}: {result.stderr.strip()!r}")
    for index, (module, text, diagnostics) in enumerate(REJECTED):
        result = run(root, module, text)
        if result.returncode != 1 or result.stderr.splitlines() != diagnostics:
            failures.append(f"rejected case {index} gave {result.returncode}: {result.stderr.strip()!r}")
    files = {"CHANGELOG.md": changelog(EMPTY, *HISTORY), "MODULE.bazel": MODULE.format("0.2.0")}
    for name, contents in files.items():
        (root / name).write_text(contents, encoding="utf-8")
    for name, contents in files.items():
        path = root / name
        path.write_bytes(b"\xff")
        reject_file(path, "expected UTF-8")
        path.unlink()
        reject_file(path, "expected a regular file")
        (root / "other").write_text(contents, encoding="utf-8")
        path.symlink_to("other")
        reject_file(path, "expected a regular file")
        path.unlink()
        path.write_text(contents, encoding="utf-8")

for failure in failures:
    print(f"FAIL {failure}")
print(f"{len(ACCEPTED) + len(MODULE_FORMS)} accepted and {len(REJECTED) + 6} rejected cases, {len(failures)} failures")
sys.exit(1 if failures else 0)
