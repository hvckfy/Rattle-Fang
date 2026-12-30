"""Check inline repository links and plain ATX headings used in Fang documentation.

A link that this checker cannot read is an error, so no link goes unchecked. The site
build in site/scripts/links.mjs follows the same rules: scripts/doc-link-fixtures.json
holds the cases for both.
"""

import html
import posixpath
import re
import string
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit


LINK_END = re.compile(r'''[ \t]+(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\((?:\\.|[^()\\\n])*\))?[ \t]*\)''')
ESCAPE = re.compile(r"\\([" + re.escape(string.punctuation) + r"])")
CHARACTER_REFERENCE = r"&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]*);"
ENCODED = re.compile(rf"{ESCAPE.pattern}|({CHARACTER_REFERENCE})")
BACKTICKS = re.compile(r"`+")
ANGLE_TARGET = re.compile(r"<((?:\\.|[^<>\\\n])*)>")
HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t]+(.*?))?[ \t]*")
# Leading whitespace, block quote markers and list markers, where a tab stands for columns.
INDENTATION = re.compile(r"[ \t>]*(?:(?:[-+*]|\d{1,9}[.)])[ \t]+)*")
LIST_ITEM = re.compile(r" {0,3}(?:[-+*]|\d{1,9}[.)]) {1,4}(?=\S)")
THEMATIC_BREAK = re.compile(r" {0,3}([*_-])(?:[ \t]*\1){2,}[ \t]*")
SETEXT_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*")
LINK_DEFINITION = re.compile(r" {0,3}\[(?!\^)(?:\\.|[^\[\]\\])+\]:")
HTML_LINK = re.compile(r"<(?:a|img)\b[^>]*\b(?:href|src)\s*=", re.IGNORECASE)
CODE_SPAN = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)")
# Markup whose rendered text, and so whose anchor, differs from the heading source.
HEADING_MARKUP = re.compile(rf"[\[\]<>*~\\]|(?<!\w)_|_(?!\w)|--|{CHARACTER_REFERENCE}")


def link_target(line, start):
    while start < len(line) and line[start] in " \t":
        start += 1
    if line.startswith("<", start):
        target = ANGLE_TARGET.match(line, start)
        if target:
            if line.startswith(")", target.end()):
                return target[1], target.end() + 1
            end = LINK_END.match(line, target.end())
            if end:
                return target[1], end.end()
        return None
    depth = 1
    index = start
    while index < len(line):
        char = line[index]
        if ESCAPE.match(line, index):
            index += 2
            continue
        if char.isspace():
            end = LINK_END.match(line, index)
            if depth == 1 and end:
                return line[start:index], end.end()
            break
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return line[start:index], index + 1
        index += 1
    return None


def decode(target):
    return ENCODED.sub(lambda match: match[1] or html.unescape(match[2]), target)


def destinations(paragraph):
    """Yield the line offset, the target and the error, if any, of each inline link."""
    if LINK_DEFINITION.match(paragraph[0]):
        yield 0, "", "unsupported link definition"
        return
    line = "\n".join(paragraph)
    # Open brackets: True for an image, False for a link, None inside the label of a link
    # that contains another link and so cannot be one itself.
    openers = []
    index = 0
    while index < len(line):
        start = index
        char = line[index]
        index += 1
        if char == "\\" and index < len(line) and line[index] in string.punctuation:
            index += 1
        elif char == "`":
            opener = BACKTICKS.match(line, start)
            index = opener.end()
            for closer in BACKTICKS.finditer(line, index):
                if closer[0] == opener[0]:
                    index = closer.end()
                    break
        elif char == "<" and HTML_LINK.match(line, start):
            yield line.count("\n", 0, start), "", "unsupported HTML link"
        elif char == "[" or line.startswith("![", start):
            image = char == "!"
            index += image
            openers.append(image)
        elif char == "]" and openers:
            image = openers.pop()
            if not line.startswith("(", index):
                continue
            offset = line.count("\n", 0, start)
            target = link_target(line, index + 1) if image is not None else None
            if not target:
                yield offset, "", "unrecognized link"
                continue
            destination, index = target
            yield offset, decode(destination), "" if destination else "empty link target"
            if not image:
                openers = [opener or None for opener in openers]


