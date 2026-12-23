"""Check the exact source vector against an independently pinned encoder.

This runs only in the GitHub-hosted reference fixture, not in Fang runtime.
"""
from pathlib import Path
import re

import hpack

source = (Path(__file__).resolve().parents[1] / "src" / "hpack.rt").read_text(
    encoding="utf-8"
)
literal = re.search(r'const INDEPENDENT_HEX: &str = "([0-9a-f]+)";', source)
assert literal is not None, "missing independent fixture"
expected = bytes.fromhex(literal.group(1))
fields = [(b"x-all-octets", bytes(range(256)))]
assert hpack.__version__ == "4.1.0"
encoder = hpack.Encoder()
assert encoder.encode(fields, huffman=True) == expected
assert encoder.encode(fields, huffman=True) == b"\xbe"
decoder = hpack.Decoder()
assert decoder.decode(expected, raw=True) == fields
assert decoder.decode(b"\xbe", raw=True) == fields
print("Independent HPACK encoder/decoder fixture verified all octets and dynamic index")
