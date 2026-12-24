# Fang Protobuf

An independent experimental native Rattle package for explicit Protocol Buffers wire encoding and decoding. The normal Fang library has no dependency on this module, and this module has no foreign dependency, code generator, schema parser, or transport implementation. The separate [native protoc plugin](../../tools/fang-protoc/README.md) generates bounded schema codecs using this package, without adding a generation-time dependency to the runtime.

Use the pinned module declarations ([MODULE.bazel](MODULE.bazel)) and Bazel 9.3.1. An application can decode a validated buffered HTTP request or gRPC message with a schema-specific codec. The package does not dispatch RPCs or set HTTP content types.

```rust
use fang_protobuf::{Reader, Writer};

fn decode(bytes: &[u8]) -> Result<u32, fang_protobuf::Error> {
    let mut value = 0;
    let mut reader = Reader::new(bytes)?;
    while let Some(field) = reader.next()? {
        if field.number() == 1 { value = field.uint32()?; }
    }
    Ok(value)
}

fn encode(value: u32) -> Result<Vec<u8>, fang_protobuf::Error> {
    let mut writer = Writer::new();
    writer.uint32(1, value)?;
    Ok(writer.finish())
}
```

This codec borrows input slices and validates all field framing before producing a field. Numeric methods cover signed and unsigned 32/64-bit varints, ZigZag, booleans, enum numbers, fixed and signed fixed integers, plus IEEE-754 float/double values. Typed `float` and `double` methods use the pinned toolchain's bit conversions; `float_bits` and `double_bits` are also available for directly preserving wire bits including infinities, signed zero and NaN payloads. Strings require valid UTF-8. Bytes remain arbitrary octets. `Field::message` provides a nested reader with the inherited depth budget, and `Writer::message` builds a bounded nested message. Packed repeated scalars use `Field::packed` / `PackedWriter`; a schema codec can append unpacked occurrences and multiple packed segments in order. Never use a fresh top-level reader to interpret nested messages.

The wire format has no schema. A message codec initializes proto3 implicit defaults, assigns the last singular scalar/string/bytes occurrence, preserves unknown enum numbers, merges repeated occurrences of a singular embedded message, distinguishes present empty embedded messages from absence where required, and appends repeated fields. Unknown fields can be skipped by ignoring fields whose number the schema does not recognize; bounded legacy groups are consumed and skipped with matching end tags. This package does not retain unknown fields for round trips, derive presence from declarations, expose legacy group encoding, or implement generated maps, oneofs, extensions or service descriptors. Explicit schema code decides what field numbers and wire types are permitted.

The fixed message limit is 65,531 bytes (leaving five bytes for a bounded 64 KiB gRPC frame). Nested message/group depth is limited to 16 below the top-level message. A reader never allocates from a length prefix; it checks the actual remaining bytes before slicing. Over-ten-byte, overflowing and nonminimal varints are rejected (a deliberately stricter subset than decoders that accept nonminimal encodings). Invalid field numbers, invalid/reserved wire types, mismatched groups, truncated fields and invalid UTF-8 produce a fixed error category with no input bytes. Abandon a reader after an error. Writers check the complete field's size before modifying the output and use fixed ten-byte scratch storage for varints and tags rather than allocating per scalar. Nested writers and explicit application-owned decoded values can retain additional memory bounded by message/depth limits and the application's schema; these are wire-size ceilings, not process RSS guarantees.

The [independent hosted fixture](tests/interop.rt) uses explicit schema code including defaults, latest values, merged nested messages and mixed packed/unpacked scalar fields. An [official Python protobuf 7.37.1 oracle](tests/interop.py) exchanges actual messages in both directions and compares semantic values, not serialization byte equality. The maintained official Python wheel ([release](https://github.com/protocolbuffers/protobuf/releases/tag/v37.1), [BSD-3-Clause license](https://github.com/protocolbuffers/protobuf/blob/v37.1/LICENSE)) is pinned by [SHA-256](tests/requirements.txt) and used only in CI. The native package and proof-enabled tests use the pinned Rattle toolchain. [Hosted run 51161888641](https://github.com/hvckfy/Rattle-Fang/actions/runs/51161888641) at `a674d1daa72027a34ce651526ac8706b197c54a6` passed the proof-enabled native wire suite and actual two-way official Protobuf interoperability. Later source changes require their own exact-head checks. No conformance, whole-application proof or publication is implied.

## Cursor and writer contracts

The [production helpers](src/bounds.rt) and [list lemmas](proofs/Lib.antt) specify each step. A successful read takes exactly the requested prefix and leaves its suffix. The length-delimited step rejects a size above 65,531 before conversion and checks the remaining bytes before slicing. A rejected length-delimited split leaves the payload untouched. The tag and length may already be consumed. A truncated varint can consume all remaining bytes. Stop using the reader on error. String conversion preserves every byte on success and returns only `Utf8` on invalid input.

An embedded message spends one level. While skipping groups, inherited depth plus the number of unmatched starts stays at most 16. Each matching end removes the most recent start. A mismatch terminates the read. A length-delimited payload inside a group is opaque even if it contains end-tag bytes.

An append checks room for the encoded tag, optional length and payload before copying any of them. A packed element uses the same operation with empty tag and length. On error the previous byte sequence remains intact. The [caller](src/lib.rt) passes the next depth and a separate buffer to a nested writer callback. A failed callback or invalid tag returns before the parent append. An oversized completed child fails the same preflight as other byte fields. The cap applies to each wire buffer separately. Callbacks must keep the supplied writer and its inherited depth. They can construct independent buffers or place arbitrary data inside byte fields.

These contracts rely on the caller for scalar and tag decoding, wire dispatch, the sequence of group operations and the callback boundary. The list equalities describe contents. Slice lifetimes and storage identity rely on the pinned compiler and standard library. The [proof controls](tests/check_bounds_proofs.py) include a behavior-preserving edit and isolated changes to consumption, depth, group matching, UTF-8 and writer atomicity.

[Package job, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51468468650/job/159051315219) checked `0cf3d730cfdd687c856c18c6ea0a1920844a6691` with Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1 on GitHub-hosted Ubuntu 24.04. The `//:fang_protobuf` library and test theorem checks passed. The job checked the `//:interop` and `//:wire_test_harness` verdicts, ran `//:wire_test` and passed the two-way exchange with official Python Protobuf 7.37.1. The equivalent edit built and each of 16 defects failed in its intended method. The [generated consumer](https://github.com/hvckfy/Rattle-Fang/actions/runs/51468468789/job/159051316515) and [independent gRPC wire consumer](https://github.com/hvckfy/Rattle-Fang/actions/runs/51468468543/job/159051315065) passed at the same revision.