def paragraphs(lines):
    """Yield the first line number and the lines of each paragraph and heading, without code blocks."""
    fence = ""
    list_indents = [0]
    previous_depth = 0
    paragraph = []
    for number, line in enumerate(lines, 1):
        line = INDENTATION.sub(lambda match: match[0].expandtabs(4), line, count=1)
        if fence:
            container = re.match(rf"(?: {{0,3}}>[ \t]?){{{fence_depth}}}", line)
            if container:
                body = line[container.end():]
                if not body.strip() or body.startswith(" " * fence_indent):
                    if re.fullmatch(
                        rf" {{0,3}}{fence[0]}{{{len(fence)},}}[ \t]*", body[fence_indent:]
                    ):
                        fence = ""
                    continue
            fence = ""
        prefix = re.match(r"(?: {0,3}>[ \t]?)*", line)[0]
        depth = prefix.count(">")
        body = line[len(prefix):]
        if depth != previous_depth:
            list_indents = [0]
        previous_depth = depth
        open_indents = list_indents
        if body.strip():
            list_indents = [indent for indent in list_indents if body.startswith(" " * indent)]
        content = body[list_indents[-1]:]
        if THEMATIC_BREAK.fullmatch(content):
            if paragraph:
                yield first, paragraph
                paragraph = []
            continue
        # An indented line continues an open paragraph; otherwise it is a code block.
        if not paragraph and content.startswith("    "):
            continue
        is_item = False
        while item := LIST_ITEM.match(content):
            is_item = True
            list_indents.append(list_indents[-1] + item.end())
            content = content[item.end():]
        marker = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", content)
        heading = HEADING.fullmatch(content)
        if paragraph and (
            not content.strip() or marker or is_item or heading or depth != paragraph_depth
        ):
            yield first, paragraph
            paragraph = []
        elif paragraph:
            # The line continues the paragraph even when it is indented less than its list item.
            list_indents = open_indents
            if SETEXT_UNDERLINE.fullmatch(content):
                yield first, paragraph
                paragraph = []
                continue
        if marker and (marker[1][0] == "~" or "`" not in marker[2]):
            fence = marker[1]
            fence_depth, fence_indent = depth, list_indents[-1]
        elif heading:
            yield number, [content]
        elif content.strip():
            if not paragraph:
                first, paragraph_depth = number, depth
            paragraph.append(content)
    if paragraph:
        yield first, paragraph


def read_document(lines):
    """Return the heading anchors, the links and the errors of one Markdown document."""
    anchors = set()
    links = []
    errors = []
    for first, paragraph in paragraphs(lines):
        heading = HEADING.fullmatch(paragraph[0])
        title = re.sub(r"(?:^|[ \t]+)#+$", "", heading[1] or "") if heading else ""
        if HEADING_MARKUP.search(CODE_SPAN.sub("", title)):
            errors.append((first, "heading needs plain text or code spans"))
        elif title:
            slug = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
            anchor = slug
            suffix = 0
            while anchor in anchors:
                suffix += 1
                anchor = f"{slug}-{suffix}"
            anchors.add(anchor)
        for offset, destination, error in destinations(paragraph):
            if error:
                errors.append((first + offset, error))
            else:
                links.append((first + offset, destination))
    return anchors, links, errors


def main():
    tracked = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    files = set(tracked) - {""}
    headings = {}
    links = []
    errors = []
    for name in sorted(files):
        if not name.endswith(".md"):
            continue
        headings[name] = set()
        path = Path(name)
        if path.is_symlink():
            errors.append(f"{name}: Markdown must be a regular file")
            continue
        text = path.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            errors.append(f"{name}: missing final newline")
        lines = text.splitlines()
        for number, line in enumerate(lines, 1):
            if line.rstrip() != line:
                errors.append(f"{name}:{number}: trailing whitespace")
        headings[name], targets, refused = read_document(lines)
        errors.extend(f"{name}:{number}: {error}" for number, error in refused)
        for number, destination in targets:
            url = urlsplit(destination)
            if not url.scheme and not url.netloc:
                links.append((name, number, url))

    for name, number, url in links:
        target = name
        if url.path:
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(url.path)))
        if target not in files:
            errors.append(f"{name}:{number}: no tracked file {target}")
        elif url.fragment and unquote(url.fragment) not in headings.get(target, set()):
            errors.append(f"{name}:{number}: missing heading {target}#{url.fragment}")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Checked {len(headings)} Markdown files and {len(links)} repository links; no errors.")


if __name__ == "__main__":
    main()
