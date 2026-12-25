#ifndef FANG_OPENSSL_BACKEND_TLS_PROFILE_H
#define FANG_OPENSSL_BACKEND_TLS_PROFILE_H

#include <fang_openssl_backend/selection.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>
#include <openssl/ssl.h>

/* Version-locked classical default from exact hosted legacy capture
 * 51411002771 / artifact 17696667300. The system branch does not replace
 * inherited signature/group policy with this private profile. */
#define FANG_CLASSICAL_GROUPS "X25519:P-256:X448:P-521:P-384:ffdhe2048:ffdhe3072:ffdhe4096:ffdhe6144:ffdhe8192"
#define FANG_CLASSICAL_SIGNATURES \
    "ecdsa_secp256r1_sha256:ecdsa_secp384r1_sha384:ecdsa_secp521r1_sha512:ed25519:ed448:" \
    "rsa_pss_pss_sha256:rsa_pss_pss_sha384:rsa_pss_pss_sha512:" \
    "rsa_pss_rsae_sha256:rsa_pss_rsae_sha384:rsa_pss_rsae_sha512:" \
    "rsa_pkcs1_sha256:rsa_pkcs1_sha384:rsa_pkcs1_sha512:" \
    "ECDSA+SHA224:RSA+SHA224:DSA+SHA224:DSA+SHA256:DSA+SHA384:DSA+SHA512"
#define FANG_CLASSICAL_CLIENT_CIPHERS \
    "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:DHE-RSA-AES256-GCM-SHA384:" \
    "ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305:DHE-RSA-CHACHA20-POLY1305:" \
    "ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:DHE-RSA-AES128-GCM-SHA256:" \
    "ECDHE-ECDSA-AES256-SHA384:ECDHE-RSA-AES256-SHA384:DHE-RSA-AES256-SHA256:" \
    "ECDHE-ECDSA-AES128-SHA256:ECDHE-RSA-AES128-SHA256:DHE-RSA-AES128-SHA256:" \
    "ECDHE-ECDSA-AES256-SHA:ECDHE-RSA-AES256-SHA:DHE-RSA-AES256-SHA:" \
    "ECDHE-ECDSA-AES128-SHA:ECDHE-RSA-AES128-SHA:DHE-RSA-AES128-SHA:" \
    "AES256-GCM-SHA384:AES128-GCM-SHA256:AES256-SHA256:AES128-SHA256:AES256-SHA:AES128-SHA"
#define FANG_CLASSICAL_SERVER_CIPHERS "ECDHE+AESGCM:ECDHE+CHACHA20"
#define FANG_CLASSICAL_TLS13_CIPHERS "TLS_AES_256_GCM_SHA384:TLS_CHACHA20_POLY1305_SHA256:TLS_AES_128_GCM_SHA256"

static inline bool fang_profile_bounds(SSL_CTX *ctx, int *minimum, int *maximum) {
    long inherited_min = SSL_CTX_get_min_proto_version(ctx);
    long inherited_max = SSL_CTX_get_max_proto_version(ctx);
    if (inherited_min < 0 || inherited_max < 0 || inherited_min > TLS1_3_VERSION ||
        (inherited_max != 0 && inherited_max < TLS1_2_VERSION)) return false;
    *minimum = inherited_min > TLS1_2_VERSION ? (int)inherited_min : TLS1_2_VERSION;
    *maximum = inherited_max != 0 && inherited_max < TLS1_3_VERSION ?
        (int)inherited_max : TLS1_3_VERSION;
    return *minimum <= *maximum;
}

static inline bool fang_profile_apply_bounds(SSL_CTX *ctx, int minimum, int maximum) {
    return minimum <= maximum &&
        SSL_CTX_set_max_proto_version(ctx, maximum) == 1 &&
        SSL_CTX_set_min_proto_version(ctx, minimum) == 1;
}

/* A configured smaller system certificate-list limit is a real policy
 * constraint. The isolated backend retains the reviewed Fang ceiling. */
