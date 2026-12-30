# Fang PostgreSQL session operations (A2 candidate)

An independently optional, versioned PostgreSQL 17.6 session operation face
for [#386](https://github.com/hvckfy/Rattle-Fang/issues/386). It uses the
existing secure PostgreSQL driver, typed digest projection and lifecycle
policy. The A1 catalogue-only package is unchanged. An A1 historical
observation cannot authorize any A2 operation.

**Source candidate, not passed hosted CI or production-ready.** This package
must not be merged or offered for serving until the exact dedicated
[acceptance gates](ci/ACCEPTANCE.md) have executed and been independently
reviewed. This is not a migration from A1, a session issuer, a password
verifier, a principal, HTTP authentication/authorization or an admin API.

## Boundaries

- Fixed schema `fang_session_store_a2`, version 2. A nonsecret singleton
  marker binds installation, active token profile/key label and configuration
  generation. Positive signed numeric tenant/account IDs and UTC seconds
  are unchanged from the typed projection. A2 provisioned rows are not
  proof of issuance. Only a trusted operator may provision them.
- Independent role credentials and their **own** bounded lazy secure pools.
  The lookup role has exact selected marker/account/session column SELECT
  and account floor UPDATE; the revoke role additionally UPDATE(revoked).
  No INSERT, DELETE, counter/refund, verifier/epoch write, CREATE or TEMP.
  The owner account is never loaded into the runtime adapter.
- The deployment supplies a fixed trusted tenant, exact primary database,
  expected certificate identity/CA, owner/lookup/revoke role names,
  installation and generation. Each operation independently checks actual
  TLS/SCRAM/PG17.6 identity, exact role/schema/ACL catalogue and marker.
  A configured lazy pool is not an admission receipt.
- One immutable owned typed API or legacy-CLI key. Configuration supplies
  a stable high-entropy secret via the existing `TokenKey` or
  `LegacyCliTokenKey` owner; the positive key ID is a nonsecret label,
  not proof of actual key equality. Never disclose or log raw keys, bearers or digests
  outside their typed ownership boundary and the required durable digest
  rows. Only the typed digest may be stored in PostgreSQL; raw bearers
  and keys never belong in the durable row or CI artifact. The caller parses a canonical typed bearer using the
  existing token package; A2 derives its own full typed HMAC selector. No
  profile or key fallback, no caller-supplied digest/row/clock.
- The `LookupAuthority` supports only exact lookup observation.
  `RevokeAuthority` supports only idempotent matched self-revocation.
  Neither accepts arbitrary SQL or caller-provided driver objects. A lookup
  receipt is a historical observation, **not** a reusable authorization.
  A real protected operation must revalidate at its action boundary or be
  performed under the same authoritative lock/transaction (future work).
  No operation grants account-wide or administrator revocation.

## Actual sequence

1. An exclusive concrete secure lease under one bounded monotonic timeout,
   exact current/session role/database/primary/TLS identity, no residue.
2. Actual READ COMMITTED, READ WRITE transaction, fixed local pg_catalog
   search path and row_security=off, independently checked live settings.
3. Exactly one nonblocking transaction-shared advisory lock on the A1
   installation maintenance key. Verify exact A2 catalogue, role ACLs and
   active marker; no A1 permission or single-instance role census reused.
4. Fixed tenant-scoped preliminary digest hint; it conveys no permission.
   Lock exact positive account row `FOR UPDATE NOWAIT`, then final full
   typed projection re-read under that account lock. A detached, missing,
   malformed or mismatched final row refuses without any floor update.
5. Actual trusted realtime seconds under the account lock, signed
   nonregression and exact same-account floor CAS `UPDATE 1`. Re-sample
   once more as late as meaningful before terminal outcome. Matched
   expired/revoked/old-epoch lookup denial still commits the valid floor.
   Clock failure or regression refuses. Revocation of the exact matched
   bearer is an idempotent scoped `UPDATE revoked=TRUE`, also exactly
   `UPDATE 1`; never delete, refund or advance epoch.
6. Only the exact actual COMMIT tag/Idle allows a matched positive
   observation or revoke success. Known synchronized failure rolls back
   under the remaining budget. Unknown COMMIT, timeout, cancellation,
   transport or acknowledgement uncertainty never reports success or
   retries, even if a real mutation committed before response loss.
   Unreleased lease Drop closes the transport then retires the held slot;
   no reuse or second cleanup deadline. Missing hint/final rolls back.

## Mandatory operational assumption

This is an adapter-supported protocol, not DB-enforced row-level security
against someone directly holding a service password. Every supported
operation uses these predicates; all writers must share the same account
locking protocol. Future count-changing writers acquire store singleton,
then account, then session. This package never acquires the global
retained-count lock and never mutates retained counts.

Before any schema, ACL, role/credential, active key or generation change,
the operator must stop admission fleet-wide, drain actual role backends
and leases, then hold the same-key **exclusive** advisory maintenance lock.
Re-admit the exact new profile and restart with matched immutable key
configuration. The lock is cooperative, not protection against a
noncooperating superuser, alternate DB/primary, split brain or failover.
A local mutex or old A1 observation does not substitute. Role passwords
must be distinct, exclusive to their purpose/owner, never handed to an
untrusted SQL client. Uncertain commit/connection loss never authorizes
replay or physical cleanup. Admin revocation, key rotation, issuance,
credential revision/epoch changes and cleanup require later separate
authority review. Aggregate retention charges do not fall on revoke.

The optional CI schema and bounded private fixture are **disposable
examples, not migrations or deployment instructions**. Never run these
with a user's database or credentials. All hosted verification uses the
existing approved isolated and system OpenSSL modes. No new FFI or
mandatory root Fang dependency, no runtime benchmark or general
SQL/clock/kernel/cryptography correctness claim.

## Proof scope

The production-linked local scalar contracts and finite negatives check
bounded identifiers, exact cardinality, positive signed/unsigned domains,
role/tenant/account comparisons and monotonic clock-floor admission.
Existing typed projection and driver command checks compose at the
actual concrete secure lease. The actual PostgreSQL transcript and
independent fixtures must establish transaction, SQL, privilege, role,
clock, lock and response semantics separately. They do not prove
everything about PostgreSQL or the deployed operating system.
