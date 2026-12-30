# Required hosted acceptance for generic #386 A2 operation authority

This is a finite **plan, not executed evidence**. Source candidate includes
native tests, proof controls manifest, negative construction fixture,
fixed disposable schema and bounded loopback consumer. The dedicated CI graph/DB runner source is supplied for independent
review; actual both-provider artifacts remain required before merge. Do not claim A2 ready from A1 or generic
CI. Never relax a predicate merely to obtain a green gate.

## Source, proof, native and conditional publication

* Exact candidate/base/tree, pinned Rattle 3237c1496, Bazel 9.3.1,
  reviewed dependency subtree roster and root nightly channel required.
  Both isolated/system existing OpenSSL provider modes. Separate package
  only; no A1 source/gates weakened. No fallback or extra FFI.
* Exact own library source/production and test theorem owners, actual
  action graph artifact IDs/source/argv/role and proof paths, concrete
  dependency closure (fang-session-store, fang-api-auth, fang-crypto,
  fang-postgres, fang-postgres-secure, TLS and provider), complete
  native runner/test-list/configured publication/ELF/ledger binding.
  Existing ten TLS FFI axioms only. Require actual `--no-fallback` and
  exact conditional image/verdict/publish roles, no independent unchecked
  binary or graph substitute. In isolated mode exact provider archive
  identity, no dynamic OpenSSL and existing symbol-scope checks; system
  mode expected libssl/libcrypto pair. Use exact reviewed A1/typed
  projection helper source rather than weakening them.
* Seven exact native tests from `src/tests.rt` (admission, marker, hint,
  account, typed profile/pre-check cancellation, scalar/budget and final typed projection).
  Actual native execution on both providers; uncached test, exact terminal
  grammar, no error/extra tests, full generated test-list alias/runfiles
  and exact published binary. Finite graph and result corruption controls.
* Seven production scalar functions. Fourteen exact one-body negative
  variants in the sealed manifest, both actual named production/test
  theorem owners must reject with the exact source line/function/tactic
  grammar and terminal state; no arbitrary compiler failure accepted.
  Two exact equivalent variants with actual native tests and restored
  baseline native execution, proof and all publications/ledgers exact.
* External negative `negative_forge_lookup` cannot construct private
  `LookupObservation` field. Source-derived exact expected hidden-field
  renderer plus actual compiler status/diagnostic/footer/span, reject
  near-miss shapes; repair with a supplied already-made observation,
  build actual repaired source and restore exact input. No missing or
  unrelated build failure counts as refusal.

## Disposable PostgreSQL CI

Use separately digest-pinned PostgreSQL 17.6 bookworm disposable container,
exact loopback **127.0.0.1:15435 -> 5432/tcp**, same container ID, TLS/SCRAM,
private synthetic credentials+CA, independent trusted local Unix admin
and owner. Exact pinned image/runner/tools from A1; no new dependencies.
The bounded native consumer uses only fixed test cases and --disposable-ci.
The CI runner must independently ensure the exact disposable container,
loopback binding, source/consumer SHA, no external DB or user credentials,
private regular bounded inputs and exact cleanup, before executing it.
Never mount a customer database or publish raw secrets/query parameters.

* Owner fixture uses schema.sql only in the disposable DB. Check exact
  23 column/23 CHECK expressions, three PK, one FK RESTRICT, four index,
  four internal trigger and exact namespace/role identities. Both distinct
  role credentials and exact 45 selected column ACL entries
  (22 lookup, 23 revoke); independently verify no table-level extra grants
  and exact actual role/database/schema access, no CREATE/TEMP, no outside
  custom schema privileges. No runtime owner password or schema SQL.
* Seed synthetic digest rows using independent actual HMAC (Python standard
  library hmac/hashlib over exact domain plus token bytes) **outside the
  native consumer**. API profile prefix fat1_ and A/C/D/Z repeated 32
  bytes (Z missing), key 0x5a repeated 32; canonical CLI B repeated 32 and
  key 0x6a repeated 32. Match immutable typed key ID 1, generation 11 API
  /12 CLI after coordinated owner-only maintenance. Wrong secret uses
  0x5b; key label/generation/installation mismatch separately. Store only
  synthetic HMAC digest, no raw bearer. The required durable digest row
  is permitted; never disclose raw digest/key/bearer bytes in logs or artifacts. Fixed scope tenant1/account1 primary, tenant1/account2 other,
  tenant2/account3 other; retained counters match exact rows. Fresh actual
  realtime independently establishes valid and expired/ineligible rows, no
  caller clock injection. Verify exact stored counts before/after, including
  revoked/expired retained rows. Two independently configured real role pools.
