# Fang migration tool

`fang_migrate` is a standalone, optional Rattle tool. No part of it is built or executed by Fang applications by default. The first dialect is PostgreSQL. It accepts a bounded **additive DDL manifest**, not a directory of arbitrary SQL scripts or a general migration engine. The CLI currently requires explicit loopback trust for a controlled local database. Use the library with an existing authenticated driver session if you supply its transport. Neither variant stores credentials.

## Manifest

```text
fang-migrate-v1
1 create Books id i32
2 add Books title text
```

Files must be ASCII with LF, one space between tokens and a final newline. The header records the grammar version. Each line contains its consecutive, one-based ordinal, operation, table, column and column type. Limits are 64 KiB, 64 operations and 63 bytes per identifier. Identifiers start with an ASCII letter or underscore and may then contain digits. Each component is quoted separately and bound to the explicit `public` schema. The internal history table name is reserved. Valid types are `bool`, `i32`, `i64`, `text`, and `bytes`.

- `create` creates a table with the named nullable column. It does not infer a key, index, or column constraint.
- `add` appends one nullable column once. It does not overwrite or drop a column.
- No raw statements, data changes, destructive operations, nontransactional operations, automatic down migrations or other dialects. This is not a schema diff or a schema-drift detector.

## Run on a disposable test database

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:migrate
./bazel-bin/migrate plan --loopback-trust 15432 fang fang manifest.txt
./bazel-bin/migrate apply --loopback-trust 15432 fang fang manifest.txt
```

Run these commands from this package directory. The CLI has no implicit database or default apply mode. `plan` takes a read-only repeatable snapshot, checks history, and reports pending ordinals. It does not create metadata, apply DDL, or reserve the result. `apply` requires an idle driver session. In one transaction it acquires a nonblocking, database-scoped advisory lock, reads the committed ordered history, validates its entire prefix, runs pending DDL, and inserts records. A second cooperative writer gets `Busy`. Each record must be acknowledged as exactly one inserted row, so a trigger or rule that suppresses it rolls back the whole batch. `apply` returns the applied ordinals only after PostgreSQL acknowledges `COMMIT` exactly and reports an idle session. The tool does not read the inserted record back.

`plan` computes a digest only for the recorded migrations. `apply` also computes one for each pending migration.

### Recover from an error

The tool never retries a statement and never reconnects.

| Library error | Meaning | What to do |
| --- | --- | --- |
| `Drift` | The history is not a prefix of the manifest. | Restore the original manifest or investigate the history. |
| `Busy` | Another cooperative writer holds the lock. | Retry later. |
| `State` | The session was not idle or was already closed. Nothing was sent. | Finish your own transaction or open a new session. |
| `Backend` | An operation failed before `COMMIT` was sent, or `plan` could not finish. The batch is not committed. | Fix the cause, then plan again. If `transaction_status()` is `None`, open a new session first. |
| `CommitUnknown` | `apply` sent `COMMIT` but received no exact acknowledgement: the connection was lost, the reply was wrong or PostgreSQL returned an SQL error. | Discard the session, open a new one and plan. Pending ordinals show what the history lacks. Do not assume a commit or a rollback. |

Each history record and `COMMIT` wait up to 60 seconds, the driver's limit, instead of the session's default timeout. A shorter limit could turn a slow commit into an unknown outcome.

The tool reconstructs a digest for each row as PostgreSQL's native SHA-256 over `fang-migrate-v1\n<exact row>\n`, sent as a typed byte parameter. It compares all 32 bytes and the ordinal against the ordered prefix in `public.__fang_migrations`. Changing a historical row, truncating the supplied manifest or corrupting a stored digest is rejected. This checksum is not a signature: an actor able to rewrite both the manifest and trusted database history is out of scope. Use a dedicated migration role and restrict table ownership; the cooperative lock is not access control. A pre-existing or changed physical schema without matching managed history can still cause DDL to fail.

## Verification

The [production policy](src/policy.rt) specifies the exact accepted next ordinal and the identifier length bound. It is not a proof of transaction isolation, SQL semantics, SHA-256, full parsing, or the database. The [fixture](tests/postgres.rt) and [hosted workflow](../../.github/workflows/fang-migrate.yml) run against isolated, digest-pinned PostgreSQL 17.6 and test repeat apply, read-only plan, history drift, contention, real DDL rollback, a history trigger that suppresses the record and a deferred trigger that makes PostgreSQL refuse `COMMIT`; a separate database exercises the executable and independently compares its stored checksum. A [scripted peer](src/peer_tests.rt) delivers one byte at a time. It covers wrong, extra, malformed and truncated acknowledgements of the record and of `COMMIT`, checks that no statement follows a refused `COMMIT`, and counts the digest calls. No new digest library, database extension or Fang dependency is needed.

The [hosted job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51352334307/job/158650920201) passed at `f720688cb61404c10491d5217ab48535d9b3fdd3` with the tightened explicit read-committed writer isolation. The fixture starts from a repeatable-read session default.
