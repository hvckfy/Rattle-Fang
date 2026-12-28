#!/usr/bin/env python3
"""Offline, bounded ELF layout inventory for an explicitly selected Fang build fixture."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import stat
import struct

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_IMAGE_SPAN = 1 << 40
MAX_PROGRAM_HEADERS = 256
MAX_SECTIONS = 8192
MAX_SYMBOL_ENTRIES = 65536
MAX_NAME_BYTES = 240
MAX_REPORT_BYTES = 16 * 1024 * 1024
U64_MAX = (1 << 64) - 1
ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
PROGRAM_HEADER = struct.Struct("<IIQQQQQQ")
SECTION_HEADER = struct.Struct("<IIQQQQIIQQ")
SYMBOL = struct.Struct("<IBBHQQ")

ET_EXEC, ET_DYN = 2, 3
PT_LOAD, PF_X = 1, 1
SHT_NULL, SHT_SYMTAB, SHT_STRTAB, SHT_NOBITS, SHT_DYNSYM = 0, 2, 3, 8, 11
SHF_ALLOC, SHF_EXECINSTR = 2, 4
STT_FUNC, SHN_LORESERVE = 2, 0xff00
PN_XNUM, SHN_XINDEX = 0xffff, 0xffff


def identity(metadata):
    return (metadata.st_dev, metadata.st_ino, metadata.st_size,
            metadata.st_mtime_ns, metadata.st_ctime_ns)


def read_fixture(path):
    """Read one explicitly selected, quiescent regular build artifact; never follow a symlink."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_FILE_BYTES:
        raise ValueError("fixture is not a bounded regular file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or identity(opened) != identity(before):
            raise ValueError("fixture identity changed")
        data = stream.read(before.st_size + 1)
        if (len(data) != before.st_size or identity(os.fstat(stream.fileno())) != identity(before)
                or identity(path.lstat()) != identity(before)):
            raise ValueError("fixture identity changed or read incomplete")
    return data


def checked_end(start, size):
    if start < 0 or size < 0 or start > U64_MAX or size > U64_MAX - start:
        raise ValueError("range exceeds supported unsigned arithmetic")
    return start + size


def file_extent(data, start, size):
    end = checked_end(start, size)
    if end > len(data):
        raise ValueError("file range exceeds fixture size")
    return end


def table_ranges(data, offset, count, stride, expected, limit):
    if not 0 < count <= limit or stride != expected or offset < ELF_HEADER.size:
        raise ValueError("unsupported table shape or count")
    file_extent(data, offset, count * stride)
    return range(offset, offset + count * stride, stride)


def valid_alignment(value):
    return value == 0 or value & (value - 1) == 0


def coverage(ranges):
    """Return unique byte coverage and bytes intersecting at least two supplied ranges."""
    events = Counter()
    for start, end in ranges:
        if start < end:
            events[start] += 1
            events[end] -= 1
    unique, multiple, active, previous = 0, 0, 0, 0
    for point in sorted(events):
        if active:
            unique += point - previous
        if active > 1:
            multiple += point - previous
        active += events[point]
        previous = point
    return unique, multiple


def string_table(data, sections, index):
    if not 0 < index < len(sections) or sections[index][1] != SHT_STRTAB:
        raise ValueError("invalid string table reference")
    offset, size = sections[index][4:6]
    if not size or data[offset] != 0 or data[offset + size - 1] != 0:
        raise ValueError("invalid string table extent")
    return offset, size


def name_state(data, bounds, offset):
    """Report only the existence/length class of a name, not arbitrary ELF strings."""
    start, size = bounds
    if offset >= size:
        raise ValueError("name index outside string table")
    if data[start + offset] == 0:
        return "empty"
    end = min(start + size, start + offset + MAX_NAME_BYTES + 1)
    if data.find(b"\0", start + offset, end) < 0:
        return "long_redacted"
    return "redacted"


def load_inventory(data, phoff, phnum, phentsize):
    loads = []
    for index, offset in enumerate(table_ranges(data, phoff, phnum, phentsize,
                                               PROGRAM_HEADER.size, MAX_PROGRAM_HEADERS)):
        kind, flags, file_offset, address, _, file_size, memory_size, align = PROGRAM_HEADER.unpack_from(data, offset)
        if kind != PT_LOAD:
            continue
        file_extent(data, file_offset, file_size)
        checked_end(address, memory_size)
        if (file_size > memory_size or not valid_alignment(align)
                or (align > 1 and file_offset % align != address % align) or flags & ~7):
            raise ValueError("unsupported load segment layout")
        loads.append((index, flags, file_offset, address, file_size, memory_size, align))
    if not loads:
        raise ValueError("no load segments")
    origin = min(row[3] for row in loads)
    if any(row[3] + row[5] - origin > MAX_IMAGE_SPAN for row in loads):
        raise ValueError("image span exceeds collection bound")
    return origin, loads


def section_inventory(data, shoff, shnum, shentsize, shstrndx):
    if shnum == 0 and shoff == 0 and shstrndx == 0:
        return [], None
    if shnum == 0 or shstrndx == SHN_XINDEX:
        raise ValueError("extended section indexes unsupported")
    sections = [SECTION_HEADER.unpack_from(data, offset)
                for offset in table_ranges(data, shoff, shnum, shentsize,
                                           SECTION_HEADER.size, MAX_SECTIONS)]
    if any(sections[0]):
        raise ValueError("unsupported section zero")
    for section in sections[1:]:
        _, kind, flags, address, offset, size, _, _, align, _ = section
        if kind == SHT_NULL:
            continue
        if not valid_alignment(align):
            raise ValueError("invalid section alignment")
        if kind != SHT_NOBITS:
            file_extent(data, offset, size)
        if flags & SHF_ALLOC:
            checked_end(address, size)
    names = string_table(data, sections, shstrndx) if shstrndx else None
    if names is not None:
        for section in sections:
            name_state(data, names, section[0])
    elif any(section[0] for section in sections):
        raise ValueError("section names present without a string table")
    return sections, names


def executable_projection(loads, address, file_offset, size):
    """Require one full file-backed executable load and consistent intersecting projections."""
    if not size:
        return "empty"
    end = address + size
    full = False
    for _, flags, offset, begin, file_size, memory_size, _ in loads:
        if not flags & PF_X:
            continue
        lo, hi = max(begin, address), min(begin + memory_size, end)
        if lo >= hi:
            continue
        if hi > begin + file_size or offset + (lo - begin) != file_offset + (lo - address):
            return "ambiguous"
        full |= begin <= address and end <= begin + file_size
    return "file_backed" if full else "unmapped_or_split"


def executable_sections(sections, names, data, origin, loads):
    rows = {}
    for index, section in enumerate(sections):
        name, kind, flags, address, file_offset, size, _, _, _, _ = section
        if kind == SHT_NULL or (flags & (SHF_ALLOC | SHF_EXECINSTR)) != (SHF_ALLOC | SHF_EXECINSTR):
            continue
        if size > MAX_IMAGE_SPAN:
            raise ValueError("section size exceeds collection bound")
        relative = address - origin
        in_span = 0 <= relative <= MAX_IMAGE_SPAN and size <= MAX_IMAGE_SPAN - relative
        if not in_span:
            projection = "outside_image_span"
        elif kind == SHT_NOBITS:
            projection = "no_file_bytes"
        else:
            projection = executable_projection(loads, address, file_offset, size)
        rows[index] = {
            "section_index": index, "type": kind, "flags": flags, "size_bytes": size,
            "image_relative_start": relative if in_span else None,
            "file_offset": file_offset if kind != SHT_NOBITS else None,
            "name": name_state(data, names, name) if names is not None else "unavailable",
            "projection": projection,
        }
    return rows


def symbol_inventory(data, sections, code_sections, origin):
    counts = dict.fromkeys(("non_function", "undefined", "zero_sized", "unsupported_index",
                           "outside_admitted_section", "outside_section_range", "admitted"), 0)
    groups = {}
    tables = []
    total = 0
    for table_index, section in enumerate(sections):
        _, kind, _, _, offset, size, link, _, _, stride = section
        if kind not in (SHT_SYMTAB, SHT_DYNSYM):
            continue
        if stride != SYMBOL.size or size % stride:
            raise ValueError("unsupported symbol table stride")
        count = size // stride
        total += count
        if total > MAX_SYMBOL_ENTRIES:
            raise ValueError("symbol count exceeds collection bound")
        names = string_table(data, sections, link)
        tables.append({"section_index": table_index, "kind": "static" if kind == SHT_SYMTAB else "dynamic",
                       "entries": count})
        for entry_index in range(count):
            name, info, _, index, value, length = SYMBOL.unpack_from(data, offset + entry_index * stride)
            state = name_state(data, names, name)
            if (info & 0x0f) != STT_FUNC:
                counts["non_function"] += 1
            elif index == 0:
                counts["undefined"] += 1
            elif index >= SHN_LORESERVE:
                counts["unsupported_index"] += 1
            elif index >= len(sections):
                raise ValueError("symbol section index outside table")
            elif not length:
                counts["zero_sized"] += 1
            else:
                end = checked_end(value, length)
                row = code_sections.get(index)
                if row is None or row["projection"] != "file_backed":
                    counts["outside_admitted_section"] += 1
                    continue
                section_address = sections[index][3]
                if value < section_address or end > section_address + row["size_bytes"]:
                    counts["outside_section_range"] += 1
                    continue
                file_offset = row["file_offset"] + value - section_address
                key = (value - origin, end - origin, file_offset)
                groups.setdefault(key, []).append({
                    "table_section_index": table_index, "entry_index": entry_index,
                    "code_section_index": index, "name": state,
                })
                counts["admitted"] += 1
    rows = [{"group": ordinal, "image_relative_start": start, "size_bytes": end - start,
             "file_offset": offset, "entries": groups[(start, end, offset)]}
            for ordinal, (start, end, offset) in enumerate(sorted(groups))]
    return tables, counts, rows


def inspect(data):
    if not ELF_HEADER.size <= len(data) <= MAX_FILE_BYTES:
        raise ValueError("fixture size outside collection bound")
    ident, kind, machine, version, _, phoff, shoff, _, ehsize, phentsize, phnum, shentsize, shnum, shstrndx = (
        ELF_HEADER.unpack_from(data))
    if (ident[:7] != b"\x7fELF\x02\x01\x01" or ident[7] not in (0, 3) or ident[8] != 0
            or kind not in (ET_EXEC, ET_DYN) or machine != 62 or version != 1 or ehsize != ELF_HEADER.size or phnum == PN_XNUM):
        raise ValueError("unsupported ELF format")
    origin, loads = load_inventory(data, phoff, phnum, phentsize)
    sections, names = section_inventory(data, shoff, shnum, shentsize, shstrndx)
    code_sections = executable_sections(sections, names, data, origin, loads)
    tables, counts, symbols = symbol_inventory(data, sections, code_sections, origin)
    load_rows = [{"program_index": index, "permissions": "".join(
                     char if flags & bit else "-" for char, bit in (("r", 4), ("w", 2), ("x", 1))),
                  "file_offset": offset, "image_relative_start": address - origin,
                  "file_bytes": file_size, "memory_bytes": memory_size,
                  "zero_filled_bytes": memory_size - file_size, "alignment_bytes": align}
                 for index, flags, offset, address, file_size, memory_size, align in loads]
    executable = [row for row in load_rows if row["permissions"][2] == "x"]
    executable_file_image, _ = coverage((row["image_relative_start"],
                                          row["image_relative_start"] + row["file_bytes"]) for row in executable)
    executable_file_offsets, _ = coverage((row["file_offset"], row["file_offset"] + row["file_bytes"])
                                            for row in executable)
    executable_memory, _ = coverage((row["image_relative_start"],
                                      row["image_relative_start"] + row["memory_bytes"]) for row in executable)
    admitted_sections = [row for row in code_sections.values() if row["projection"] == "file_backed"]
    section_coverage, section_overlap = coverage((row["image_relative_start"],
                                                   row["image_relative_start"] + row["size_bytes"])
                                                  for row in admitted_sections)
    symbol_coverage, symbol_overlap = coverage((row["image_relative_start"],
                                                 row["image_relative_start"] + row["size_bytes"])
                                                for row in symbols)
    return {
        "schema_version": 1, "scope": "offline_compiled_layout",
        "elf": {"sha256": hashlib.sha256(data).hexdigest(), "file_bytes": len(data),
                "type": "ET_EXEC" if kind == ET_EXEC else "ET_DYN",
                "machine": "x86-64", "section_table": "present" if sections else "absent"},
        "load_segments": load_rows, "executable_sections": list(code_sections.values()),
        "symbol_tables": tables, "symbol_entry_counts": counts, "symbol_range_groups": symbols,
        "coverage_bytes": {
            "unique_executable_load_file_offsets": executable_file_offsets,
            "unique_executable_load_file_image": executable_file_image,
            "unique_executable_load_memory_image": executable_memory,
            "unique_admitted_executable_sections": section_coverage,
            "multiple_admitted_sections": section_overlap,
            "executable_file_image_outside_admitted_sections": executable_file_image - section_coverage,
            "unique_admitted_symbol_ranges": symbol_coverage,
            "multiple_admitted_symbol_groups": symbol_overlap,
            "admitted_section_bytes_not_attributed_to_symbols": section_coverage - symbol_coverage,
        },
        "unavailable": {"resident_pages": "not observed", "rss_pss": "not observed",
                        "execution_samples": "not observed", "symbol_names": "redacted",
                        "section_names": "redacted"},
    }


def summary(report):
    lines = ["# Offline ELF layout", "", "SHA-256: " + report["elf"]["sha256"],
             "ELF type: " + report["elf"]["type"],
             "File bytes: " + str(report["elf"]["file_bytes"]),
             "Section table: " + report["elf"]["section_table"],
             "", "| Compiled-layout coverage | Bytes |", "| --- | ---: |"]
    for name, value in report["coverage_bytes"].items():
        lines.append("| " + name.replace("_", " ") + " | " + str(value) + " |")
    lines += ["", "Executable section rows: " + str(len(report["executable_sections"])),
              "Symbol tables: " + str(len(report["symbol_tables"])),
              "Admitted symbol-range groups: " + str(len(report["symbol_range_groups"])),
              "", "Names are redacted; table and entry ordinals identify members of exact range groups.",
              "Unattributed bytes are not evidence of padding, inactivity, or nonresidency.",
              "No process memory, residency, CPU, stack, or instruction-cache observation.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--elf", required=True, type=Path, help="owned quiescent Fang build fixture ELF")
    parser.add_argument("--output", required=True, type=Path, help="new report directory")
    args = parser.parse_args()
    try:
        report = inspect(read_fixture(args.elf))
        payload = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode("utf-8")
        if len(payload) > MAX_REPORT_BYTES:
            raise ValueError("report exceeds collection bound")
        args.output.mkdir(mode=0o700, parents=False, exist_ok=False)
        (args.output / "elf-layout.json").write_bytes(payload)
        (args.output / "elf-layout.md").write_text(summary(report), encoding="utf-8")
    except (OSError, ValueError, struct.error):
        parser.exit(1, "ELF fixture unavailable, unsupported, changed or outside collection bounds\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
