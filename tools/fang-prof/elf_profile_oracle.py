"""Static, optional same-file table comparison for the existing hosted Fang fixture."""
from bisect import bisect_right
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import time


MAX_TEXT_BYTES = 16 * 1024 * 1024
MAX_PROGRAMS = 256
MAX_SECTIONS = 8192
MAX_SYMBOLS = 65536
MAX_U64 = (1 << 64) - 1
IMAGE_SPAN = 1 << 40
READ_OPTIONS = ("-Wl", "-WS", "-Ws")


class Unavailable(ValueError):
    pass


class Mismatch(ValueError):
    pass


def require(condition, label):
    if not condition:
        raise Unavailable(label)


def equal(actual, expected, label):
    if actual != expected:
        raise Mismatch(label)


def readelf(path, option):
    """Read only one fixed wide table from the quiescent owned fixture."""
    require(option in READ_OPTIONS, "table_option")
    deadline = time.monotonic() + 5.0
    data = bytearray()
    child = None
    try:
        child = subprocess.Popen(["/usr/bin/readelf", option, str(path)],
                                 env={"LC_ALL": "C", "LANG": "C", "PATH": "/usr/bin:/bin"},
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ, "stdout")
            selector.register(child.stderr, selectors.EVENT_READ, "stderr")
            while selector.get_map():
                remaining = deadline - time.monotonic()
                require(remaining > 0, "table_timeout")
                events = selector.select(remaining)
                require(events, "table_timeout")
                for key, _ in events:
                    cap = min(65536, MAX_TEXT_BYTES - len(data) + 1) if key.data == "stdout" else 4096
                    part = os.read(key.fileobj.fileno(), cap)
                    if not part:
                        selector.unregister(key.fileobj)
                    elif key.data == "stderr":
                        raise Unavailable("table_tool_diagnostic")
                    else:
                        require(len(data) + len(part) <= MAX_TEXT_BYTES, "table_output_bound")
                        data.extend(part)
        remaining = deadline - time.monotonic()
        require(remaining > 0 and child.wait(timeout=remaining) == 0, "table_tool_status")
        return data.decode("ascii")
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise Unavailable("table_tool_unavailable") from None
    finally:
        if child is not None:
            try:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError):
                raise Unavailable("table_cleanup") from None
            finally:
                child.stdout.close()
                child.stderr.close()


def heading(output, pattern, bound, label):
    matches = re.findall(pattern, output, re.M)
    require(len(matches) == 1, label)
    count = int(matches[0])
    require(0 < count <= bound, label)
    return count


def roster(output, marker, columns):
    lines = output.splitlines()
    require(lines.count(marker) == 1, "table_heading")
    at = lines.index(marker) + 1
    require(at < len(lines) and lines[at].split() == columns, "table_columns")
    return lines[at + 1:]


def program_rows(output):
    count = heading(output, r"^There (?:are|is) (\d+) program headers?, starting at offset \d+$",
                    MAX_PROGRAMS, "program_count")
    kinds = re.findall(r"^Elf file type is (EXEC|DYN) \([^\r\n]+\)$", output, re.M)
    require(len(kinds) == 1, "image_kind")
    rows = []
    interpreter_size = None
    saw_interpreter = False
    for line in roster(output, "Program Headers:",
                       ["Type", "Offset", "VirtAddr", "PhysAddr", "FileSiz", "MemSiz", "Flg", "Align"]):
        if interpreter_size is not None:
            # GNU readelf prints this auxiliary line immediately after PT_INTERP.
            # Admit only the ordinary bounded absolute-path form; discard its text.
            note = re.fullmatch(r" {6}\[Requesting program interpreter: (/[A-Za-z0-9._/+:-]{1,4094})\]", line)
            require(note is not None and len(note.group(1)) + 1 <= interpreter_size,
                    "program_interpreter_annotation")
            interpreter_size = None
            continue
        if not line.strip():
            break
        fields = line.split()
        require(len(fields) >= 7 and all(re.fullmatch(r"0x[0-9a-fA-F]+", value)
                                         for value in fields[1:6]), "program_row")
        # GNU readelf's wide alignment column uses alternative-form hex;
        # zero is printed as bare 0. No other bare number is a valid column.
        require(fields[-1] == "0" or re.fullmatch(r"0x[0-9a-fA-F]+", fields[-1]), "program_row")
        flags = "".join(fields[6:-1])
        require(set(flags) <= set("RWE") and len(set(flags)) == len(flags), "program_flags")
        offset, address, _, filesz, memsz = (int(value, 16) for value in fields[1:6])
        if fields[0] == "INTERP":
            require(not saw_interpreter and 1 < filesz <= 4096, "program_interpreter_annotation")
            saw_interpreter = True
            interpreter_size = filesz
        rows.append((fields[0], offset, address, filesz, memsz, flags, int(fields[-1], 16)))
        require(len(rows) <= count, "program_count")
    require(interpreter_size is None, "program_interpreter_annotation")
    require(len(rows) == count, "program_count")
    return "ET_" + kinds[0], rows


