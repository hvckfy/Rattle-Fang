# Fang UUID values

This optional Rattle-native module represents an exact 16-octet UUID in network
byte order as defined by [RFC 9562](https://www.rfc-editor.org/rfc/rfc9562.html).
It does not depend on Fang itself, a database driver, a clock, entropy, OpenSSL,
an external C/Rust library, or a request allocator. The module uses Rattle
at commit `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1; the
independently versioned module and its hosted verification are not a claim
about any previously published Fang archive.

## Use

From a Rattle/Bazel application at a compatible checkout, add the module to
`MODULE.bazel`, keeping the pinned Rattle override:

```starlark
bazel_dep(name = "fang_uuid", version = "0.1.0")
local_path_override(module_name = "fang_uuid", path = "path/to/Rattle-Fang/packages/fang-uuid")
```

Add `"@fang_uuid//:fang_uuid"` to the application's Rattle target dependencies.

```rust
#![dialect(Rust)]

use fang_uuid::{Uuid, Variant};

fn main() {
    let value = Uuid::parse_str("919108f7-52d1-4320-9bac-f847db4148a8").unwrap();
    assert_eq!(value.variant(), Variant::Rfc9562);
    assert_eq!(value.version(), Some(4));
    let bytes = value.into_bytes();
    let text = Uuid::from_bytes(bytes).format();
    assert_eq!(text, *b"919108f7-52d1-4320-9bac-f847db4148a8");
}
```

## Exact value and text contract

- `Uuid::from_bytes([u8; 16])` preserves every bit; `try_from_bytes(&[u8])`
  accepts exactly 16 octets. `as_bytes()` borrows the array and
  `into_bytes()` returns it. Bytes are in network order, not a platform
  GUID structure or a database-specific swapped byte order.
- `parse(&[u8])` and `parse_str(&str)` accept exactly 36 ASCII bytes:
  32 hexadecimal digits separated by hyphens at offsets 8, 13, 18 and 23
  (zero-based). Upper-case, lower-case and mixed-case hex are accepted;
  compact, braced, URN-prefixed, whitespace-bearing, non-ASCII and
  NUL-bearing forms are rejected, without trimming or dropping input.
- `parse_canonical(&[u8])` additionally rejects upper-case hex.
  `format()` returns exactly 36 lower-case ASCII bytes in the same form,
  without a terminator. Conversion from noncanonical hex spelling
  normalizes only letter case; no UUID bits, including variant/version
  bits, are rewritten.
- Opt in explicitly with `parse_compatible(&[u8])` or
  `parse_compatible_str(&str)` when accepting existing client values.
  This matches the spelling admission of upstream
  [uuid 1.26.1](https://github.com/uuid-rs/uuid/blob/9f927126c89892ddfed6cd2f92df16852f3f9aa6/src/parser.rs):
  exactly 32 compact hexadecimal bytes, 36 hyphenated bytes, 38 bytes
  with literal braces around the hyphenated form, or 45 bytes with the
  literal lowercase `urn:uuid:` prefix and the hyphenated form.
  Hex is case-tolerant in all forms. Braces and the prefix are exact;
  wrapped compact values, uppercase prefix, whitespace, NUL, non-ASCII,
  altered separators and extra bytes are not admitted. This is a separate
  spelling profile, not a widened default or a promise to reproduce the
  upstream library's diagnostic wording. Canonical output preserves the
  exact sixteen parsed octets.
- `Error::Length`, `Error::Syntax` and `Error::NonCanonical`
  are distinct and never carry input bytes. Length is checked before
  grammar (one of 32/36/38/45 for the opt-in profile, exactly 36 for the
  default); strict spelling is checked only after ordinary syntax.
- `variant()` reports the RFC 9562 bit classification of octet 8:
  high bit 0 (NCS), prefix 10 (RFC 9562), prefix 110 (Microsoft),
  or prefix 111 (reserved). All forms are representable.
- `version_nibble()` reports the high four bits of octet 6, regardless
  of variant. `version()` returns the nibble only for the RFC variant
  (including unknown/reserved nibble values), otherwise `None`.
  It does not certify that the UUID's other fields conform to any version.
  `is_nil()` and `is_max()` check the all-zero/all-one values.

The production codec uses fixed arrays and bounded arithmetic; it does not
allocate or copy an input of arbitrary length. Parsing never interprets
Unicode as ASCII digits. A syntactically valid UUID does not guarantee
uniqueness, secure unpredictability, chronological ordering, valid clock
fields, or application authorization.

## Verification and limits

The [native implementation](src/codec.rt) contains `#[total]` contracts
against independent [AnTT specifications](specs/Lib.antt): ASCII digit/pair
semantics, exact 8-4-4-4-12 grammar and decoded bytes, four exact
compatibility shapes and their decoded sixteen bytes, byte-slice length,
lower-case formatting and decode-after-encode roundtrip, and fixed
variant/version bit classification and bounds. The pinned [native and independent consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260614/job/159160142115) on exact
`b8a024c07695ab4126b80d8e02c712bf364098f0` accepted these production-linked obligations, built the
proof-enabled native library/test harness and independent consumer, observed the
independent consumer's RattleVerdict action, and checked that neither executable
had a nonempty verdict-axiom ledger under the native zero-axiom configuration.
The pinned native verdict need not emit a ledger. The public Rust-dialect wrappers and
strict-canonical mode are additionally exercised by native fixtures; no
separate theorem about every public wrapper, UUID generation, or canonical
spelling after an arbitrary parse is claimed.

The [path-filtered hosted workflow](../../.github/workflows/fang-uuid.yml)
requires a native proof-enabled library and test harness, exercises RFC
9562 Appendix A.3/A.6 examples, exact invalid forms and lengths, all 256
possible bytes at each of the 36 strict text positions and each position
of all four compatibility shapes (32 + 36 + 38 + 45), independent nibble
expectations, variant/version boundaries, and nil/max values. A separately
built consumer resolves only
`fang_uuid` and pinned Rattle. All seven native fixture groups passed, and
CI successfully compared its 256 independently constructed byte/text/variant/version
rows and 1,024 compatibility form conversions with the Python standard library UUID implementation
(test-only; no installation or runtime dependency). Upstream source
inspection fixes the acceptance grammar; Python's UUID parser is not an
admission oracle for exact prefix/wrapper rules. The independent [negative proof job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260614/job/159160142434) on the same head
rejected exactly 12 isolated planted defects at their named production
codec theorem: digit/pair decoding and encoding, fixed/compact/braced/URN/compatible
parsing, formatting, version nibble, and variant classification. A harmless
predicate reorder and the restored original both proved. No proof policy
or imported assumptions were added to make these checks pass.

The [candidate source-archive check](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260596/job/159160485150) independently reproduced the
archive and checksum file byte-for-byte, checked extracted documentation
and passed the archived root runtime and dependent consumer. It does not
replace the dedicated UUID proof evidence above. Published-asset comparison
and publication were skipped for this pull request; no package or Fang tag
was created by these checks. The [exact trusted API review](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501303092) reported
zero root API changes, and the [trusted lint review](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501303034) reported no
introduced definite findings or invalid inputs; the Rattle codec's unsupported
tuple-return syntax, pin/build and workflow review flags were separately
reviewed without adding suppressions.
The same exact candidate passed the other ordinary [baseline](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260652),
[exchange/consumer](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260637),
[documentation](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260597),
[documentation website](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260673) and
[API inventory precursor](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260591) workflows.
The [benchmark-policy workflow](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260588)
classified the optional change; benchmark workloads were skipped, so no performance result is claimed.

There is deliberately no UUIDv4/v7 generation, CSPRNG, crypto/FFI,
JSON/HTTP integration, database binding or automatic storage normalization
in this stage. Explicit v4 generation, typed JSON and driver integrations remain
open [#464 requirements](https://github.com/hvckfy/Rattle-Fang/issues/464);
explicit v7 layout and optional approved entropy are tracked separately in
[#470](https://github.com/hvckfy/Rattle-Fang/issues/470). They must preserve exact
values and use only already-approved entropy/transport providers. Do not treat
this value codec as a complete UUID ecosystem.
