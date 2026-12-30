# Fang Config (optional, 0.1.0 source candidate)

The first small reusable slice of [#465](https://github.com/hvckfy/Rattle-Fang/issues/465)
is a pure parser for a documented **flat TOML subset**. The caller supplies
complete UTF-8 bytes; the library itself reads no file or process
environment, starts no service and performs no I/O. It depends only on
the existing pinned Rattle standard library and is not a dependency of
Fang core. There is no new external library or FFI.

## Admitted syntax

One assignment per line, with optional spaces/tabs around the key,
equals sign and value. Empty lines and comments are admitted. A comment
starts with `#` outside a quoted string and lasts to the end of its
line. A final line need not have a newline. Line endings may be LF or
CRLF, not bare CR.

```toml
# ordinary synthetic settings
mode = "demo # 1"
enabled = true
count = 17
empty = ""
```

- A root key starts with one ASCII lowercase letter (a–z) followed
  by ASCII lowercase letters, decimal digits or underscores. It is
  case-sensitive, without normalization; quoted or dotted keys,
  tables/sections, hyphens and uppercase keys are intentionally outside
  this subset.
- A value is a single double-quoted UTF-8 string, exactly `true` or
  `false`, or a canonical nonnegative decimal integer in the signed
  i64 range. Empty text and zero are valid. A positive integer cannot
  start with zero; signs, digit separators, other bases, floats,
  dates, arrays and inline tables are not admitted.
- Strings cannot contain backslashes or ASCII controls (including
  tab and DEL). They have no escape processing or multiline syntax.
  Literal `#` and `=` inside a quoted string are text. Valid TOML
  escapes, single-quoted strings and multiline strings are unsupported,
  rather than silently reinterpreted. Comments and other text must
  still be valid UTF-8; a line cannot include bare CR, NUL or other
  ASCII controls except whitespace tabs outside strings.
- Every assignment key is unique; the parser refuses duplicate keys
  and all unsupported table/dotted-key forms. It never silently
  overrides, merges or returns partial configuration.

## Exact limits

| Resource | Inclusive bound |
| --- | ---: |
| Complete input, including whitespace and comments | 16,384 bytes |
| Root assignments | 64 |
| Key | 1–48 ASCII bytes |
| Quoted text | 1,024 UTF-8 bytes (empty allowed) |
| Integer | 0–9,223,372,036,854,775,807 |

Input size is checked before UTF-8 validation. After whole-document
UTF-8 admission, each line is checked and parsed in order; duplicate
keys are refused before admitting another entry. Errors are fixed
categories only: they contain no submitted key, value, offset or text.

The returned configuration owns a bounded vector of entries and borrows
key/text slices of the supplied input. No payload string copy or
normalization is needed. The limits bound logical input/entry work,
not allocator capacity or whole-process memory. This is not a secret
store or a claim about arbitrary TOML.

```rust
use fang_config::{parse, Value};

let config = parse(b"enabled=true\ncount=17").unwrap();
assert!(config.get("enabled") == Some(Value::Boolean(true)));
assert!(config.get("count") == Some(Value::Integer(17)));
```

## Explicit typed layer precedence

`fang_config::layers::merge(&[&low, &high])` takes complete, already
parsed configurations supplied by the caller in **lowest-to-highest**
precedence order. No source is discovered or read; names such as
defaults, file, environment and CLI are application decisions, not
implicit sources in this library.

- Zero through four layers are admitted. Each layer already satisfies
  the parser's 64-entry uniqueness and value limits, for at most 256
  input entries across four layers. The effective result has at most
  64 distinct keys.
- The first occurrence determines a key's output order. A value of the
  same scalar kind from a later layer replaces the earlier value in
  that slot. Absent keys do not replace anything. Empty text, `false`
  and zero are explicit values, not absence or deletion.
- Different scalar kinds for the same key refuse the complete merge,
  even if a later layer would have replaced the conflicting value.
  There is no coercion, schema validation or silent conflict handling.
  Duplicate assignments within an individual parsed layer are already
  refused by the parser; callers must preserve each parse error, not
  replace an invalid layer with an empty one.
- The result owns only a bounded vector of entries. Keys borrow the source bytes of the
  first occurrence of that particular key; values borrow the winning layer's bytes
  where applicable. Those backing bytes must stay alive, but the
  parsed layer containers need not. No strings are copied.

```rust
use fang_config::{parse, layers::merge, Value};

let low = parse(b"label=\"demo\"\ncount=17").unwrap();
let high = parse(b"label=\"\"").unwrap();
let combined = merge(&[&low, &high]).unwrap();
assert!(combined.get("label") == Some(Value::Text("")));
assert!(combined.get("count") == Some(Value::Integer(17)));
```

This precedence profile is intentionally strict and is not a full
TOML table merge or an application setting schema. The separate
production-called layer count predicate has a scalar comparison
contract, and the same effective entry cap predicate is reused.
Neither establishes a full proof of the overlay. Synthetic native
fixtures cover order, explicit empties, conflict and duplicate refusal,
exact layer/entry bounds and long borrowed values. The public consumer
also exercises the merge interface. Fresh ordinary hosted evidence
for this additive layer slice is required.

## Verification boundary

The production-called scalar cap predicates in `src/bounds.rt` have
explicit Rattle comparison contracts with the ordinary proof convention.
They do not prove the entire parser grammar, cursor implementation,
borrowed view, duplicate detection or compatibility with another TOML
implementation. The native tests cover synthetic typed values, exact
limits, malformed syntax, invalid UTF-8 and unsupported escapes/value
forms; the separate public consumer checks independent literal inputs
and expected values/refusals.

These are unexecuted source fixtures. The package uses the existing
pinned Rattle revision and Bazel version. A separate legitimate ordinary
hosted qualification must build the proof-enabled library, run the
native tests and build/run the consumer (no fallback); independent
oracle comparison and proof-mutation evidence remain future work.
No existing workflow or CI inventory is changed here. The documented
source candidate has no hosted verdict yet.

Tables, sections, dotted keys, richer scalar types, file/environment
sources, application defaults and schema-specific precedence remain open
in #465. No application-specific `server.toml`, actual Atuin setting or
deployment behavior is implemented by this slice.