SECTION = re.compile(
    r"^\s*\[\s*(\d+)\]\s+(?:(\S+)\s+)?([A-Za-z][A-Za-z0-9_+]*)\s+"
    r"([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+"
    r"(?:([A-Za-z]+)\s+)?(\d+)\s+(\d+)\s+(\d+)\s*$"
)


def section_rows(output):
    count = heading(output, r"^There (?:are|is) (\d+) section headers?, starting at offset 0x[0-9a-fA-F]+:$",
                    MAX_SECTIONS, "section_count")
    rows = []
    for line in roster(output, "Section Headers:",
                       ["[Nr]", "Name", "Type", "Address", "Off", "Size", "ES", "Flg", "Lk", "Inf", "Al"]):
        if not line.strip() or line.startswith("Key to Flags:"):
            break
        match = SECTION.fullmatch(line)
        require(match is not None, "section_row")
        index, name, kind, address, offset, size, stride, flags, _, _, _ = match.groups()
        require(int(index) == len(rows) < count, "section_ordinal")
        rows.append((name or "", kind, int(address, 16), int(offset, 16), int(size, 16),
                     int(stride, 16), flags or ""))
    require(len(rows) == count, "section_count")
    return rows


SYMBOL = re.compile(r"^\s*(\d+):\s+([0-9a-fA-F]+)\s+(\d+|0x[0-9a-fA-F]+)\s+"
                    r"(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+.*)?$")


def symbol_rows(output, sections):
    expected = {}
    total = 0
    for index, (name, kind, _, _, size, stride, _) in enumerate(sections):
        if kind not in ("SYMTAB", "DYNSYM"):
            continue
        require(name in (".symtab", ".dynsym") and name not in expected
                and stride == 24 and size % stride == 0, "symbol_table_shape")
        count = size // stride
        total += count
        require(0 < count <= MAX_SYMBOLS and total <= MAX_SYMBOLS, "symbol_count")
        expected[name] = (index, count)
    require(expected, "no_symbol_table")
    tables = {}
    lines = output.splitlines()
    at = 0
    while at < len(lines):
        if not lines[at].strip():
            at += 1
            continue
        match = re.fullmatch(r"Symbol table '([^']+)' contains (\d+) (?:entries|entry):", lines[at])
        require(match is not None, "symbol_table_heading")
        name, count = match.groups()
        require(name in expected and name not in tables and int(count) == expected[name][1],
                "symbol_table_roster")
        at += 1
        require(at < len(lines) and lines[at].split() ==
                ["Num:", "Value", "Size", "Type", "Bind", "Vis", "Ndx", "Name"], "symbol_columns")
        at += 1
        rows = []
        for ordinal in range(int(count)):
            require(at < len(lines), "symbol_count")
            match = SYMBOL.fullmatch(lines[at])
            require(match is not None, "symbol_row")
            index, address, size, kind, _, _, section = match.groups()
            require(int(index) == ordinal, "symbol_ordinal")
            length = int(size, 16) if size.startswith("0x") else int(size)
            # Ignore all textual names and binding/visibility decorations.
            rows.append((int(address, 16), length, kind, section))
            at += 1
        tables[name] = rows
    require(set(tables) == set(expected), "symbol_table_roster")
    return {expected[name][0]: rows for name, rows in tables.items()}


def totals(extents):
    """Independent endpoint search, not the offline reader's event-counter sweep."""
    require(len(extents) <= MAX_SYMBOLS and all(0 <= start <= IMAGE_SPAN and
            0 <= size <= IMAGE_SPAN - start for start, size in extents), "coverage_bound")
    starts = sorted(start for start, size in extents if size)
    ends = sorted(start + size for start, size in extents if size)
    points = sorted(set(starts + ends))
    unique = multiple = 0
    for point, after in zip(points, points[1:]):
        active = bisect_right(starts, point) - bisect_right(ends, point)
        if active:
            unique += after - point
        if active > 1:
            multiple += after - point
    return unique, multiple


