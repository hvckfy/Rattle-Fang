"""Independent official Protobuf interoperability oracle, not the generator."""
from pathlib import Path
import subprocess
import sys
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

descriptors = descriptor_pb2.FileDescriptorSet.FromString(Path("schema.bin").read_bytes())
pool = descriptor_pool.DescriptorPool()
for file in descriptors.file:
    pool.Add(file)
Sample = message_factory.GetMessageClass(pool.FindMessageTypeByName("demo.Sample"))
sample = Sample(type=-123, value=0, zigs=[-1, 150, -9], fixeds=[1, 42],
                choice=99, text="hello", blob=b"\x00\xff", ratio=2.5,
                fraction=1.5, active=True)
sample.child.a = 7
sample.children.add(a=1)
sample.inner.id = 42
part = Sample()
part.child.b = b"merge"
# Independently encoded, successive singular embedded occurrences merge.
raw = sample.SerializeToString() + part.SerializeToString()
expected = Sample.FromString(raw)
Path("incoming.bin").write_bytes(raw)
subprocess.run([sys.argv[1]], check=True)
actual = Sample.FromString(Path("outgoing.bin").read_bytes())
assert actual == expected and actual.HasField("value")
print("native generated codecs interoperate with official Protobuf")
