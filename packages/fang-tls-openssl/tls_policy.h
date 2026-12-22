#ifndef FANG_TLS_OPENSSL_POLICY_H
#define FANG_TLS_OPENSSL_POLICY_H
#include <stdbool.h>
#include <stdint.h>
#include <openssl/ssl.h>

#define FANG_TLS_PERMISSIVE_OPTIONS (SSL_OP_IGNORE_UNEXPECTED_EOF | \
    SSL_OP_ALLOW_UNSAFE_LEGACY_RENEGOTIATION | SSL_OP_LEGACY_SERVER_CONNECT | \
    SSL_OP_NO_EXTENDED_MASTER_SECRET | SSL_OP_NO_ENCRYPT_THEN_MAC | SSL_OP_ALLOW_NO_DHE_KEX)

enum {
    FANG_TLS_MAX_CERT_LIST = 262144,
    FANG_TLS_MAX_CHAIN_DEPTH = 16,
    FANG_TLS_MIN_SECURITY_LEVEL = 2
};

static inline bool fang_tls_configure_client(SSL_CTX *ctx) {
    // SSL_CTX_new may apply the process's OpenSSL system_default configuration.
    // Do not let inherited permissive options weaken the transport contract.
    if (SSL_CTX_set_max_proto_version(ctx, TLS1_3_VERSION) != 1 ||
        SSL_CTX_set_min_proto_version(ctx, TLS1_2_VERSION) != 1) return false;
    SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
    if (SSL_CTX_get_security_level(ctx) < FANG_TLS_MIN_SECURITY_LEVEL)
        SSL_CTX_set_security_level(ctx, FANG_TLS_MIN_SECURITY_LEVEL);
    SSL_CTX_clear_options(ctx, FANG_TLS_PERMISSIVE_OPTIONS);
    const uint64_t required = SSL_OP_NO_RENEGOTIATION | SSL_OP_NO_COMPRESSION;
    const uint64_t options = SSL_CTX_set_options(ctx, required);
    if ((options & FANG_TLS_PERMISSIVE_OPTIONS) || (options & required) != required) return false;
    SSL_CTX_set_session_cache_mode(ctx, SSL_SESS_CACHE_OFF);
    SSL_CTX_set_verify_depth(ctx, FANG_TLS_MAX_CHAIN_DEPTH);
    SSL_CTX_set_max_cert_list(ctx, FANG_TLS_MAX_CERT_LIST);
    return true;
}
#endif
