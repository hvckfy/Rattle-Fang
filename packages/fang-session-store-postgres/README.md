# Protected session-store PostgreSQL A1 observation

**Fresh source-only candidate for #386; not released, compiled, tested or
an authoritative session store.** It is deliberately separated from the
generic #541 digest/projection package and does not change that package,
its source/evidence roster, or the default Fang runtime. The optional
module uses the existing concrete secure PostgreSQL driver and counted
command interface, with no new FFI or transport implementation.

## Fixed read-only face

The explicit A1 profile is a dedicated generic catalogue shape:
`fang_session_store_a1.store_meta` (nonsecret singleton, version and
installation marker plus retained total), `account_scope` (positive
tenant/account IDs and signed epoch/revision/floor/retained counts) and
`session_digest` (the ten exact typed #541 projection fields). The unique
selector index is profile/key/digest, with one account+expiry cleanup
index and a tenant/account FK to the immutable account scope, RESTRICT
on update/delete. There is no FK to mutable credential epoch, automatic
refund, generated raw token, or credential verifier data. The fixed
catalogue check covers exact columns/OIDs, PK/indices, CHECKs, FK/triggers,
table/namespace storage shape, exact owner and role membership/settings,
and the exact A1 ACL. It reads only the nonsecret marker, not counts,
session rows, tokens, verifier or digest bytes. Shape is not consistency
of actual durable counters, verified credential, lifecycle, clock or
authorization. The catalogue expressions require independent actual
PostgreSQL 17.6 evidence before admission in any deployment.

The database/schema owner and separate service role must be dedicated
login roles with no membership edges, inheritance, super/role/database
creation, replication or bypass-RLS. Nonowner database permission is
exactly service CONNECT; schema exactly service USAGE; only three
explicit service SELECT columns on the nonsecret marker. No other
protected table/column grants, service CREATE/TEMP or unexpected
non-system schema access (no name-pattern or temporary-schema exceptions), grant options or relevant role/default ACL
settings. There is no DML service permission and no provisioning API.
The legacy or another DML-enabled future ACL face must not reuse this
observation. The operator owns trusted PostgreSQL server/superuser,
correct TLS authority and maintenance exclusion.

## Concrete historical observation

`AuthorityConfig::new` takes one explicit endpoint, TLS identity/CA,
database, two distinct named roles with distinct credentials and a
positive installation marker. It creates the actual existing secure
configs, not caller-provided sessions or connection factories. The
read-only inspection uses a single bounded monotonic budget and
cooperative cancellation: own 1-slot secure pool and exclusive lease,
TLS+SCRAM established by existing driver, actual identity/PG17.6/UTF8/
primary/TLS/no temporary schema/no prior advisory lock and exact observed owner/service role-session census, one fixed
nonblocking scoped advisory lock (0x46414e4753534131), READ ONLY REPEATABLE
READ with exact observed settings and locally fixed search path, exact
catalogue+marker typed result. Known positive lock requires acknowledged
rollback and explicit unlock; any failed/uncertain step denies and
retires the unreleased lease (socket closes), never retries, reconnects,
releases into another caller's pool, writes or replies as authorized.
Cleanup ignores cooperative cancellation but respects the original
deadline. The owner lease/pool is retired before distinct actual service
pool creation; service must independently observe zero owner and exactly one service session before the lock (any residual or unexpected actor refuses, no retry), then repeats the same exact independent read-only
catalogue face and marker, compares observed catalogue IDs, then also
rolls back/unlocks/retires. No raw pool, Lease, SQL, credentials, IDs or
persistent authority escape.

The caller must hold independent external maintenance exclusion across
both observations and the gap. This cooperative session advisory lock is
not proof that other operators honor maintenance. A stable endpoint and
marker/IDs are observations, not proof against server replacement,
split-brain or malicious superuser. The returned noncopyable
`CatalogObservation` is historical only and may become stale
immediately. It cannot confer write/serving permission, bind a token or
be cached as a future authorization. Stage B must revalidate actual data,
scope and authority with a distinct reviewed operation-specific ACL and
concrete backend owner; full #386 remains open.

## Evidence still required

Five production-called scalar contracts cover identifier width, one row,
positive OID, signed positive installation and observed OID equality.
Five native test functions exercise exact result shapes, catalogue stamp
comparisons, marker rejection, invalid config and cooperative budget
bounds. The planned 10 dual-owner mutants plus 2 equivalent rewrites
are listed with exact source hashes. The dedicated GitHub-hosted CI source now pins the exact reviewed
dependency roster and both OpenSSL providers, with actual proof/native
publication, 10 dual-owner mutants, 2 equivalent and restored positives,
and an exact private-field compiler refusal. The isolated PG17.6 fixture
uses one digest-pinned disposable container on loopback only, private
synthetic credentials, a separately authenticated local Unix observer,
fixed reversible ACL/catalogue/protocol controls and actual backend
retirement witnesses. It does not modify production runtime or expose
a serving capability. All of these remain source-only, unexecuted and
subject to independent review plus actual hosted acceptance before merge
or deployment. See [CI acceptance](ci/ACCEPTANCE.md).
No benchmark, local test, new external dependency or FFI, live database effect,
or claim that #386 is complete.
