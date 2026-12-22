# Fang protoc plugin

An independent opt-in native Rattle development tool. The generator is a `protoc` plugin, not a second schema parser. It reads the official binary descriptor request on standard input and writes a response on standard output. It does not import Python, add a Fang runtime dependency or implement a gRPC transport. Generated Rattle code depends only on the existing [native Protobuf codec](../../packages/fang-protobuf/README.md).

The selected generation-time compiler is official [protoc 37.1](https://github.com/protocolbuffers/protobuf/releases/tag/v37.1) ([BSD-3-Clause](https://github.com/protocolbuffers/protobuf/blob/v37.1/LICENSE)); its Linux x86-64 archive has published SHA-256 `46f17ec11a31c78aee697c1e588924b8a3c85d72ffbd10690f6b617a331e4bd8`. The plugin follows the pinned [descriptor protocol](https://github.com/protocolbuffers/protobuf/blob/v37.1/src/google/protobuf/compiler/plugin.proto). Rattle and Bazel versions are independently pinned in this module. Before upgrading protoc, regenerate and run the complete proof-enabled consumer and independent interoperability checks. No independent publication or ABI stability is implied.

## Generate and build

On the supported hosted Linux toolchain, build the native binary from this directory:

```sh
bazel build //:protoc_gen_rattle
cd example
mkdir -p generated
protoc --plugin=protoc-gen-rattle=../bazel-bin/protoc_gen_rattle \
  --rattle_out=generated -I . common.proto sample.proto
bazel build //:consumer
```

All transitive imports must be explicitly selected in the same invocation; a single aggregate `fang_proto.rt` is emitted, avoiding separate file load/link conventions. Use a distinct output directory for each schema graph. Type and field names preserve original case, with prefixes and an injective escape for full-name separators and underscores. RPC method paths preserve their original fully qualified spelling; generated input/output aliases and streaming flags describe the schema only.

## Scope and limits

Supports proto3 scalar, enum numbers (including unknown values), nested and acyclic message references, explicit optional presence, repeated and packed scalars (including decoding unpacked/packed mixed input), repeated messages, explicit selected imports and service metadata. Floating-point fields use exact IEEE-754 bit patterns rather than an implicit floating comparison. Singular messages merge occurrences using inherited reader depth; known wrong wire types are rejected, and unknown fields are skipped rather than retained. Oneofs other than synthetic proto3 optional, maps, recursive message references, unselected imports, proto2/editions, extensions and explicit defaults are rejected. No serialization canonicality or full Protobuf conformance is claimed.

The generator accepts at most 16 selected files/imports, 64 messages and 64 enums per schema, 64 fields per message, 128 enum values per enum, 64 methods and 128-byte identifiers (qualified names shorter than 512 bytes). These limits bound validation work before emitting source. The existing bounded codec limits descriptor request and response to 65,531 bytes, nesting to 16, and generated output accordingly. This is intentionally a small tool for bounded schemas. Oversized requests fail rather than allocate unbounded memory. Existing runtime message size/depth ceilings are unchanged. Output is deterministic for the same compiler request, with no timestamps or environment-dependent source paths. The plugin and generated consumer must compile with proofs enabled; that does not constitute a formal proof of every Protobuf semantic.

The hosted workflow generates twice and compares the output, builds a separate consumer module, and exchanges messages with the existing pinned official Python oracle. Python is CI test-only, not a generator or consumer build requirement.
