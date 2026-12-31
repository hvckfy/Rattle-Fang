-- CI-only disposable A1 fixture. Not a migration, installer or deployment
-- recipe; never run against an operator/customer database. The dedicated
-- CI container/admin must establish fang_store_ci, owner and service roles,
-- TLS/SCRAM, exact container identity and clean disposable database first.
BEGIN;
REVOKE ALL ON DATABASE fang_store_ci FROM PUBLIC;
GRANT CONNECT ON DATABASE fang_store_ci TO fang_store_service;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA fang_session_store_a1 AUTHORIZATION fang_store_owner;
CREATE TABLE fang_session_store_a1.store_meta (
    singleton int4 NOT NULL,
    schema_version int4 NOT NULL,
    installation_id int8 NOT NULL,
    total_retained int8 NOT NULL,
    CONSTRAINT store_meta_pkey PRIMARY KEY(singleton),
    CONSTRAINT store_meta_singleton CHECK(singleton=1),
    CONSTRAINT store_meta_version CHECK(schema_version=1),
    CONSTRAINT store_meta_installation CHECK(installation_id>0),
    CONSTRAINT store_meta_retained CHECK(total_retained>=0)
);
CREATE TABLE fang_session_store_a1.account_scope (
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
CREATE TABLE fang_session_store_a1.session_digest (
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
    CONSTRAINT session_digest_scope FOREIGN KEY(tenant_id,account_id) REFERENCES fang_session_store_a1.account_scope(tenant_id,account_id) ON UPDATE RESTRICT ON DELETE RESTRICT
);
CREATE INDEX session_digest_cleanup ON fang_session_store_a1.session_digest(tenant_id,account_id,expires_at_seconds,session_profile,key_id,token_digest);
GRANT USAGE ON SCHEMA fang_session_store_a1 TO fang_store_service;
GRANT SELECT(singleton,schema_version,installation_id) ON fang_session_store_a1.store_meta TO fang_store_service;
-- Inert accounted row, to prove no effect on existing durable data without
-- querying its digest or counters inside the candidate.
INSERT INTO fang_session_store_a1.store_meta VALUES(1,1,71,1);
INSERT INTO fang_session_store_a1.account_scope VALUES(1,1,0,0,1,1);
INSERT INTO fang_session_store_a1.session_digest VALUES(2,1,pg_catalog.decode(pg_catalog.repeat('11',32),'hex'),1,1,1,2,1,0,false);
COMMIT;
