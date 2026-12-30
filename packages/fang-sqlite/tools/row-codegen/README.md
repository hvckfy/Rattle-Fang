# Generate SQLite result-row models

Use this optional, offline Rattle development tool to turn one ordered result-column snapshot into a typed struct with a positional decoder. The generator needs Fang's existing bounded JSON parser, not SQLite. Generated code needs the existing optional `fang_sqlite` driver, not the generator. Neither changes Fang core or the SQL statement you run.

## Describe the expected result

```json
["fang.sqlite.row.v1", "Note", [
  ["id", "integer", false],
  ["body", "text", true]
]]
```

The version and the two tuple widths are exact. Each column tuple declares an output name, an SQLite **storage class** and a boolean meaning “allows SQL NULL.” Declare projected columns in the same order as the application's explicit SELECT list. There is no table name, SQL text, parameter, path or URL in this format. JSON objects, extra elements, duplicate column names and unsupported types are refused.

Build the tool in this directory with the project's pinned Rattle toolchain. Pass one complete UTF-8 snapshot on stdin and read source from stdout. Write to a temporary output if an existing file must survive a refusal.

```sh
bazel build //:fang_sqlite_row_codegen
bazel-bin/fang_sqlite_row_codegen < note.json > note.rt.tmp && mv note.rt.tmp note.rt
```

The example produces `Snapshot_Note<'a>::decode(&'a [Value])`. For each row from `Connection::query` or `Transaction::query`, call `Snapshot_Note::decode(&cells)?` and use `f_id: i64` and `f_body: Option<&str>`. These prefixes make keywords valid as input names. Field order is significant; JSON whitespace and equivalent string escape spellings are not.

| Storage class | Required field | Nullable field |
| --- | --- | --- |
| `integer` | `i64` | `Option<i64>` |
| `real` | `f64` | `Option<f64>` |
| `text` | `&'a str` | `Option<&'a str>` |
| `blob` | `&'a [u8]` | `Option<&'a [u8]>` |

The decoder checks exact width with [`Row::new`](../../README.md#decode-a-typed-result-row), then calls the matching public accessor for each position. It returns the driver's first `RowError` without partially publishing a model. There is no numeric, text or NULL coercion. Empty text and blobs are present values. A text or blob borrows the materialized row, with no second payload copy; a model of only integers and reals does not borrow it.

## Limits and evidence

- One model; 1–64 columns. Model and column identifiers are 1–48 decoded ASCII bytes, start with a letter or underscore, then use letters, digits or underscores. Names are case-sensitive. They name Rattle fields, not database identifiers.
- Input and rendered source are each limited to 16,384 bytes. The JSON parser also bounds values at 8,192 and container depth at 32. The tool emits no source for rejected input. A stdout I/O error can interrupt delivery after validation.
- The [mixed snapshot](../../tests/snapshot/entry.json) and [scalar snapshot](../../tests/snapshot/count.json) have independently authored expected sources and a [native consumer](../../tests/snapshot/consumer.rt). The [existing SQLite CI job](../../../../.github/workflows/sqlite.yml) compares bytes, checks boundary/refusal cases, then compiles the emitted files and runs that consumer. The comparison runs no SQL or live schema introspection; the compiled consumer links the driver's existing conditional SQLite boundary.
- The snapshot describes a projection; it is **not** evidence that the underlying database or SQL produces it. Row cells do not carry column names or a schema revision, so two same-class columns exchanged in a SELECT cannot be detected, nor can the shape of an empty result. [#389](https://github.com/hvckfy/Rattle-Fang/issues/389) remains open for independently checking SQL and migrations against a schema. This development tool does not verify queries, generate bindings for parameters or run migrations.
