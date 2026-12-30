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
sources and merge/default precedence remain open in #465. No
application-specific `server.toml`, actual Atuin setting or deployment
behavior is implemented by this slice.
