"""Independent GNU readelf oracle for two tiny, test-owned compiled ELF fixtures.

The fixtures are never executed. This helper is used only by test_fang_prof.
"""
from collections import Counter
import hashlib
import os
import re
import stat
import subprocess
import tempfile

import elf_layout


LIMIT = 64 * 1024
TOOLS = "/usr/bin/"
SOURCE = """\
.text
.globl fixture_main, fixture_alias, fixture_tail, fixture_empty
.type fixture_main,@function
.type fixture_alias,@function
.type fixture_tail,@function
.type fixture_empty,@function
fixture_main:
fixture_alias:
  nop
fixture_tail:
  ret
.size fixture_main, .-fixture_main
.size fixture_alias, .-fixture_alias
.size fixture_tail, .-fixture_tail
fixture_empty:
.size fixture_empty, 0
.data
.type fixture_data,@object
fixture_data:
  .quad 1
.size fixture_data, .-fixture_data
.bss
.balign 8
.type fixture_bss,@object
fixture_bss:
  .zero 24
.size fixture_bss, .-fixture_bss
.section .note.GNU-stack,"",@progbits
"""


def require(condition, label):
    # No raw readelf output, arbitrary names, addresses or paths in a refusal.
    if not condition:
        raise ValueError("owned compiled ELF oracle: " + label)


def tool(root, command, *args):
    # Only existing GNU binutils, controlled by this fixed test. No shell,
    # environment contents, external files or executable fixture invocation.
    require(command in ("as", "ld", "readelf"), "fixed tool")
    with tempfile.TemporaryFile(dir=root) as out, tempfile.TemporaryFile(dir=root) as err:
        try:
            result = subprocess.run([TOOLS + command, *args], cwd=root,
                                    env={"LC_ALL": "C", "LANG": "C", "PATH": "/usr/bin:/bin"},
                                    stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                    timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            raise ValueError("owned compiled ELF oracle: tool unavailable or timed out") from None
        require(result.returncode == 0 and os.fstat(err.fileno()).st_size == 0
                and os.fstat(out.fileno()).st_size <= LIMIT,
                "tool status or output bound")
        out.seek(0)
        try:
            data = out.read(LIMIT + 1)
            require(len(data) <= LIMIT, "read output bound")
            return data.decode("ascii")
        except UnicodeError:
            raise ValueError("owned compiled ELF oracle: tool output encoding") from None


def owned_bytes(path):
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and 0 < before.st_size <= LIMIT, "fixture extent")
    def identity(metadata):
        return (metadata.st_dev, metadata.st_ino, metadata.st_size,
                metadata.st_mtime_ns, metadata.st_ctime_ns)

    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(stat.S_ISREG(opened.st_mode) and identity(opened) == identity(before),
                "owned fixture identity")
        data = stream.read(LIMIT + 1)
        require(len(data) == before.st_size and identity(os.fstat(stream.fileno())) == identity(before)
                and identity(path.lstat()) == identity(before), "quiescent fixture changed")
    return data


def program_rows(output):
    count = re.findall(r"^There are ([0-9]+) program headers, starting at offset [0-9]+$", output, re.M)
    kinds = re.findall(r"^Elf file type is (EXEC|DYN) \([^\r\n]+\)$", output, re.M)
    require(len(count) == len(kinds) == 1, "program table heading")
    lines = output.splitlines()
    require(lines.count("Program Headers:") == 1, "program table unique")
    pos = lines.index("Program Headers:") + 1
    require(lines[pos].split() == ["Type", "Offset", "VirtAddr", "PhysAddr", "FileSiz",
                                  "MemSiz", "Flg", "Align"], "program columns")
    rows = []
    for line in lines[pos + 1:]:
        if not line.strip():
            break
        fields = line.split()
        require(len(fields) >= 7 and all(re.fullmatch(r"0x[0-9a-fA-F]+", value)
                                         for value in fields[1:6] + fields[-1:]), "program row")
        flags = "".join(fields[6:-1])
        require(set(flags) <= set("RWE") and len(set(flags)) == len(flags), "program flags")
        offset, address, _, filesz, memsz = (int(value, 16) for value in fields[1:6])
        rows.append((fields[0], offset, address, filesz, memsz, flags, int(fields[-1], 16)))
    require(len(rows) == int(count[0]) and 1 <= len(rows) <= 16, "program row cardinality")
    return "ET_" + kinds[0], rows


SECTION = re.compile(
    r"^\s*\[\s*(\d+)\]\s+(?:(\S+)\s+)?([A-Z][A-Z0-9_+]*)\s+"
    r"([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+"
    r"(?:([A-Za-z]+)\s+)?(\d+)\s+(\d+)\s+(\d+)\s*$"
)