def selected_projection(report, kind, programs, sections, symbols):
    equal(report["elf"]["type"], kind, "image_kind")
    equal(report["elf"]["section_table"], "present", "section_table_presence")
    selected = [(i, *row[1:]) for i, row in enumerate(programs) if row[0] == "LOAD"]
    require(selected, "load_roster")
    origin = min(row[2] for row in selected)
    file_len = report["elf"]["file_bytes"]
    require(all(0 <= row[1] <= file_len and 0 <= row[3] <= file_len - row[1]
                and 0 <= row[3] <= row[4] <= MAX_U64 - row[2] for row in selected), "load_extent")
    loads = [{"program_index": i, "permissions": "".join(c if f in flags else "-"
                                                          for c, f in zip("rwx", "RWE")),
              "file_offset": offset, "image_relative_start": address - origin,
              "file_bytes": filesz, "memory_bytes": memsz, "zero_filled_bytes": memsz - filesz,
              "alignment_bytes": align}
             for i, offset, address, filesz, memsz, flags, align in selected]
    equal(report["load_segments"], loads, "load_tuples")
    executable = [row for row in selected if "E" in row[5]]
    require(executable, "no_executable_load")
    code = {}
    for i, (_, section_kind, address, offset, size, _, flags) in enumerate(sections):
        if "A" not in flags or "X" not in flags:
            continue
        require(section_kind in ("PROGBITS", "NOBITS") and set(flags) == set("AX")
                and 0 <= address - origin <= IMAGE_SPAN and 0 <= size <= IMAGE_SPAN - (address - origin),
                "ordinary_section_subset")
        if section_kind == "NOBITS":
            projection = "no_file_bytes"
        elif not size:
            projection = "empty"
        else:
            require(0 <= offset <= file_len and size <= file_len - offset, "section_extent")
            intersections = [row for row in executable if
                             max(row[2], address) < min(row[2] + row[4], address + size)]
            require(len(intersections) == 1, "ordinary_section_projection")
            row = intersections[0]
            require(row[2] <= address < address + size <= row[2] + row[3]
                    and row[1] + address - row[2] == offset, "ordinary_section_projection")
            projection = "file_backed"
        code[i] = {"section_index": i, "type": 1 if section_kind == "PROGBITS" else 8,
                   "flags": 6, "size_bytes": size, "image_relative_start": address - origin,
                   "file_offset": None if section_kind == "NOBITS" else offset, "projection": projection}
    require(any(row["projection"] == "file_backed" for row in code.values()), "no_admitted_sections")
    equal([{k: v for k, v in row.items() if k != "name"} for row in report["executable_sections"]],
          list(code.values()), "section_tuples")
    tables = [{"section_index": i, "kind": "static" if sections[i][1] == "SYMTAB" else "dynamic",
               "entries": len(symbols[i])} for i in sorted(symbols)]
    equal(report["symbol_tables"], tables, "symbol_table_tuples")
    counts = dict.fromkeys(("non_function", "undefined", "zero_sized", "unsupported_index",
                           "outside_admitted_section", "outside_section_range", "admitted"), 0)
    entries = {}
    for table in sorted(symbols):
        for ordinal, (address, size, symbol_kind, section) in enumerate(symbols[table]):
            if symbol_kind != "FUNC":
                counts["non_function"] += 1
                continue
            if section == "UND":
                counts["undefined"] += 1
                continue
            if section in ("ABS", "COM"):
                counts["unsupported_index"] += 1
                continue
            require(section.isdecimal() and 0 < int(section) < len(sections), "ordinary_symbol_index")
            if size == 0:
                counts["zero_sized"] += 1
                continue
            require(0 <= size <= MAX_U64 - address, "symbol_extent")
            section = int(section)
            row = code.get(section)
            if row is None or row["projection"] != "file_backed":
                counts["outside_admitted_section"] += 1
                continue
            section_address = sections[section][2]
            if address < section_address or address + size > section_address + row["size_bytes"]:
                counts["outside_section_range"] += 1
                continue
            counts["admitted"] += 1
            key = (address - origin, size, row["file_offset"] + address - section_address)
            entries.setdefault(key, []).append({"table_section_index": table, "entry_index": ordinal,
                                                 "code_section_index": section})
    require(entries, "no_admitted_symbol_ranges")
    groups = [{"group": ordinal, "image_relative_start": key[0], "size_bytes": key[1],
               "file_offset": key[2], "entries": entries[key]} for ordinal, key in enumerate(sorted(entries))]
    reported_groups = [{**row, "entries": [{k: v for k, v in member.items() if k != "name"}
                                          for member in row["entries"]]}
                       for row in report["symbol_range_groups"]]
    equal(report["symbol_entry_counts"], counts, "symbol_entry_counts")
    equal(reported_groups, groups, "symbol_range_membership")
    file_offsets, _ = totals([(row[1], row[3]) for row in executable])
    file_image, _ = totals([(row[2] - origin, row[3]) for row in executable])
    memory, _ = totals([(row[2] - origin, row[4]) for row in executable])
    admitted = [row for row in code.values() if row["projection"] == "file_backed"]
    section_unique, section_multiple = totals([(row["image_relative_start"], row["size_bytes"])
                                                for row in admitted])
    symbol_unique, symbol_multiple = totals([(key[0], key[1]) for key in entries])
    coverage = {"unique_executable_load_file_offsets": file_offsets,
                "unique_executable_load_file_image": file_image,
                "unique_executable_load_memory_image": memory,
                "unique_admitted_executable_sections": section_unique,
                "multiple_admitted_sections": section_multiple,
                "executable_file_image_outside_admitted_sections": file_image - section_unique,
                "unique_admitted_symbol_ranges": symbol_unique,
                "multiple_admitted_symbol_groups": symbol_multiple,
                "admitted_section_bytes_not_attributed_to_symbols": section_unique - symbol_unique}
    equal(report["coverage_bytes"], coverage, "coverage_totals")
    return {"program_rows": len(programs), "section_rows": len(sections),
            "load_rows": len(loads), "executable_section_rows": len(code),
            "symbol_tables": len(tables), "symbol_entries": sum(len(rows) for rows in symbols.values()),
            "symbol_entry_counts": counts, "symbol_range_groups": len(groups),
            "groups_with_multiple_entries": sum(len(group["entries"]) > 1 for group in groups),
            "coverage_bytes": coverage}


