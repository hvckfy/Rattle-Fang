"""Independent test-only digest/CRC witness; no SQL or runtime dependency."""
from pathlib import Path
import hashlib
import re
import zlib

sources={}
source=(Path(__file__).resolve().parent/"backend.rt").read_text(encoding="utf-8")
for name,dname in (("ONE","D1"),("TWO","D2"),("BOTH","D_BOTH")):
    literal=re.search(r'const '+name+r':&\[u8\]=b"([^"]+)";',source)
    array=re.search(r'const '+dname+r':\[u8;48\]=\[([^]]+)\];',source)
    if literal is None or array is None:
        raise AssertionError("fixture constants changed")
    raw=literal.group(1).replace(r"\n","\n").encode("ascii")
    sources[name]=raw
    assert bytes(int(value,16) for value in array.group(1).split(","))==hashlib.sha384(raw).digest()
assert sources["ONE"]+sources["TWO"]==sources["BOTH"]
key=re.search(r"const LOCK_KEY:i64=([0-9]+);",source)
assert key is not None
assert int(key.group(1))==0x3d32ad9e*zlib.crc32(b"fang_sqlx")
print("Independent three SHA-384 fixture sources and SQLx CRC key confirmed")