def section_rows(output):
    count = re.findall(r"^There are (\d+) section headers, starting at offset 0x[0-9a-fA-F]+:$", output, re.M)
    require(len(count) == 1, "section table heading")
    lines = output.splitlines()
    require(lines.count("Section Headers:") == 1, "section table unique")
    pos = lines.index("Section Headers:") + 1
    require(lines[pos].split() == ["[Nr]", "Name", "Type", "Address", "Off", "Size",
                                  "ES", "Flg", "Lk", "Inf", "Al"], "section columns")
    rows = []
    for line in lines[pos + 1:]:
        if not line.strip() or line.startswith("Key to Flags:"):
            break
        match = SECTION.fullmatch(line)
        require(match is not None, "section row")
        index, name, kind, address, offset, size, stride, flags, _, _, _ = match.groups()
        require(int(index) == len(rows), "section ordinal")
        rows.append((name or "", kind, int(address, 16), int(offset, 16),
                     int(size, 16), int(stride, 16), flags or ""))
    require(len(rows) == int(count[0]) and 1 <= len(rows) <= 32, "section row cardinality")
    return rows


SYMBOL = re.compile(r"^\s*(\d+):\s+([0-9a-fA-F]+)\s+(\d+)\s+(\S+)\s+(\S+)\s+"
                    r"(\S+)\s+(\S+)(?:\s+(\S+))?\s*$")