def fixture_identity(path):
    metadata = path.lstat()
    require(stat.S_ISREG(metadata.st_mode), "fixture_file")
    return (metadata.st_dev, metadata.st_ino, metadata.st_size,
            metadata.st_mtime_ns, metadata.st_ctime_ns)


def load_layout_reader():
    spec = importlib.util.spec_from_file_location("elf_layout", Path(__file__).resolve().with_name("elf_layout.py"))
    require(spec is not None and spec.loader is not None, "layout_reader")
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    return reader


def inspect_owned_fixture(path, expected_digest):
    # The caller selects only the canonical pre-existing hosted fixture.
    base = {"schema_version": 1, "scope": "owned_profile_fixture_static_tables"}
    try:
        identity = fixture_identity(path)
        reader = load_layout_reader()
        payload = reader.read_fixture(path)
        require(fixture_identity(path) == identity, "fixture_identity")
        digest = hashlib.sha256(payload).hexdigest()
        require(digest == expected_digest, "comparison_digest")
        report = reader.inspect(payload)
        equal(report["elf"]["sha256"], digest, "layout_digest")
        equal(report["elf"]["file_bytes"], len(payload), "layout_size")
        def observed_table(option):
            require(fixture_identity(path) == identity, "fixture_identity")
            output = readelf(path, option)
            require(fixture_identity(path) == identity, "fixture_identity")
            return output

        kind, programs = program_rows(observed_table("-Wl"))
        sections = section_rows(observed_table("-WS"))
        symbols = symbol_rows(observed_table("-Ws"), sections)
        require(reader.read_fixture(path) == payload and fixture_identity(path) == identity,
                "fixture_identity")
        selected = selected_projection(report, kind, programs, sections, symbols)
        return {**base, "status": "matched", "sha256": digest, "file_bytes": len(payload),
                "elf_type": kind, "selected": selected}
    except Mismatch as error:
        return {**base, "status": "mismatch", "reason": str(error)}
    except Unavailable as error:
        return {**base, "status": "unavailable", "reason": str(error)}
    except Exception:
        # A diagnostic failure cannot change the established profiling result.
        return {**base, "status": "unavailable", "reason": "diagnostic_refused"}
