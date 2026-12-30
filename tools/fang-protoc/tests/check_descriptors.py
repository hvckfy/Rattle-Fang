"""Check name bounds and the message graph of the built plugin on official descriptor requests."""

import hashlib
import subprocess
import sys

from google.protobuf.compiler import plugin_pb2
from google.protobuf.descriptor_pb2 import FieldDescriptorProto

TOO_LONG = "qualified name exceeds schema limit"
NOT_A_NAME = "invalid descriptor identifier"
RECURSIVE = "recursive messages are unsupported"
UNKNOWN = "unknown imported message type"
DUPLICATE = "duplicate message type"

PART = "p" * 127
PACKAGE = ".".join([PART] * 3)  # 383 bytes
PARENT = ".".join([PART] * 2)  # With a message named PART, a scope of 383 bytes


def schema(package=""):
    request = plugin_pb2.CodeGeneratorRequest(file_to_generate=["schema.proto"])
    return request, request.proto_file.add(name="schema.proto", package=package, syntax="proto3")


def refer(message, *targets):
    for number, target in enumerate(targets, len(message.field) + 1):
        message.field.add(name=f"f{number}", number=number, label=FieldDescriptorProto.LABEL_OPTIONAL,
                          type=FieldDescriptorProto.TYPE_MESSAGE, type_name="." + target)


def named(kind, package, name):
    """A schema that declares `name`, and the generated text that spells its full name."""
    request, file = schema(package)
    scope, full = file, f"{package}.{name}" if package else name
    if kind.startswith("nested "):
        scope, full = file.message_type.add(name=PART), f"{package}.{PART}.{name}"
    escaped = full.replace("_", "__").replace(".", "_d")
    if kind.endswith("message"):
        (scope.message_type if scope is file else scope.nested_type).add(name=name)
        return request, f"pub struct Msg_{escaped} {{"
    if kind.endswith("enum"):
        scope.enum_type.add(name=name).value.add(name="ZERO", number=0)
        return request, f"pub const Enum_{escaped}_dZERO: i32 = 0;"
    file.message_type.add(name="M")
    message = f".{package}.M" if package else ".M"
    file.service.add(name=name).method.add(name="Call", input_type=message, output_type=message)
    return request, f'"/{full}/Call"'


def graph(*messages):
    """A schema of (name, references) in this order, and the generated declarations in that order."""
    request, file = schema()
    for name, targets in messages:
        refer(file.message_type.add(name=name), *targets)
    return request, [f"pub struct Msg_{name} {{" for name, _ in messages]


def cases():
    for kind, package in (("message", PACKAGE), ("enum", PACKAGE), ("service", PACKAGE),
                          ("nested message", PARENT), ("nested enum", PARENT)):
        yield f"{kind}, full name of 511 bytes", *named(kind, package, "n" * 127), None
        yield f"{kind}, full name of 512 bytes", *named(kind, package, "n" * 128), TOO_LONG
        yield f"{kind}, identifier of 129 bytes", *named(kind, package, "n" * 129), NOT_A_NAME
    for kind in ("message", "enum", "service"):
        yield f"{kind} without a package, 128 bytes", *named(kind, "", "n" * 128), None
        yield f"{kind} without a package, 129 bytes", *named(kind, "", "n" * 129), NOT_A_NAME

    # The first error wins: the package, then the fields, the identifier, the full name, repeated fields.
    yield "invalid package first", *named("message", PACKAGE + "." + "p" * 129, "n" * 128), "invalid package name"
    yield "invalid identifier first", *named("message", PACKAGE, "1" + "n" * 127), NOT_A_NAME
    request, file = schema(PACKAGE)
    file.message_type.add(name="n" * 128).field.add(
        name="a", number=1, label=FieldDescriptorProto.LABEL_OPTIONAL,
        type=FieldDescriptorProto.TYPE_INT32, oneof_index=0)
    yield "unsupported field first", request, "", "oneof is unsupported"
    request, file = schema(PACKAGE)
    message = file.message_type.add(name="n" * 128)
    for _ in range(2):
        message.field.add(name="a", number=1, label=FieldDescriptorProto.LABEL_OPTIONAL,
                          type=FieldDescriptorProto.TYPE_INT32)
    yield "full name before repeated fields", request, "", TOO_LONG

    chain = [(f"M{i}", [f"M{i + 1}"] if i < 63 else []) for i in range(64)]
    yield "chain of 64, users first", *graph(*chain), None
    yield "chain of 64, users last", *graph(*reversed(chain)), None
    yield "chain of 64, interleaved", *graph(*chain[::2], *chain[1::2]), None
    yield "shared and repeated references", *graph(
        ("A", ["B", "B", "C"]), ("D", []), ("B", ["D"]), ("C", ["D", "B"])), None
    yield "self reference", *graph(("A", []), ("B", ["B"])), RECURSIVE
    pair = [("A", ["B"]), ("B", ["A"])]
    yield "two-message cycle", *graph(*pair), RECURSIVE
    yield "two-message cycle, other order", *graph(*reversed(pair)), RECURSIVE
    yield "cycle between acyclic messages", *graph(("U", ["A"]), *pair, ("L", [])), RECURSIVE
    yield "chain of 64 closed to a cycle", *graph(*chain[:63], ("M63", ["M0"])), RECURSIVE
    yield "unknown message", *graph(("A", ["Missing"])), UNKNOWN
    yield "unknown message before a cycle", *graph(*pair, ("C", ["Missing"])), UNKNOWN
    yield "repeated message", *graph(("A", ["Missing"]), ("A", [])), DUPLICATE
    yield "unknown message before a repeated one", *graph(("A", ["Missing"]), ("B", []), ("B", [])), UNKNOWN


def generate(plugin, request):
    run = subprocess.run([plugin], input=request.SerializeToString(), stdout=subprocess.PIPE,
                         check=True, timeout=10)
    return plugin_pb2.CodeGeneratorResponse.FromString(run.stdout)


def main():
    failed = False
    for name, request, declared, reason in cases():
        response = generate(sys.argv[1], request)
        if reason is not None:
            passed = reason in response.error and not response.file
            outcome = response.error or "accepted"
        else:
            source = "".join(file.content for file in response.file)
            declared = [declared] if isinstance(declared, str) else declared
            places = [source.find(text) for text in declared]
            passed = not response.error and -1 not in places and places == sorted(places)
            outcome = response.error or "accepted, sha256 " + hashlib.sha256(source.encode()).hexdigest()
        print(f"{'ok' if passed else 'FAILED'}: {name}: {outcome}")
        failed |= not passed
    raise SystemExit(failed)


if __name__ == "__main__":
    main()
