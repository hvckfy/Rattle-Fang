#include "tls_policy.h"

int main(void) {
    SSL_CTX *ctx = SSL_CTX_new(TLS_client_method());
    if (!ctx) return 1;
    const uint64_t weak = SSL_OP_IGNORE_UNEXPECTED_EOF |
        SSL_OP_ALLOW_UNSAFE_LEGACY_RENEGOTIATION | SSL_OP_LEGACY_SERVER_CONNECT |
        SSL_OP_NO_EXTENDED_MASTER_SECRET | SSL_OP_NO_ENCRYPT_THEN_MAC | SSL_OP_ALLOW_NO_DHE_KEX;
    SSL_CTX_set_options(ctx, weak);
    if ((SSL_CTX_get_options(ctx) & weak) != weak) { SSL_CTX_free(ctx); return 2; }
    SSL_CTX_set_security_level(ctx, 0);
    SSL_CTX_set_verify(ctx, SSL_VERIFY_NONE, NULL);
    SSL_CTX_set_min_proto_version(ctx, TLS1_VERSION);
    SSL_CTX_set_max_proto_version(ctx, TLS1_3_VERSION);
    bool ok = fang_tls_configure_client(ctx);
    const uint64_t options = SSL_CTX_get_options(ctx);
    ok = ok && !(options & weak) &&
        (options & SSL_OP_NO_RENEGOTIATION) && (options & SSL_OP_NO_COMPRESSION) &&
        SSL_CTX_get_min_proto_version(ctx) == TLS1_2_VERSION &&
        SSL_CTX_get_max_proto_version(ctx) == TLS1_3_VERSION &&
        SSL_CTX_get_verify_mode(ctx) == SSL_VERIFY_PEER &&
        SSL_CTX_get_security_level(ctx) >= 2;
    SSL_CTX_free(ctx);
    if (!ok) return 3;
    ctx = SSL_CTX_new(TLS_client_method());
    if (!ctx) return 4;
    SSL_CTX_set_min_proto_version(ctx, TLS1_3_VERSION);
    SSL_CTX_set_max_proto_version(ctx, TLS1_3_VERSION);
    SSL_CTX_set_security_level(ctx, 3);
    SSL_CTX_set_verify_depth(ctx, 4);
    SSL_CTX_set_max_cert_list(ctx, 8192);
    ok = fang_tls_configure_client(ctx) &&
        SSL_CTX_get_min_proto_version(ctx) == TLS1_3_VERSION &&
        SSL_CTX_get_max_proto_version(ctx) == TLS1_3_VERSION &&
        SSL_CTX_get_security_level(ctx) == 3 && SSL_CTX_get_verify_depth(ctx) == 4;
#if defined(FANG_OPENSSL_SYSTEM)
    ok = ok && SSL_CTX_get_max_cert_list(ctx) == 8192;
#else
    ok = ok && SSL_CTX_get_max_cert_list(ctx) == FANG_TLS_MAX_CERT_LIST;
#endif
    SSL_CTX_free(ctx);
    if (!ok) return 5;
    ctx = SSL_CTX_new(TLS_client_method());
    if (!ctx) return 6;
    SSL_CTX_set_min_proto_version(ctx, TLS1_VERSION);
    SSL_CTX_set_max_proto_version(ctx, TLS1_1_VERSION);
    ok = !fang_tls_configure_client(ctx);
    SSL_CTX_free(ctx);
    if (!ok) return 7;
    ctx = SSL_CTX_new(TLS_server_method());
    if (!ctx) return 8;
    SSL_CTX_set_max_cert_list(ctx, 4096);
    ok = fang_profile_limit_certificate_list(ctx, FANG_TLS_MAX_CERT_LIST);
#if defined(FANG_OPENSSL_SYSTEM)
    ok = ok && SSL_CTX_get_max_cert_list(ctx) == 4096;
#else
    ok = ok && SSL_CTX_get_max_cert_list(ctx) == FANG_TLS_MAX_CERT_LIST;
#endif
    SSL_CTX_free(ctx);
    if (!ok) return 9;
#if defined(FANG_OPENSSL_SYSTEM)
    ctx = SSL_CTX_new(TLS_server_method());
    if (!ctx) return 10;
    SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
    ok = !fang_profile_server(ctx);
    SSL_CTX_free(ctx);
    if (!ok) return 11;
#endif
    return 0;
}
