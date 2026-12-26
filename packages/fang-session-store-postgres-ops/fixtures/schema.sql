-- CI-only disposable A2 fixture. Not a migration, installer or deployment
-- recipe; never run against an operator/customer database. The dedicated
-- CI container/admin must establish fang_store_a2_ci, owner and distinct lookup/revoke roles,
-- TLS/SCRAM, exact container identity and clean disposable database first.
BEGIN;
REVOKE ALL ON DATABASE fang_store_a2_ci FROM PUBLIC;
GRANT CONNECT ON DATABASE fang_store_a2_ci TO fang_store_a2_lookup,fang_store_a2_revoke;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA fang_session_store_a2 AUTHORIZATION fang_store_a2_owner;
CREATE TABLE fang_session_store_a2.store_meta (
    singleton int4 NOT NULL,
    schema_version int4 NOT NULL,
    installation_id int8 NOT NULL,
    total_retained int8 NOT NULL,
    active_profile int4 NOT NULL,
    active_key_id int8 NOT NULL,
    config_generation int8 NOT NULL,
    CONSTRAINT store_meta_pkey PRIMARY KEY(singleton),
    CONSTRAINT store_meta_singleton CHECK(singleton=1),
    CONSTRAINT store_meta_version CHECK(schema_version=2),
    CONSTRAINT store_meta_installation CHECK(installation_id>0),
    CONSTRAINT store_meta_retained CHECK(total_retained>=0),
    CONSTRAINT store_meta_profile CHECK(active_profile>=1 AND active_profile<=2),
    CONSTRAINT store_meta_key CHECK(active_key_id>0),
    CONSTRAINT store_meta_generation CHECK(config_generation>0)
);
CREATE TABLE fang_session_store_a2.account_scope (
    tenant_id int8 NOT NULL,
    account_id int8 NOT NULL,
    credential_epoch int8 NOT NULL,
    verifier_revision int8 NOT NULL,
    clock_floor_seconds int8 NOT NULL,
    retained_count int8 NOT NULL,
    CONSTRAINT account_scope_pkey PRIMARY KEY(tenant_id,account_id),
    CONSTRAINT account_scope_tenant CHECK(tenant_id>0),
    CONSTRAINT account_scope_account CHECK(account_id>0),
    CONSTRAINT account_scope_epoch CHECK(credential_epoch>=0),
    CONSTRAINT account_scope_revision CHECK(verifier_revision>=0),
    CONSTRAINT account_scope_floor CHECK(clock_floor_seconds>=0),
    CONSTRAINT account_scope_retained CHECK(retained_count>=0)
);
CREATE TABLE fang_session_store_a2.session_digest (
    session_profile int4 NOT NULL,
    key_id int8 NOT NULL,
    token_digest bytea NOT NULL,
    tenant_id int8 NOT NULL,
    account_id int8 NOT NULL,
    issued_at_seconds int8 NOT NULL,
    expires_at_seconds int8 NOT NULL,
    issued_limit_seconds int8 NOT NULL,
    credential_epoch int8 NOT NULL,
    revoked bool NOT NULL,
    CONSTRAINT session_digest_pkey PRIMARY KEY(session_profile,key_id,token_digest),
    CONSTRAINT session_digest_profile CHECK(session_profile>=1 AND session_profile<=2),
    CONSTRAINT session_digest_key CHECK(key_id>0),
    CONSTRAINT session_digest_width CHECK(octet_length(token_digest)=32),
    CONSTRAINT session_digest_tenant CHECK(tenant_id>0),
    CONSTRAINT session_digest_account CHECK(account_id>0),
    CONSTRAINT session_digest_issued CHECK(issued_at_seconds>=0),
    CONSTRAINT session_digest_expiry CHECK(expires_at_seconds>issued_at_seconds),
    CONSTRAINT session_digest_limit CHECK(issued_limit_seconds>0),
    CONSTRAINT session_digest_window CHECK(expires_at_seconds::pg_catalog.numeric-issued_at_seconds::pg_catalog.numeric<=issued_limit_seconds::pg_catalog.numeric),
    CONSTRAINT session_digest_epoch CHECK(credential_epoch>=0),
    CONSTRAINT session_digest_scope FOREIGN KEY(tenant_id,account_id) REFERENCES fang_session_store_a2.account_scope(tenant_id,account_id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
CREATE INDEX session_digest_cleanup ON fang_session_store_a2.session_digest(tenant_id,account_id,expires_at_seconds,session_profile,key_id,token_digest);
GRANT USAGE ON SCHEMA fang_session_store_a2 TO fang_store_a2_lookup,fang_store_a2_revoke;
GRANT SELECT(singleton,schema_version,installation_id,active_profile,active_key_id,config_generation)
    ON fang_session_store_a2.store_meta TO fang_store_a2_lookup,fang_store_a2_revoke;
GRANT SELECT(tenant_id,account_id,credential_epoch,verifier_revision,clock_floor_seconds),UPDATE(clock_floor_seconds)
    ON fang_session_store_a2.account_scope TO fang_store_a2_lookup,fang_store_a2_revoke;
GRANT SELECT(session_profile,key_id,token_digest,tenant_id,account_id,issued_at_seconds,expires_at_seconds,
    issued_limit_seconds,credential_epoch,revoked)
    ON fang_session_store_a2.session_digest TO fang_store_a2_lookup,fang_store_a2_revoke;
GRANT UPDATE(revoked) ON fang_session_store_a2.session_digest TO fang_store_a2_revoke;
-- Synthetic rows and actual clock-relative expiry controls are inserted
-- only by the separately controlled disposable owner fixture. No runtime
-- installer or migration may use this schema. Start with no retained rows.
INSERT INTO fang_session_store_a2.store_meta VALUES(1,2,71,0,1,1,11);
COMMIT;
