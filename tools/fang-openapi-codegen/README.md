# Fang OpenAPI schema generator

An independent, opt-in native Rattle development tool for a small [OpenAPI 3.2.0](https://spec.openapis.org/oas/v3.2.0.html) JSON schema profile. It emits Rattle type declarations, not handlers, HTTP clients, request validation, JSON codecs or a full OpenAPI validator. Fang itself does not depend on the generator. [#383](https://github.com/hvckfy/Rattle-Fang/issues/383) remains open for broader schemas, typed request/response codecs, operations and client/server generation.

## Generate types

Build the tool on the pinned hosted Linux toolchain from this directory. The generator uses Fang's existing bounded `JsonTree` input API and the pinned Rattle standard library. The generated source itself needs only Rattle's standard library.

```sh
bazel build //:fang_openapi_codegen
bazel-bin/fang_openapi_codegen < example/schema.json > models.rt
```

The tool reads one complete JSON document from standard input. It writes one source document to standard output only after validation, reference resolution and complete bounded rendering. It never interprets schema names or references as file paths, fetches network resources, or executes generated source. Refusal exits with status 1, prints a fixed diagnostic to standard error and writes no source bytes. Shell output redirection itself can create or truncate a file before the tool runs; do not overwrite a working generated file until generation succeeds.

The [sample schema](example/schema.json) generates the separately authored [expected source](example/expected.rt.txt). The [consumer](example/consumer.rt) constructs the generated types. The following profile is intentionally smaller than an API description with operations:

```json
{
  "openapi": "3.2.0",
  "info": {"title": "Models", "version": "1"},
  "paths": {},
  "components": {"schemas": {"Item": {
    "type": "object",
    "additionalProperties": false,
    "properties": {"id": {"type": "integer", "format": "int64"}},
    "required": ["id"]
  }}}
}
```

It emits `Model_Item` with `pub f_id: i64`. Every schema/property identifier gets a fixed `Model_`/`f_` prefix, retaining case and original ASCII identifier spelling. Top-level models and their fields are emitted in ascending ASCII byte order, independently of object member order. No paths, timestamps or descriptions enter the source.

## Supported schema profile

- The root contains exactly `openapi`, `info`, `paths` and `components`. Only version `3.2.0` is accepted. `info` contains its nonempty `title` and `version`; `paths` is an empty object, and `components` contains only a nonempty `schemas` map. Other fields, including security and operation declarations, are refused rather than ignored.
- Each named component is a closed object schema: `type: object`, `properties`, explicit `additionalProperties: false`, and an optional `required` array. The repeated names in `required` must be distinct declared properties. Unlisted properties become `Option<T>`; required properties become `T`. An empty property map is allowed.
- A property schema has one supported scalar type, a homogeneous array with `items`, or a sole `$ref` with the exact literal `#/components/schemas/Name` syntax. All referenced models must exist; cycles, escaped pointer names, external references, reference siblings, inline object types and other schema features are refused. Arrays may hold other arrays, scalar values or named models.
- Literal `type: string` maps to `String`, `type: boolean` to `bool`, and `type: integer` with explicit `format: int32` or `format: int64` to `i32` or `i64`. This is a declared representation choice, not a validation claim about JSON Schema's unbounded integer domain or format annotations. Arrays map to `Vec<T>`. There is no null-union, numeric rounding, polymorphism, enum or default-value implementation. Unknown keywords and unsupported types are refused.
- Documents use the existing complete JSON parser. Object keys must use literal ASCII spelling, not backslash escapes; every object in the supported grammar has unique keys and a fixed allowed member set or validated identifier map. Schema type words, format words and reference strings also use literal spelling. The `info` strings may contain decoded Unicode and JSON escapes because they are not emitted. Whitespace is accepted. This is not a general JSON canonicalization algorithm.

| Limit | Value |
| --- | ---: |
| Input and output bytes | 65,536 each |
| Indexed JSON values and container levels | 8,192 and 32 (Fang parser limits) |
| Named components and properties per component | 16 each |
| ASCII identifier length | 64 bytes |
| Decoded info string length | 256 bytes |
| Nested array constructors per property | 4 |
| Named model reference depth, including its root | 8 |
| Conservative expanded model weight | 256 |

The expansion weight starts at one per model, adds one per field and array constructor, and adds the referenced model's weight for each occurrence, including optional and array-contained references. This bounds the accepted schema graph conservatively, not an allocator's memory use. Generated `String` and `Vec` values remain caller-owned; the tool limits schema generation, not application object sizes. There is no full schema or instance validation guarantee.

## Verification

The [targeted workflow](../../.github/workflows/fang-openapi-codegen.yml) builds the native generator with the pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1, then runs the independent test-only [Python fixture](example/oracle.py). It compares exact source bytes against the authored example twice and under reordered object members, exercises refusal and finite resource boundaries, and builds and executes a separate Rattle consumer from the actual generated source. Python is not a generator dependency. No application or network input is used; generated declarations from the finite fixtures are compiled only in the verification job.

This is a source candidate; hosted verification on the exact revision is required. Proof-enabled builds, finite fixtures and bounded validation logic do not establish complete OpenAPI conformance or a formal generator-correctness theorem.

The separate [OpenAPI description evaluation](../../docs/OPENAPI_EVALUATION.md) continues to cover application-authored descriptions and finite route/consumer evidence. This schema-only generator does not replace that evaluation.