static inline bool fang_profile_limit_certificate_list(SSL_CTX *ctx, long limit) {
#if defined(FANG_OPENSSL_SYSTEM)
    long inherited = SSL_CTX_get_max_cert_list(ctx);
    if (inherited < 0) return false;
    if (inherited < limit) limit = inherited;
#endif
    SSL_CTX_set_max_cert_list(ctx, limit);
    return SSL_CTX_get_max_cert_list(ctx) == limit;
}

static inline bool fang_profile_classical(SSL_CTX *ctx) {
#if defined(FANG_OPENSSL_ISOLATED)
    /* The 3.5 built-in list includes hybrid keyshares and ML-DSA signature
       schemes. Never use that default for ordinary Fang TLS. */
    return SSL_CTX_set1_groups_list(ctx, FANG_CLASSICAL_GROUPS) == 1 &&
        SSL_CTX_set1_sigalgs_list(ctx, FANG_CLASSICAL_SIGNATURES) == 1;
#else
    (void)ctx;
    return true;
#endif
}

static inline bool fang_profile_append_cipher(char *buffer, size_t capacity,
                                              size_t *used, const char *name) {
    if (!name || !*name || *used >= capacity || strchr(name, ':')) return false;
    size_t length = strlen(name), separator = *used != 0 ? 1u : 0u;
    if (separator > capacity - 1 - *used ||
        length > capacity - 1 - *used - separator) return false;
    if (separator) buffer[(*used)++] = ':';
    memcpy(buffer + *used, name, length);
    *used += length;
    buffer[*used] = '\0';
    return true;
}


#if defined(FANG_OPENSSL_ISOLATED)
static inline bool fang_profile_filter_names(const STACK_OF(SSL_CIPHER) *configured,
                                            const char *names, char *out,
                                            size_t capacity, size_t *used) {
    if (!configured) return false;
    const char *position = names;
    while (*position) {
        const char *end = strchr(position, ':');
        size_t length = end ? (size_t)(end - position) : strlen(position);
        for (int i = 0; i < sk_SSL_CIPHER_num(configured); ++i) {
            const char *name = SSL_CIPHER_get_name(sk_SSL_CIPHER_value(configured, i));
            if (name && strlen(name) == length && memcmp(name, position, length) == 0) {
                if (!fang_profile_append_cipher(out, capacity, used, name)) return false;
                break;
            }
        }
        if (!end) break;
        position = end + 1;
    }
    return true;
}

/* The measured legacy order may narrow the newer provider default, but may
 * never restore a suite removed from it. The wire fixture detects any drift. */
static inline bool fang_profile_isolated_client_ciphers(SSL_CTX *ctx, int *minimum, int *maximum) {
    char legacy[4096] = "", modern[4096] = "";
    size_t legacy_len = 0, modern_len = 0;
    const STACK_OF(SSL_CIPHER) *configured = SSL_CTX_get_ciphers(ctx);
    if (!fang_profile_filter_names(configured, FANG_CLASSICAL_CLIENT_CIPHERS,
                                   legacy, sizeof(legacy), &legacy_len) ||
        !fang_profile_filter_names(configured, FANG_CLASSICAL_TLS13_CIPHERS,
                                   modern, sizeof(modern), &modern_len)) return false;
    if (!legacy_len && *minimum == TLS1_2_VERSION) *minimum = TLS1_3_VERSION;
    if (!modern_len && *maximum == TLS1_3_VERSION) *maximum = TLS1_2_VERSION;
    if (*minimum > *maximum) return false;
    return (*minimum != TLS1_2_VERSION || SSL_CTX_set_cipher_list(ctx, legacy) == 1) &&
        (*maximum != TLS1_3_VERSION || SSL_CTX_set_ciphersuites(ctx, modern) == 1);
}
#endif

static inline bool fang_profile_client(SSL_CTX *ctx) {
    int minimum = 0, maximum = 0;
    if (!fang_profile_bounds(ctx, &minimum, &maximum) || !fang_profile_classical(ctx))
        return false;
#if defined(FANG_OPENSSL_ISOLATED)
    if (!fang_profile_isolated_client_ciphers(ctx, &minimum, &maximum)) return false;
#endif
    /* The system branch keeps inherited cipher and signature/group settings. */
    return fang_profile_apply_bounds(ctx, minimum, maximum);
}

