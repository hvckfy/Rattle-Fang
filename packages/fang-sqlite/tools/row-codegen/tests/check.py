"""Check a bounded native generator against independently written source fixtures."""
import json
from pathlib import Path
import subprocess
import sys


TOOL = Path(sys.argv[1]).resolve(strict=True)
FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "snapshot"
LIMIT = 16_384
VERSION = "fang.sqlite.row.v1"


def invoke(data):
    return subprocess.run([str(TOOL)], input=data, capture_output=True,
                          timeout=10, check=False)


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def success(data):
    result = invoke(data)
    if result.returncode or result.stderr or not 0 < len(result.stdout) <= LIMIT:
        raise AssertionError(("expected source", result.returncode, result.stderr))
    return result.stdout


def refused(data):
    result = invoke(data)
    if result.returncode != 1 or result.stdout or not result.stderr:
        raise AssertionError(("expected refusal without source", result.returncode, result.stdout[:80]))


for stem in ("entry", "count"):
    snapshot = (FIXTURES / (stem + ".json")).read_bytes()
    expected = (FIXTURES / (stem + ".rt")).read_bytes()
    if not success(snapshot) == success(snapshot) == success(encode(json.loads(snapshot))) == expected:
        raise AssertionError("generated fixture bytes differ: " + stem)

basic = [VERSION, "Count", [["total", "integer", False]]]
plain = encode(basic)
if success(plain.replace(b"total", br"t\u006ftal")) != success(plain):
    raise AssertionError("equivalent decoded names must emit identical source")
if success(plain + b" " * (LIMIT - len(plain))) != success(plain):
    raise AssertionError("inclusive document limit")
refused(plain + b" " * (LIMIT + 1 - len(plain)))

# Column order carries wire meaning; changing it must change the generated reader.
a = ["x", "integer", False]
b = ["y", "real", True]
ab = success(encode([VERSION, "Row", [a, b]]))
ba = success(encode([VERSION, "Row", [b, a]]))
if b"f_x: row.integer(0)?" not in ab or b"f_x: row.integer(1)?" not in ba or ab == ba:
    raise AssertionError("result positions must follow the declared order")

names = [("a" * 46 + f"{n:02d}") for n in range(64)]
widest = [[name, "blob", True] for name in names]
boundary = success(encode([VERSION, "M" * 48, widest]))
if b"row.nullable_blob(63)?" not in boundary:
    raise AssertionError("64-column decoder truncated")
for document in ([], {}, [VERSION, "Row"], [VERSION, "Row", [a], "extra"],
                 ["fang.sqlite.row.v2", "Row", [a]], [1, "Row", [a]],
                 [VERSION, "", [a]], [VERSION, "2Row", [a]],
                 [VERSION, "A" * 49, [a]], [VERSION, "Row", []],
                 [VERSION, "Row", widest + [["extra", "text", False]]],
                 [VERSION, "Row", [a, a]], [VERSION, "Row", [["x", "numeric", False]]],
                 [VERSION, "Row", [["x", "integer", 0]]],
                 [VERSION, "Row", [["x", "integer"]]],
                 [VERSION, "Row", [["x", "integer", False, 0]]],
                 [VERSION, "Row", [["a/b", "real", False]]],
                 [VERSION, "Row", [["é", "text", True]]],
                 [VERSION, "Row", [["x" * 49, "blob", False]]]):
    refused(encode(document))
refused(b'["fang.sqlite.row.v1","R",[["x","text",true],["\\u0078","text",true]]]')
for malformed in (b"", b"\xff", plain[:-1], plain + plain):
    refused(malformed)
print("Snapshot source, profile, ordering and refusal fixtures passed.")
