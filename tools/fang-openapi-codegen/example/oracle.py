"""Independent fixed-source, order, refusal and bound fixtures for the native tool."""
import copy
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
GENERATOR = Path(sys.argv[1]).resolve()
FIXTURE = (HERE / "schema.json").read_bytes()
EXPECTED = (HERE / "expected.rt.txt").read_bytes()


def encode(document):
    return json.dumps(document, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def invoke(data):
    return subprocess.run(
        [str(GENERATOR)], input=data, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=20, check=False,
    )


def accept(data):
    result = invoke(data)
    if result.returncode != 0 or result.stderr:
        raise AssertionError("positive fixture refused")
    if not result.stdout.startswith(b"#![dialect(Rust)]\n") or len(result.stdout) > 65536:
        raise AssertionError("positive fixture output is not bounded source")
    return result.stdout


def reject(data):
    result = invoke(data)
    if result.returncode != 1 or result.stdout != b"" or not result.stderr:
        raise AssertionError("negative fixture accepted, crashed, or emitted output")


def document(schemas):
    return {
        "openapi": "3.2.0", "info": {"title": "Synthetic", "version": "1"},
        "paths": {}, "components": {"schemas": schemas},
    }


def model(properties, required=()):
    return {
        "type": "object", "properties": properties,
        "required": list(required), "additionalProperties": False,
    }


def prop(schema):
    return encode(document({"Sample": model({"value": schema})}))


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def arrays(count):
    schema = {"type": "string"}
    for _ in range(count):
        schema = {"type": "array", "items": schema}
    return schema


def chain(count):
    schemas = {}
    for i in range(count):
        field = ref("M" + str(i + 1)) if i + 1 < count else {"type": "boolean"}
        schemas["M" + str(i)] = model({"value": field}, ["value"])
    return encode(document(schemas))


def reverse_members(value):
    if isinstance(value, dict):
        return {key: reverse_members(value[key]) for key in reversed(value)}
    if isinstance(value, list):
        return [reverse_members(item) for item in value]
    return value


# The expected file is authored independently. Do not generate the oracle from
# the implementation. A second generation and reversed input object order
# must produce exactly the same bytes.
if accept(FIXTURE) != EXPECTED or accept(FIXTURE) != EXPECTED:
    raise AssertionError("fixed source mismatch")
original = json.loads(FIXTURE)
if accept(encode(reverse_members(original))) != EXPECTED:
    raise AssertionError("member order changed generated source")
info = copy.deepcopy(original)
info["info"]["title"] = 'braces {}, commas, escaped quote ", backslash \\ and Unicode Ä'
if accept(encode(info)) != EXPECTED:
    raise AssertionError("non-emitted info text changed generated source")

# Legal scalar/array/ref declarations and finite identifier bounds.
small = document({"Sample": model({"value": {"type": "boolean"}}, ["value"])})
if b"    pub f_value: bool,\n" not in accept(encode(small)):
    raise AssertionError("required scalar type was not generated")
small = document({"Sample": model({"value": arrays(4)})})
if b"    pub f_value: Option<Vec<Vec<Vec<Vec<String>>>>>,\n" not in accept(encode(small)):
    raise AssertionError("bounded nested optional array was not generated")
accept(chain(8))
accept(encode(document({"M" + str(i): model({}) for i in range(16)})))
accept(encode(document({"Sample": model({"p" + str(i): {"type": "string"} for i in range(16)})})))
accept(encode(document({"A" * 64: model({"f" * 64: {"type": "string"}})})))
# Conservative expansion weight = 1 + 15*(1+16) = 256.
leaf = model({"p" + str(i): {"type": "boolean"} for i in range(15)})
accept(encode(document({"Leaf": leaf, "Root": model({"r" + str(i): ref("Leaf") for i in range(15)})})))
padded = FIXTURE + b" " * (65536 - len(FIXTURE))
if accept(padded) != EXPECTED:
    raise AssertionError("exact input cap did not retain the same source")

# Every refused schema must exit normally with error status and no stdout.
for schema in (
    {"type": "unknown"},
    {"type": "number"},
    {"type": ["boolean", "null"]},
    {"type": "integer"},
    {"type": "integer", "format": "uint64"},
    {"type": "integer", "format": "int64", "minimum": 0},
    {"type": "string", "format": "email"},
    {"type": "string", "default": "value"},
    {"type": "string", "enum": ["value"]},
    {"oneOf": [{"type": "boolean"}, {"type": "string"}]},
    {"type": "object", "properties": {}, "additionalProperties": False},
    {"type": "array"},
    {"type": "array", "items": {"type": "boolean"}, "maxItems": 8},
    {"$ref": "https://example.invalid/schema"},
    {"$ref": "#/components/schemas/Missing"},
    {"$ref": "#/components/schemas/Sample"},
    {"$ref": "#/components/schemas/Sample/extra"},
    {"$ref": "#/components/schemas/Sample", "type": "string"},
    arrays(5),
    True, False, None,
):
    reject(prop(schema))

reject(chain(9))
reject(encode(document({"A": model({"b": ref("B")}), "B": model({"a": ref("A")})})))
reject(encode(document({"A": model({"items": {"type": "array", "items": ref("A")}})})))
reject(encode(document({"M" + str(i): model({}) for i in range(17)})))
reject(encode(document({"Sample": model({"p" + str(i): {"type": "boolean"} for i in range(17)})})))
reject(encode(document({"A" * 65: model({})})))
reject(encode(document({"Sample": model({"f" * 65: {"type": "boolean"}})})))
reject(encode(document({"Leaf": leaf, "Root": model({"r" + str(i): ref("Leaf") for i in range(16)})})))
for bad in ("with-dash", "with.dot", " space", "9name", "a;\n", "nonASCIIä"):
    reject(encode(document({bad: model({})})))
    reject(encode(document({"Sample": model({bad: {"type": "boolean"}})})))
reject(encode(document({"Sample": model({"value": {"type": "string"}}, ["noSuchField"])})))
reject(encode(document({"Sample": model({"value": {"type": "string"}}, ["value", "value"])})))
reject(encode(document({"Sample": {"type": "object", "properties": {}}})))
reject(encode(document({"Sample": {"type": "object", "properties": {}, "additionalProperties": True}})))
reject(encode(document({"Sample": {"type": "object", "properties": [], "additionalProperties": False}})))
reject(encode(document({"Sample": {"type": "boolean"}})))
reject(encode(document({})))

for key, value in (
    ("openapi", "3.1.0"),
    ("paths", {"/sample": {}}),
    ("webhooks", {}),
    ("security", []),
    ("components", {"schemas": {"Sample": model({})}, "responses": {}}),
    ("info", {"title": "", "version": "1"}),
    ("info", {"title": "x", "version": "1", "description": "not supported"}),
):
    invalid = copy.deepcopy(original)
    invalid[key] = value
    reject(encode(invalid))

reject(b"")
reject(b"\xff")
reject(b"{}")
reject(b"{")
reject(FIXTURE + b"{}")
reject(FIXTURE + b" " * (65537 - len(FIXTURE)))
# The base parser accepts repeated/escaped names; the generator's subset does
# not. Replace only the named occurrence and retain an otherwise valid document.
compact = encode(original)
reject(compact.replace(b'"openapi":"3.2.0"', b'"openapi":"3.2.0","openapi":"3.2.0"', 1))
reject(compact.replace(b'"Task":', b'"\\u0054ask":', 1))
reject(compact.replace(b'"Task":', b'"Task":{},"Task":', 1))
reject(compact.replace(b'"active":', b'"active":{},"active":', 1))
reject(compact.replace(b'"#/components/schemas/Address"', b'"#/components/schemas/\\u0041ddress"', 1))
reject(json.dumps(document({"é": model({})}), ensure_ascii=False).encode("utf-8"))

# Only a fully accepted independent fixture is written to a fixed output
# location for the separate compiled consumer. No path is taken from schema.
generated = HERE / "generated"
generated.mkdir(exist_ok=True)
# Compile the actual generator output, not merely the independent fixture.
actual = accept(FIXTURE)
if actual != EXPECTED:
    raise AssertionError("source changed after qualification")
(generated / "models.rt").write_bytes(actual)
print("bounded OpenAPI generator fixtures passed")
