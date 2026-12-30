# Fixed Atuin SQLite SQLx migration adapter (optional, 0.1.0)

This independent optional package implements a narrow migration entry for
[Atuin v18.29.0](https://github.com/atuinsh/atuin/tree/d57805f70157da858c3d7fb6644315cc7720f1dc)
and the existing SQLx 0.9.1 SQLite default ledger. It is an unreleased
source candidate for [#385](https://github.com/hvckfy/Rattle-Fang/issues/385);
the fixed-stock hosted acceptance fixture has not yet run. It is not a
generic SQLx migrator, database initializer, application startup hook,
server backend or permission/authentication mechanism.

## Fixed entry and ownership

`apply_atuin_v18_29_0(connection, expected_prefix)` consumes a caller-owned,
freshly opened, trusted, dedicated `fang_sqlite::Connection` and an
explicit expected historical prefix from 0 to 9. The target is always
the final ninth stock migration. The existing default
`main._sqlx_migrations` ledger must be canonical. Zero means an existing
empty ledger, not an absent table or unknown database. The caller owns
database/path provenance, maintenance exclusion and lifecycle; every
normal return drops the dedicated connection. No connection or path
constructor, caller-supplied SQL, mutable source descriptor, target,
provider, directory resolver or alternate table is exposed.

The [stock inventory](stock-migration-inventory.json) pins nine exact
upstream files, 2,986 raw bytes, 15 contiguous one-statement spans, exact
whole-file and span SHA-384 values, and the original [MIT notice](LICENSE-ATUIN-MIGRATIONS). The
private [immutable source](src/stock.rt) preserves every byte including
whitespace and final newlines. Expected checksum constants were
independently computed with the standard-library SHA-384 implementation
from the exact source bytes. Before any database access, the adapter
calls the actual `fang_sha384` provider through the existing
`fang_sqlx_profile::verify_manifest` over all sources and spans. No
normalization, substitute hash, dummy provider, arbitrary source
admission or transaction opt-out is supported. The actual merged
[#688](https://github.com/hvckfy/Rattle-Fang/pull/688) selected-provider
[run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52510027528)
on `bf95cfad2f361e230abd23bdfcde663de5abb4ac` reports successful native
build and known-answer/shim test steps in both modes. This is separate
provider evidence, not migration verification.

## Ledger and transaction behavior

The private [catalog comparison](src/catalog.rt) reads fixed
`main.sqlite_schema` metadata and refuses temp objects, an absent, view-backed or
noncanonical ledger or additional metadata. It admits exactly the fixed
SQLx six-column table declaration token sequence, allowing ASCII
whitespace/case and the original optional IF NOT EXISTS/semicolon only,
not arbitrary constraints, comments, quoted identifiers or extra tokens.
This is a fixed lexical comparison, not a general SQL parser, and it
never executes stored catalog SQL. The table must have the
single intrinsic PK autoindex with NULL SQL, matching the
[documented SQLite internal naming](https://www.sqlite.org/schematab.html)
for the stock BIGINT primary key, not an INTEGER PRIMARY KEY rowid alias.
The actual stock-owned fixture must independently observe the raw catalog
rows and exact stored CREATE text; no result is claimed until it does.
This is a fixed shape check, not a general database or application
schema validator, trusted file opener, or authorization boundary.

The adapter reads at most ten ordered existing ledger rows, requires
the actual typed version/description/success/checksum/timing fields, and
reuses `check_prefix` to validate the exact clean history. Refuse dirty,
unknown, nonprefix, wrong-description/digest, invalid timing/shape or
unexpected starting prefix. This is narrower than SQLx's default
missing-intermediate migration behavior. A complete prefix is a checked
no-op, not historical replay.

One existing SQLite transaction (`BEGIN IMMEDIATE`) revalidates the
ledger before each pending file. The adapter executes the exact
immutable slices, inserts one full-file successful history row with
its verified whole-source digest in that same transaction, re-observes
the next prefix and commits explicitly. A successful COMMIT alone
advances the reported confirmed prefix. Precommit failures explicitly
roll back; failed rollback is reported separately. An acknowledgement
failure during COMMIT has `CommitUnconfirmed` and only the last
previously confirmed prefix. Do not retry on that connection or assume
rollback; separately observe actual state on a new authorized attempt.
The fixed `Statement` problem reports the zero-based span ordinal and
the driver's fixed error, never SQL or values. Ordinary errors stay
categorized. A panic or process failure is not a normal return or a
guaranteed destructor/confirmation.

SQLx initializes new history timing to -1 then ordinarily records
elapsed nanoseconds after commit. This bounded native slice deliberately
retains -1 (a stock-accepted timing sentinel); it does not fabricate a
duration, rewrite historical timing or claim timing-update parity.
The stock SQLite migration lock/unlock are no-ops; Fang's BEGIN IMMEDIATE
is a stronger writer reservation per file, not a lock across the entire
multi-file run. Caller maintenance exclusion remains necessary.

## Verification scope

Build with the same pinned Rattle revision
`3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and existing
foreign-image toolchain/provider settings as the SQLite and SHA-384
packages. The conditional test and fixture targets name exactly the ten
existing SQLite imports plus the one existing SHA-384 import and use
fallback disabled.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:fang_sqlx_sqlite //:fixed_stock_fixture
bazel test --override_module="rattle=$RATTLE_WORKSPACE" //:fixed_stock_test
```

The [ordinary acceptance caller](fixtures/run-pair.py) needs the actual
built native fixture and the locked [stock reference](fixtures/reference.rs)
compiled in the exact pinned Atuin Cargo workspace with its existing
SQLx/Tokio/UUID features and Rust/Cargo 1.98.0. The [ordinary hosted workflow](../../.github/workflows/fang-sqlx-sqlite.yml)
selects relevant pull requests and pushes to the default branch. It
uses the pinned isolated provider and the same locked stock Cargo setup
in one job, with separate private runner-owned database directories and
bounded receipts. No new Cargo dependency, production binary, explicit
user database path, protected check or migration authority operation.

* Original SQLx `Migrator.run_to(0)` creates its actual empty default
  ledger and observes the raw table/index catalog rows and native
  migration source checksum metadata. Native applies all nine stock
  files to that owned stock-prepared file; actual original SQLx applies
  all nine separately. Both must produce exact ordered source/digest
  identities and the same observed ledger catalog, and the stock
  migrator must validate the native result without replay.
* Genuine stock `run_to(20260827000000)` prepares prefix 8. The only
  synthetic ordinary data are two fixture store rows and the inert
  referential parent marker required to distinguish retention from
  orphan cleanup. No real account/login/token/session operation or user
  data. Native and stock apply the final fixed historical purge in
  separate owned files. Within each file, all six fields of the first
  eight ledger rows (including actual installed_on and execution_time)
  remain exactly equal before and after, the complete retained ordinary
  row remains equal, and the orphan row is removed. Native verified
  complete-prefix no-op and subsequent original SQLx no-op must leave
  every existing field unchanged. Independent clocks are not compared.
* A stock-prepared empty ledger with an ordinary unrelated index name
  conflict makes the second verified span fail in native. Its fixed
  ordinal identifies that refusal after the first span acknowledged;
  reopen must observe no committed store table or history row, and the
  original fixture conflict remains. This reopened unchanged-state assertion
  covers only that actual precommit failure; it is not evidence for every
  error, an unconfirmed COMMIT or a failed rollback. Unit tests cover actual
  manifest digests and ordinary catalog/temp, prefix and dirty/checksum refusals.
  Existing native driver tests and the prior Fang-Atuin selected-record
  fixture remain independent.

The runner requires exact source and span digests, actual stock resolver
checksums, exact ordinary metadata/retained/orphan receipts, process
exit status and owned cleanup. A successful review/build alone does not
establish actual provider, catalog, rollback, migration or stock parity.
No fresh native/stock verification is claimed for this candidate.

## Limits

Only the nine fixed small, transactional Atuin SQLite migration files are
in scope. The existing SQLite public execute/query, anonymous bind,
single statement, materialization, connection and transaction bounds
remain unchanged. In particular its per-statement VM budget can refuse
a large real orphan purge; do not rewrite/split the migration or bypass
the budget. No actual large or live user database, disk quota, downtime,
concurrency, WAL/open-mode equality, total deadline, general database
schema integrity, FFI/provider/SQLite correctness theorem, arbitrary
SQLx history/dialect, MySQL or PostgreSQL parity, deployment, benchmark
or Stage 4/5 completion claim is made. #385 remains open.
