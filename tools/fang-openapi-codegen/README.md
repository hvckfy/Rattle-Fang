# Fang OpenAPI generator

Generate native Rattle model declarations from a bounded [OpenAPI 3.2.0](https://spec.openapis.org/oas/v3.2.0.html) JSON profile. Opt in separately to generate request and response declarations for one to eight literal GET operations. Neither mode generates a handler, HTTP exchange, instance validator or JSON codec. Fang itself does not depend on the tool. [#383](https://github.com/hvckfy/Rattle-Fang/issues/383) tracks broader generation.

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

It emits `Model_Item` with `pub f_id: i64`. Every schema/property identifier gets a fixed `Model_`/`f_` prefix, retaining case and original ASCII identifier spelling. Top-level models and their fields are emitted in ascending ASCII byte order, independently of object member order. In the default mode, no paths, timestamps or descriptions enter the source.

## Supported schema profile

- The root contains exactly `openapi`, `info`, `paths` and `components`. Only version `3.2.0` is accepted. `info` contains its nonempty `title` and `version`; `components` contains only a nonempty `schemas` map. By default `paths` must be empty. Only `--literal-get` admits the operation profile below. In either mode, unsupported members at every level are refused rather than ignored.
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
| Literal GET paths | 1–8 in `--literal-get` mode, 0 otherwise |
| Literal GET path length | 64 bytes |
| Nested array constructors per property | 4 |
| Named model reference depth, including its root | 8 |
| Conservative expanded model weight | 256 |

The expansion weight starts at one per model, adds one per field and array constructor, and adds the referenced model's weight for each occurrence, including optional and array-contained references. This bounds the accepted schema graph conservatively, not an allocator's memory use. Generated `String` and `Vec` values remain caller-owned; the tool limits schema generation, not application object sizes. There is no full schema or instance validation guarantee.

## Declare one literal GET

Run `bazel-bin/fang_openapi_codegen --literal-get < example/literal-get.json` to see the [fixed GET example](example/literal-get.json). Its [expected declarations](example/literal-get.expected.rt.txt) are separate from the model-only example.

Pass `--literal-get` instead of changing the behavior of an existing model-only invocation. Supply the same component model grammar and one to eight entries under `paths`. For example, an operation with `operationId: CurrentItem`, path `/items/current` and a JSON response referencing `#/components/schemas/Item` generates:

| Declaration | Meaning |
| --- | --- |
| `GetRequest_CurrentItem::METHOD` and `::PATH` | `"GET"` and the origin-relative `"/items/current"`. No host or credentials. |
| `GetResponse_CurrentItem { body }` | The application owns the `Model_Item` value; a different model is not interchangeable. |
| `GetResponse_CurrentItem::STATUS` and `::MEDIA_TYPE` | `200u16` and `"application/json"`. No bytes are encoded or decoded. |

The operation path is `/` or slash-separated nonempty segments made of ASCII letters, digits, hyphens and underscores; the entire path, including slashes, is at most 64 bytes. Templated segments, query strings, escaped path bytes and trailing or repeated slashes (except the single root slash) are not supported. The operation ID is a literal ASCII model-style identifier, unique across the document. The generated `GetRequest_` and `GetResponse_` prefixes keep these types distinct from each other and from `Model_` types, so an operation ID may match a model name. IDs and paths are case-sensitive; they are not normalized. Duplicate path keys are refused.

Each path contains only `get`, with exactly `operationId` and `responses`. The sole response is `"200"`, with a nonempty description of at most 256 decoded UTF-8 bytes and `content`. The media type must be exactly `application/json`, containing only `schema`; this must be a sole local `$ref` to an accepted, declared component object. Description text is not emitted. Other methods or statuses, headers, parameters, security, servers, request bodies, response alternatives and media annotations are refused. Empty paths in this mode and nonempty paths in default mode are errors. All admitted operations, including their response references, are checked before any source is returned.

Use the declarations to connect application-owned code. For example, an application that *already* uses the [optional outbound client](../../packages/fang-http-client/README.md) can pass `Method::Get` and `GetRequest_CurrentItem::PATH.as_bytes()` to its fallible `Request::new` constructor. No origin, socket, routing, serialization or network execution is supplied by the generator. The tool does not verify that a peer actually returned the declared status, media type or body.

### Multiple literal GET operations

The [multi-operation example](example/literal-multi-get.json) and its [expected source](example/literal-multi-get.expected.rt.txt) demonstrate separate declarations for four paths in one input.

Paths are emitted in ascending ASCII byte order, with a shorter prefix before a longer path. All models still appear before the operation declarations. Each path gets its own request/response declaration pair, named with its operation ID. Distinct operations may refer to the same component. One blank line separates the pairs; documents with a single operation and default-mode documents generate the same bytes as before.

This does not extend the HTTP method, request schema, response status or media-type profiles. It is not a dispatcher and assigns no authority or precedence to any route. The generated metadata is application-owned data.

## Verification

The [targeted workflow](../../.github/workflows/fang-openapi-codegen.yml) builds the native generator with the pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1, then runs the independent test-only [Python fixture](example/oracle.py). It compares exact source bytes against the authored example twice and under reordered object members, exercises refusal and finite resource boundaries, and builds and executes a separate Rattle consumer from the actual generated source. Python is not a generator dependency. No application or network input is used; generated declarations from the finite fixtures are compiled only in the verification job.

The [model-only run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52568723332) at `bcd6e8a` and the [single-operation run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52576052267/job/162680390017) at `27464d4` passed the generator build, deterministic and refusal fixtures, and generated consumer checks. These are historical results for the earlier profiles, not for the multi-operation extension; exact hosted verification of the latter is pending. Proof-enabled builds and finite fixtures do not establish complete OpenAPI conformance or a formal generator-correctness theorem.

The separate [OpenAPI description evaluation](../../docs/OPENAPI_EVALUATION.md) continues to cover application-authored descriptions and finite route/consumer evidence. This generator does not replace that evaluation.
