"""Check the exact source vector against an independently pinned encoder.

This runs only in the GitHub-hosted reference fixture, not in Fang runtime.
"""
from pathlib import Path
import re

import hpack
from hpack.huffman_constants import REQUEST_CODES, REQUEST_CODES_LENGTH


def check_static_table():
    """Map all 61 one-based Appendix A indices with a fresh independent decoder."""
    path = Path(__file__).resolve().parents[1] / "src" / "hpack_table.rt"
    text = path.read_text(encoding="utf-8")
    signature = "pub(super) const STATIC: [(&[u8], &[u8]); 61] = [\n"
    if text.count(signature) != 1:
        raise AssertionError("missing or duplicate static table")
    body, end, _ = text.split(signature)[1].partition("\n];")
    rows = []
    for line in body.splitlines():
        match = re.fullmatch(r'    \(b"([:a-z-]+)", b"([^"]*)"\),', line)
        if not match:
            raise AssertionError(f"unrecognised static entry: {line!r}")
        rows.append((match[1].encode("ascii"), match[2].encode("ascii")))
    expected = hpack.Decoder().decode(bytes(range(0x81, 0xbe)), raw=True)
    if not end or len(rows) != 61 or rows != expected:
        raise AssertionError("wrong static table, order or wire index")
    print("HPACK static table agrees with all 61 independent indexed representations")


def trie_from_source():
    """Read the actual decoder table, rejecting gaps and extra expressions."""
    path = Path(__file__).resolve().parents[1] / "src" / "hpack_table.rt"
    text = path.read_text(encoding="utf-8")
    signature = "pub(super) const HUFFMAN: [[i16; 2]; 256] = [\n"
    if text.count(signature) != 1:
        raise AssertionError("missing or duplicate Huffman trie")
    body, end, _ = text.split(signature)[1].partition("\n];")
    rows = []
    for line in body.splitlines():
        match = re.fullmatch(r"    \[(-?\d+), (-?\d+)\],", line)
        if not match:
            raise AssertionError(f"unrecognised trie row: {line!r}")
        rows.append(tuple(map(int, match.groups())))
    if not end or len(rows) != 256:
        raise AssertionError("expected 256 two-way internal nodes")
    return rows


def certify(rows):
    """Verify every internal prefix and every leaf, including forbidden EOS."""
    pending = [(0, 0, 0)]
    internal, leaves = set(), {}
    while pending:
        edge, code, width = pending.pop()
        if edge < 0:
            symbol = -edge - 1
            if symbol > 256 or symbol in leaves:
                raise ValueError(f"invalid or repeated terminal {symbol}")
            leaves[symbol] = code, width
            continue
        if edge >= 256 or edge in internal or width >= 30:
            raise ValueError(f"invalid, shared or cyclic internal node {edge}")
        internal.add(edge)
        for bit, child in enumerate(rows[edge]):
            pending.append((child, 2 * code + bit, width + 1))
    expected_codes = dict(enumerate(zip(REQUEST_CODES, REQUEST_CODES_LENGTH, strict=True)))
    if len(internal) != 256 or len(leaves) != 257 or leaves != expected_codes:
        raise ValueError("trie does not represent every Appendix B word exactly once")
    if leaves[256] != ((1 << 30) - 1, 30):
        raise ValueError("EOS must be thirty one bits")


def check_trie():
    rows = trie_from_source()
    certify(rows)
    eos = next(i for i, row in enumerate(rows) if -257 in row)
    for index, replacement in (
        (0, (0, rows[0][1])),
        (0, (256, rows[0][1])),
        (0, rows[0][::-1]),
        (eos, tuple(-256 if edge == -257 else edge for edge in rows[eos])),
    ):
        changed = rows.copy()
        changed[index] = replacement
        try:
            certify(changed)
        except ValueError:
            continue
        raise AssertionError(f"accepted corrupted trie row {index}")
    print("HPACK trie verified 512 edges, 257 exact words and four negative controls")

source = (Path(__file__).resolve().parents[1] / "src" / "hpack.rt").read_text(
    encoding="utf-8"
)
literal = re.search(r'const INDEPENDENT_HEX: &str = "([0-9a-f]+)";', source)
assert literal is not None, "missing independent fixture"
expected = bytes.fromhex(literal.group(1))
fields = [(b"x-all-octets", bytes(range(256)))]
assert hpack.__version__ == "4.1.0"
check_static_table()
check_trie()
encoder = hpack.Encoder()
assert encoder.encode(fields, huffman=True) == expected
assert encoder.encode(fields, huffman=True) == b"\xbe"
decoder = hpack.Decoder()
assert decoder.decode(expected, raw=True) == fields
assert decoder.decode(b"\xbe", raw=True) == fields
print("Independent HPACK encoder/decoder fixture verified all octets and dynamic index")