* Positive/negative actual lookup for every supported profile, correct
  tenant/account/key, empty hint, wrong digest, other tenant, other account,
  malformed or mismatched metadata, expired exact endpoint, future-issued,
  already revoked, epoch mismatch, floor regression, cross-profile
  (pre-connect), absent final or detached hinted scope, including the actual deterministic
  stale-hint fixture detailed below. Deny missing/detached/malformed
  without mutation; exact matched expired/revoked/epoch denial commits
  actual nondecreasing floor. Wrong key/generation/installation refuses
  exact marker even when schema unchanged. Actual clock output within
  independently observed before/after window and committed floor, never
  trust a caller clock or stale BEGIN time. Late second sample bounded.
* Exact self-revoke matched current/expired/revoked/old-epoch, idempotent
  UPDATE1 (not DELETE), owner independently observes only revoked/floor
  changed. Verify lookup sees denial after committed revoke, unchanged
  retained counts and no raw response. Separate absent/mismatched row
  refusal, no fabricated success. No admin/credential-wide/issuance case.
* Reversible actual ACL/catalogue drift: service membership either direction,
  role flags (including CREATEROLE/INHERIT), default ACL/settings, PUBLIC
  or outsider DB/schema/table/column grants, lookup session UPDATE,
  either role INSERT/DELETE/CREATE/TEMP, grants on retained counters or
  epoch/revision, revoke extra mutable column, wrong privilege grantor/
  grant-option, owner/schema/table identities, dropped/changed/new
  constraints/index/FK/trigger/table/column/function/operator/type,
  RLS/rewrite/inheritance, outside schema usage pgXtempYoutside and
  pgXtoastYtempZoutside. Exact actual mutation observed then native
  refusal then restore and positive. Check exact local admin setup vs
  role connections; wrong TLS/CA/SCRAM/no TLS/trust/bad secret/role/DB,
  credential file invalid/symlink/FIFO/overflow and pre-cancel no network.
  Record no actual connection for pre-admission refusal, only known
  local observer; bind all SQL phase checks to actual received remote
  PID even for wrong role/database. Exact PG17.6 `auth.c` e0576f80
  password/HBA refusal and trust-auth logs are required; trust reload
  uses actual configuration load-time advancement and auth witness,
  not only HBA disk syntax. Existing OpenSSL independently verifies
  valid synthetic certificate chain plus actual wrong hostname/CA
  refusal. No raw parameters.
* Maintenance lock case: independent exact same-key exclusive advisory
  lock held, lookup/revoke shared try refuses, no transaction mutation
  or retry. Release then fresh operation succeeds. Multiple A2 role
  backends are real allowed; A1 exclusive historical census is not reused.
* Deterministic two-instance account race, **no production bypass**:
  pinned PG17.6 lock.c e5e7ab55716a3a39d6b3d32820f911b19e06ae7f lines
  64-101 shows account SHARE table lock compatible with AccessShare/
  RowShare, conflicts with RowExclusive. Independent disposable owner
  holds SHARE on exact account_scope. First real lookup acquires actual
  FOR UPDATE row lock and blocks bounded FLOOR UPDATE on RowExclusive.
  Observe complete exact query, backend PID/role/DB, held admin ShareLock,
  candidate waiting RowExclusiveLock, pg_blocking_pids identifies
  admin. Second real revoke/lookup of same account must refuse NOWAIT;
  independent observer verifies actual second role session retirement and
  first wait still held. Release admin only then first commits known floor
  and historical observation. Fresh revoke commits, then fresh lookup
  denies. Separate revoke-first and concurrent distinct-account/tenant
  isolation cases. No timing-only sleep or public test phase hook.
