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

Run these commands from this package directory. The CLI has no implicit database or default apply mode. `plan` takes a read-only repeatable snapshot, checks history, and reports pending ordinals. It does not create metadata, apply DDL, or reserve the result. `apply` requires an idle driver session. In one transaction it acquires a nonblocking, database-scoped advisory lock, reads the committed ordered history, validates its entire prefix, runs pending DDL, and inserts records. A second cooperative writer gets `Busy`. Each statement must keep the transaction open. Each command must also return its exact completion tag. Typed reads are checked for the transaction state and the row shape, not for the `SELECT` completion tag. Each record must be acknowledged as exactly one inserted row, so a trigger or rule that suppresses it fails the batch. `apply` returns the applied ordinals only after PostgreSQL acknowledges `COMMIT` exactly and reports an idle session. The tool does not read the inserted record back. Every operation uses the session's configured timeout.

### Recover from an error

The tool never retries a statement and never reconnects. An error alone does not prove a rollback. Check the session:

| `transaction_status()` after an error | Meaning | What to do |
| --- | --- | --- |
| `Some(Idle)` | PostgreSQL acknowledged `ROLLBACK` exactly. Nothing from this call is applied. | Fix the cause and plan again. |
| `None` | The session has no transport and sends nothing more to PostgreSQL. The tool closed it because the transport failed, a reply was malformed or unexpected, or `COMMIT` or `ROLLBACK` had no exact acknowledgement. The outcome is **unconfirmed**, even when PostgreSQL answered `COMMIT` with an SQL error. | Open a new session to the same database and plan. Pending ordinals are missing from the history. Do not assume a commit or a rollback. |

`Error::State` is the exception: the session was not idle or was already closed, so the call sent nothing and left the session unchanged. `Drift` and `Busy` always follow an exact rollback. Any other failure is `Backend`, which does not say which of the two cases applies. The CLI ends its session after any error, so treat its outcome as unconfirmed and run `plan`.

The tool reconstructs a digest for each row as PostgreSQL's native SHA-256 over `fang-migrate-v1\n<exact row>\n`, sent as a typed byte parameter. It compares all 32 bytes and the ordinal against the ordered prefix in `public.__fang_migrations`. Changing a historical row, truncating the supplied manifest or corrupting a stored digest is rejected. This checksum is not a signature: an actor able to rewrite both the manifest and trusted database history is out of scope. Use a dedicated migration role and restrict table ownership; the cooperative lock is not access control. A pre-existing or changed physical schema without matching managed history can still cause DDL to fail.

## Verification

The [production policy](src/policy.rt) specifies the exact accepted next ordinal and the identifier length bound. It is not a proof of transaction isolation, SQL semantics, SHA-256, full parsing, or the database. The [fixture](tests/postgres.rt) and [hosted workflow](../../.github/workflows/fang-migrate.yml) run against isolated, digest-pinned PostgreSQL 17.6 and test repeat apply, read-only plan, history drift, contention, real DDL rollback, a history trigger that suppresses the record, a deferred trigger that makes PostgreSQL refuse `COMMIT` and a lost `COMMIT` acknowledgement; a separate database exercises the executable and independently compares its stored checksum. A [scripted peer](src/peer_tests.rt) delivers one byte at a time. It covers wrong, extra, malformed and truncated acknowledgements, statements that leave the transaction and the configured timeout, and checks that nothing is sent on a closed session. No new digest library, database extension or Fang dependency is needed.

The [hosted job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51352334307/job/158650920201) passed at `f720688cb61404c10491d5217ab48535d9b3fdd3` with the tightened explicit read-committed writer isolation. The fixture starts from a repeatable-read session default.
