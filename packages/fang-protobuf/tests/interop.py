"""Independent official protobuf oracle using dynamic descriptors (no protoc plugin)."""
import math
import pathlib
import struct
import subprocess
import sys
import tempfile

import google.protobuf
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

assert google.protobuf.__version__ == "7.37.1"
F = descriptor_pb2.FieldDescriptorProto
file = descriptor_pb2.FileDescriptorProto(name="sample.proto", package="fang.fixture", syntax="proto3")
enum = file.enum_type.add(name="Choice")
enum.value.add(name="ZERO", number=0)
enum.value.add(name="ONE", number=1)
child = file.message_type.add(name="Child")
sample = file.message_type.add(name="Sample")


def field(message, number, name, kind, repeated=False, type_name=None):
    item = message.field.add(name=name, number=number, type=kind,
                             label=F.LABEL_REPEATED if repeated else F.LABEL_OPTIONAL)
    if type_name:
        item.type_name = type_name


field(child, 1, "a", F.TYPE_UINT32)
field(child, 2, "b", F.TYPE_BYTES)
for number, (name, kind) in enumerate((
    ("i32_value", F.TYPE_INT32), ("i64_value", F.TYPE_INT64),
    ("u32_value", F.TYPE_UINT32), ("u64_value", F.TYPE_UINT64),
    ("zig32", F.TYPE_SINT32), ("zig64", F.TYPE_SINT64),
    ("f32_value", F.TYPE_FIXED32), ("f64_value", F.TYPE_FIXED64),
    ("sf32", F.TYPE_SFIXED32), ("sf64", F.TYPE_SFIXED64),
    ("truth", F.TYPE_BOOL), ("choice", F.TYPE_ENUM),
    ("text", F.TYPE_STRING), ("blob", F.TYPE_BYTES),
    ("float", F.TYPE_FLOAT), ("double", F.TYPE_DOUBLE),
), 1):
    field(sample, number, name, kind, type_name=".fang.fixture.Choice" if kind == F.TYPE_ENUM else None)
field(sample, 17, "child", F.TYPE_MESSAGE, type_name=".fang.fixture.Child")
field(sample, 18, "zigs", F.TYPE_SINT32, repeated=True)
field(sample, 19, "fixeds", F.TYPE_FIXED64, repeated=True)
field(sample, 20, "floats", F.TYPE_FLOAT, repeated=True)
field(sample, 21, "enums", F.TYPE_ENUM, repeated=True, type_name=".fang.fixture.Choice")
field(sample, 22, "blobs", F.TYPE_BYTES, repeated=True)
field(sample, 23, "omitted", F.TYPE_UINT32)
pool = descriptor_pool.DescriptorPool()
pool.Add(file)
Sample = message_factory.GetMessageClass(pool.FindMessageTypeByName("fang.fixture.Sample"))


def varint(value):
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def tag(number, wire):
    return varint((number << 3) | wire)


def main(executable):
    first = Sample(i32_value=7, text="old", choice=1, zigs=[-1], fixeds=[1], floats=[1.5], enums=[1])
    first.child.a = 123
    second = Sample(
        i32_value=-(2**31), i64_value=-(2**63), u32_value=2**32-1, u64_value=2**64-1,
        zig32=-123456, zig64=-1234567890123, f32_value=0xdeadbeef, f64_value=0xdeadbeefcafebabe,
        sf32=-123456, sf64=-1234567890123, truth=True, choice=99, text="привет", blob=b"\x00\xff",
        float=-1.5, double=2.5, zigs=[150], fixeds=[2**64-1], floats=[-2.5], enums=[99],
        blobs=[b"one", b"", b"\x00"],
    )
    second.child.b = b"merge"
    # Reference implementation emits packed scalar fields. Add unpacked values
    # of each wire class and unknown fields including a deprecated group.
    wire = (first.SerializeToString() + second.SerializeToString()
            + tag(18, 0) + varint(17)
            + tag(19, 1) + struct.pack("<Q", 42)
            + tag(20, 5) + struct.pack("<f", 3)
            + tag(21, 0) + varint(2**64-1)
            + tag(120, 0) + varint(99)
            + tag(121, 3) + tag(1, 0) + varint(42) + tag(121, 4))
    expected = Sample.FromString(wire)
    expected.DiscardUnknownFields()
    assert expected.child.a == 123 and expected.child.b == b"merge"
    assert list(expected.zigs) == [-1, 150, -9]
    assert list(expected.fixeds) == [1, 2**64-1, 42]
    assert list(expected.floats) == [1.5, -2.5, 3]
    assert list(expected.enums) == [1, 99, -1]
    with tempfile.TemporaryDirectory() as directory:
        path = pathlib.Path(directory)
        (path / "incoming.bin").write_bytes(wire)
        subprocess.run([executable], cwd=directory, check=True, timeout=30)
        actual = Sample.FromString((path / "outgoing.bin").read_bytes())
        assert actual == expected
        empty = Sample.FromString((path / "default.bin").read_bytes())
        assert empty == Sample() and not empty.HasField("child")
        assert math.isclose(actual.float, -1.5) and math.isclose(actual.double, 2.5)
    print("official protobuf 7.37.1 two-way semantic interoperability passed")


if __name__ == "__main__":
    main(str(pathlib.Path(sys.argv[1]).resolve()))