def symbol_rows(output, sections):
    tables = {}
    headings = re.compile(r"^Symbol table '([^']+)' contains (\d+) entries:$")
    expected = {section[0]: (i, section[4] // section[5])
                for i, section in enumerate(sections)
                if section[1] in ("SYMTAB", "DYNSYM") and section[5] == 24 and section[4] % 24 == 0}
    require(len(expected) == sum(section[1] in ("SYMTAB", "DYNSYM") for section in sections)
            and set(expected) <= {".symtab", ".dynsym"} and ".symtab" in expected,
            "symbol table sections")
    lines = output.splitlines()
    pos = 0
    while pos < len(lines):
        if not lines[pos].strip():
            pos += 1
            continue
        heading = headings.fullmatch(lines[pos])
        require(heading is not None, "symbol table heading")
        name, count = heading.groups()
        require(name in expected and name not in tables and int(count) == expected[name][1]
                and 1 <= int(count) <= 64, "symbol table cardinality")
        pos += 1
        require(pos < len(lines) and lines[pos].split() ==
                ["Num:", "Value", "Size", "Type", "Bind", "Vis", "Ndx", "Name"], "symbol columns")
        pos += 1
        rows = []
        for ordinal in range(int(count)):
            require(pos < len(lines), "symbol table truncated")
            match = SYMBOL.fullmatch(lines[pos])
            require(match is not None, "symbol row")
            index, address, size, kind, _, _, section, symbol = match.groups()
            require(int(index) == ordinal, "symbol ordinal")
            rows.append((int(address, 16), int(size), kind, section, symbol or ""))
            pos += 1
        tables[name] = rows
    require(set(tables) == set(expected), "symbol table roster")
    return {expected[name][0]: rows for name, rows in tables.items()}


def totals(extents):
    # Independent byte enumeration is only for the tiny compiled test files,
    # not a copy of the profiler's general interval sweep.
    require(len(extents) <= 64 and sum(size for _, size in extents) <= LIMIT
            and all(0 <= start <= 16 * LIMIT and 0 <= size <= LIMIT for start, size in extents), "coverage bound")
    cells = Counter(point for start, size in extents for point in range(start, start + size))
    return len(cells), sum(count > 1 for count in cells.values())


def check_tables(report, kind, programs, sections, symbols, payload):
    require(report["elf"] == {"sha256": hashlib.sha256(payload).hexdigest(),
                              "file_bytes": len(payload), "type": kind, "machine": "x86-64",
                              "section_table": "present"}, "same fixture metadata")
    selected = [(i, *row[1:]) for i, row in enumerate(programs) if row[0] == "LOAD"]
    require(len(selected) >= 2 and any(row[4] > row[3] for row in selected), "file and zero-fill fixture")
    origin = min(row[2] for row in selected)
    loads = [{"program_index": i, "permissions": "".join(c if f in flags else "-"
                                                          for c, f in zip("rwx", "RWE")),
              "file_offset": offset, "image_relative_start": address - origin,
              "file_bytes": filesz, "memory_bytes": memsz, "zero_filled_bytes": memsz - filesz,
              "alignment_bytes": align}
             for i, offset, address, filesz, memsz, flags, align in selected]
    require(report["load_segments"] == loads, "load tuples")
    executable = [row for row in selected if "E" in row[5]]
    require(len(executable) == 1, "one executable load fixture")
    code = {}
    for i, (name, section_kind, address, offset, size, _, flags) in enumerate(sections):
        if "A" not in flags or "X" not in flags:
            continue
        require(section_kind == "PROGBITS" and set(flags) == set("AX") and name == ".text" and size > 0,
                "ordinary executable section fixture")
        owners = [row for row in executable if row[2] <= address < address + size <= row[2] + row[3]
                  and row[1] + address - row[2] == offset]
        require(len(owners) == 1, "ordinary executable projection")
        code[i] = {"section_index": i, "type": 1, "flags": 6, "size_bytes": size,
                   "image_relative_start": address - origin, "file_offset": offset,
                   "name": "redacted", "projection": "file_backed"}
    require(len(code) == 1 and report["executable_sections"] == list(code.values()), "section tuples")
    tables = [{"section_index": i, "kind": "static" if sections[i][1] == "SYMTAB" else "dynamic",
               "entries": len(symbols[i])} for i in sorted(symbols)]
    require(report["symbol_tables"] == tables and len(tables) == (1 if kind == "ET_EXEC" else 2),
            "symbol table tuples")
    counts = dict.fromkeys(("non_function", "undefined", "zero_sized", "unsupported_index",
                           "outside_admitted_section", "outside_section_range", "admitted"), 0)
    entries = {}
    fixture_names = Counter()
    for table in sorted(symbols):
        for ordinal, (address, size, symbol_kind, section, name) in enumerate(symbols[table]):
            if symbol_kind != "FUNC":
                counts["non_function"] += 1
                continue
            if section == "UND":
                counts["undefined"] += 1
                continue
            require(section.isdecimal() and 0 < int(section) < len(sections), "ordinary function index")
            if size == 0:
                counts["zero_sized"] += 1
                continue
            section = int(section)
            require(section in code and sections[section][2] <= address and
                    address + size <= sections[section][2] + sections[section][4],
                    "ordinary function fixture")
            require(name in ("fixture_main", "fixture_alias", "fixture_tail"), "function roster")
            fixture_names[name] += 1
            counts["admitted"] += 1
            file_offset = sections[section][3] + address - sections[section][2]
            key = (address - origin, size, file_offset)
            entries.setdefault(key, []).append({"table_section_index": table, "entry_index": ordinal,
                                                 "code_section_index": section, "name": "redacted"})
    groups = [{"group": ordinal, "image_relative_start": key[0], "size_bytes": key[1],
               "file_offset": key[2], "entries": entries[key]} for ordinal, key in enumerate(sorted(entries))]
    require(dict(fixture_names) == dict.fromkeys(("fixture_main", "fixture_alias", "fixture_tail"), len(tables))
            and counts["zero_sized"] == len(tables)
            and sorted(len(group["entries"]) for group in groups) == [len(tables), 2 * len(tables)],
            "alias and zero-size fixture")
    require(report["symbol_entry_counts"] == counts and report["symbol_range_groups"] == groups,
            "symbol membership and range tuples")
    file_offsets, _ = totals([(row[1], row[3]) for row in executable])
    file_image, _ = totals([(row[2] - origin, row[3]) for row in executable])
    memory, _ = totals([(row[2] - origin, row[4]) for row in executable])
    section_unique, section_multiple = totals([(row["image_relative_start"], row["size_bytes"])
                                                for row in code.values()])
    symbol_unique, symbol_multiple = totals([(key[0], key[1]) for key in entries])
    require(section_unique == symbol_unique == 2 and symbol_multiple == 1, "known tiny alias geometry")
    expected = {"unique_executable_load_file_offsets": file_offsets,
                "unique_executable_load_file_image": file_image,
                "unique_executable_load_memory_image": memory,
                "unique_admitted_executable_sections": section_unique,
                "multiple_admitted_sections": section_multiple,
                "executable_file_image_outside_admitted_sections": file_image - section_unique,
                "unique_admitted_symbol_ranges": symbol_unique,
                "multiple_admitted_symbol_groups": symbol_multiple,
                "admitted_section_bytes_not_attributed_to_symbols": section_unique - symbol_unique}
    require(report["coverage_bytes"] == expected, "independent coverage totals")


def check_compiled_fixture(root, variant):
    require(variant in ("EXEC", "DYN"), "fixed variant")
    (root / "fixture.s").write_text(SOURCE, encoding="ascii")
    require(tool(root, "as", "--64", "-o", "fixture.o", "fixture.s") == "", "assembler output")
    flags = ["-m", "elf_x86_64", "--build-id=none", "--fatal-warnings", "-e", "fixture_main"]
    if variant == "DYN":
        flags.append("-shared")
    require(tool(root, "ld", *flags, "-o", "fixture.elf", "fixture.o") == "", "linker output")
    path = root / "fixture.elf"
    payload = owned_bytes(path)
    require(elf_layout.read_fixture(path) == payload, "descriptor bytes")
    report = elf_layout.inspect(payload)
    kind, programs = program_rows(tool(root, "readelf", "-Wl", "fixture.elf"))
    sections = section_rows(tool(root, "readelf", "-WS", "fixture.elf"))
    symbols = symbol_rows(tool(root, "readelf", "-Ws", "fixture.elf"), sections)
    require(kind == "ET_" + variant and owned_bytes(path) == payload, "same compiled file")
    check_tables(report, kind, programs, sections, symbols, payload)
    return {"type": kind, "sha256": hashlib.sha256(payload).hexdigest(),
            "file_bytes": len(payload), "program_rows": len(programs), "section_rows": len(sections),
            "symbol_rows": sum(len(rows) for rows in symbols.values()),
            "symbol_groups": len(report["symbol_range_groups"]),
            "coverage_bytes": report["coverage_bytes"]}