* Deterministic stale HINT: disposable adversarial owner holds EXCLUSIVE
  table lock on account_scope (not ACCESS EXCLUSIVE, which would block
  earlier catalogue deparsing). Complete actual ACCOUNT query waits
  RowShareLock after the HINT; then owner moves exactly one synthetic
  digest row and adjusts retained counts in its own transaction before
  releasing. Actual final reread must refuse and no A2 floor changes.
  This is deliberately out-of-band fixture activity, not supported
  production uncontrolled maintenance.
* One actual capacity-one authority kept alive across two explicit
  calls: success, known maintenance refusal, and unknown COMMIT refusal
  each have separate cases. First result/ack precedes independent
  zero-role-PID/lock witness and release signal, then a second explicit
  fresh lookup. Require two exact distinct TLS/SCRAM backend paths and
  no replay; never infer slot retirement just from process exit.
* Actual late-cancel at exact blocked FLOOR predecessor: candidate
  observer creates private signal only after real wait, native watcher
  flags cancellation and writes ack before release. Verify no published
  observation, actual rollback/retire, unchanged floor/revoked. Deadline
  and transport loss at exact same blocked query, fixed bounded timeout or
  exact candidate backend termination; observe actual no success/no retry
  and socket/lease retirement. Exact PG17.6 extended PARSE/analyze
  source `postgres.c` 9cd1d0ab lines 1415/1525 and 2209–2220,
  `analyze.c` 28fed9d8 line 2436, `parse_clause.c` 81180364 lines
  207–208 shows blocked UPDATE target acquired before Execute logs.
  Deadline/transport therefore terminate the exact witnessed still
  blocked backend (or prove retirement) before releasing the owner
  blocker, require no FLOOR Execute or COMMIT; late cancel releases
  while native is live and requires actual FLOOR Execute and rollback.
  Driver error after SQLSTATE only rolls back known synchronized state. No fabricated rollback/unlock control;
  separately injection of false rollback acknowledgement is not established.
* Actual unknown COMMIT: source-grounded disposable SyncRep fixture
  requires independent review. Pinned PG17.6 syncrep.c e6df5281289ec112e7909783e465b914b37da09d
  lines 148-244 waits when standby names defined, even absent; lines
  288-312 explicitly says locally committed before acknowledged replication
  and administrator termination suppresses further output. In an isolated
  cluster only, temporarily configure a fixed unavailable synchronous
  standby, verify setting/no standby, admin commands used afterwards have
  local-only synchronous_commit off. Start exact real lookup/revoke and
  observe its exact PID/role/DB/query COMMIT + wait_event SyncRep. Terminate
  only that exact backend. Confirm no success or replay, actual response
  lost, source-specific durable floor/revoked may nevertheless be committed
  (observer checks actual local commit **after** retirement: pinned
  PG17.6 `xact.c` blob 4cecf63006043bbc9ad35633f24173e2961bfceb lines
  1533–1536 state CLOG is committed while the XID remains in ProcArray and
  locks are held; lines 2315 and 2339 show cleanup ordering). Retained
  counts unchanged, no compensation. Restore and verify configuration before fresh operations.
  If fixture fails to witness real wait/uncertain terminal, refuse the gate
  rather than substitute a fabricated command result. No production proxy,
  FFI or weakening of concrete driver command acknowledgement.
* Verify actual strict command state on every acknowledged operation and
  independent role socket/lock retirement. Fixed parameter identities,
  SQL shape and predicates, confirmed terminal state, repeated floor
  acknowledgement; no extra UPDATE/COMMIT/connection after uncertainty.
  Use existing #522 protocol malformed tag/status/NoData fixtures where
  they cover driver semantics; do not pretend caller-built receipts test
  actual authority. Require precise observed terminal paths, redacted
  bounded evidence tied to exact head/base/tree/run/provider/consumer.
  No raw secret, bearer, digest, full argv/env/log or row payload retention.

No benchmark, live HTTP route, issuance, admin revocation, key rotation,
credential epoch write, deletion/refund or application authorization claim.
Even green A2 remains historical lookup and self-revocation under fixed
operator-maintained cooperative assumptions, not completion of #386.