#if defined(FANG_OPENSSL_SYSTEM)
static inline bool fang_profile_has_cipher(const STACK_OF(SSL_CIPHER) *allowed,
                                          const SSL_CIPHER *candidate) {
    for (int i = 0; i < sk_SSL_CIPHER_num(allowed); ++i) {
        const SSL_CIPHER *cipher = sk_SSL_CIPHER_value(allowed, i);
        if (SSL_CIPHER_get_protocol_id(cipher) == SSL_CIPHER_get_protocol_id(candidate))
            return true;
    }
    return false;
}


/* Intersect the live inherited list with the existing server policy,
 * preserving inherited preference order rather than replacing it. The
 * scratch context is never used for a connection and owns no application key. */
static inline bool fang_profile_server_intersection(SSL_CTX *ctx, int *minimum, int *maximum) {
    SSL_CTX *allowed_ctx = SSL_CTX_new(TLS_server_method());
    if (!allowed_ctx) return false;
    bool ok = false;
    char legacy[4096] = "", modern[4096] = "";
    size_t legacy_len = 0, modern_len = 0;
    if (SSL_CTX_set_cipher_list(allowed_ctx, FANG_CLASSICAL_SERVER_CIPHERS) != 1 ||
        SSL_CTX_set_ciphersuites(allowed_ctx, FANG_CLASSICAL_TLS13_CIPHERS) != 1) goto done;
    const STACK_OF(SSL_CIPHER) *configured = SSL_CTX_get_ciphers(ctx);
    const STACK_OF(SSL_CIPHER) *allowed = SSL_CTX_get_ciphers(allowed_ctx);
    if (!configured || !allowed) goto done;
    for (int i = 0; i < sk_SSL_CIPHER_num(configured); ++i) {
        const SSL_CIPHER *cipher = sk_SSL_CIPHER_value(configured, i);
        if (!fang_profile_has_cipher(allowed, cipher)) continue;
        const char *name = SSL_CIPHER_get_name(cipher);
        if (strcmp(SSL_CIPHER_get_version(cipher), "TLSv1.3") == 0) {
            if (!fang_profile_append_cipher(modern, sizeof(modern), &modern_len, name)) goto done;
        } else {
            if (!fang_profile_append_cipher(legacy, sizeof(legacy), &legacy_len, name)) goto done;
        }
    }
    if (!legacy_len && *minimum == TLS1_2_VERSION) *minimum = TLS1_3_VERSION;
    if (!modern_len && *maximum == TLS1_3_VERSION) *maximum = TLS1_2_VERSION;
    if (*minimum > *maximum) goto done;
    if ((*minimum == TLS1_2_VERSION &&
         (!legacy_len || SSL_CTX_set_cipher_list(ctx, legacy) != 1)) ||
        (*maximum == TLS1_3_VERSION &&
         (!modern_len || SSL_CTX_set_ciphersuites(ctx, modern) != 1))) goto done;
    ok = true;
done:
    SSL_CTX_free(allowed_ctx);
    return ok;
}
#endif

static inline bool fang_profile_server(SSL_CTX *ctx) {
    int minimum = 0, maximum = 0;
    if (!fang_profile_bounds(ctx, &minimum, &maximum) || !fang_profile_classical(ctx))
        return false;
#if defined(FANG_OPENSSL_SYSTEM)
    /* This slice has no client-certificate auth. Reject an inherited mTLS
       request instead of silently turning it off. */
    if (SSL_CTX_get_verify_mode(ctx) != SSL_VERIFY_NONE ||
        !fang_profile_server_intersection(ctx, &minimum, &maximum)) return false;
#else
    if (SSL_CTX_set_cipher_list(ctx, FANG_CLASSICAL_SERVER_CIPHERS) != 1 ||
        SSL_CTX_set_ciphersuites(ctx, FANG_CLASSICAL_TLS13_CIPHERS) != 1) return false;
#endif
    return fang_profile_apply_bounds(ctx, minimum, maximum);
}

#endif
