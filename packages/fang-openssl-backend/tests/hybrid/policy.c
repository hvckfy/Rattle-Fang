/* Isolated test process. Exercise the regular TLS profiles before changing
 * the test context's group policy. No provider or FFI changes in Fang. */
#define _POSIX_C_SOURCE 200809L
#include "../../../fang-https-openssl/shim.c"
#include "../../../fang-tls-openssl/tls_policy.h"
#include <stdio.h>
#include <strings.h>
#include <unistd.h>

#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #test); exit(1); \
} } while (0)

static void profile(SSL_CTX *ctx, const char *mode) {
    if (!strcmp(mode, "ordinary")) return;
    if (!strcmp(mode, "legacy")) {
        CHECK(SSL_CTX_set_max_proto_version(ctx, TLS1_2_VERSION) == 1);
        return;
    }
    CHECK(SSL_CTX_set_min_proto_version(ctx, TLS1_3_VERSION) == 1);
    if (!strcmp(mode, "control")) {
        CHECK(SSL_CTX_set1_groups_list(ctx, "X25519") == 1);
    } else if (!strcmp(mode, "required")) {
        CHECK(SSL_CTX_set1_groups_list(ctx, "X25519MLKEM768") == 1);
    } else {
        CHECK(!strcmp(mode, "preferred"));
        CHECK(SSL_CTX_set1_groups_list(ctx, "*X25519MLKEM768/*X25519") == 1);
    }
}

static SSL_CTX *make_profile(bool server, const char *mode, const char *ca) {
    SSL_CTX *ctx = SSL_CTX_new(server ? TLS_server_method() : TLS_client_method());
    CHECK(ctx);
    if (server) {
        unsigned original = h2_original_suites(ctx);
        CHECK(configure(ctx) && h2_configure(ctx, original));
        CHECK(SSL_CTX_use_certificate_chain_file(ctx, "leaf.pem") == 1);
        CHECK(SSL_CTX_use_PrivateKey_file(ctx, "leaf.key", SSL_FILETYPE_PEM) == 1);
        CHECK(SSL_CTX_check_private_key(ctx) == 1);
    } else {
        CHECK(fang_tls_configure_client(ctx));
        CHECK(SSL_CTX_load_verify_locations(ctx, ca, NULL) == 1);
        CHECK(SSL_CTX_get_verify_mode(ctx) & SSL_VERIFY_PEER);
        CHECK(SSL_CTX_set_alpn_protos(ctx, (const unsigned char *)"\x02h2", 3) == 0);
    }
    profile(ctx, mode);
    CHECK(SSL_CTX_get_security_level(ctx) >= 2 && SSL_CTX_get_max_cert_list(ctx) == 262144);
    return ctx;
}

/* A timeout, generic failure or an unrelated TLS error must fail the test. */
static const char *refusal(SSL *ssl, int rc) {
    CHECK(SSL_get_error(ssl, rc) == SSL_ERROR_SSL);
    unsigned long error = ERR_peek_last_error();
    CHECK(ERR_GET_LIB(error) == ERR_LIB_SSL);
    switch (ERR_GET_REASON(error)) {
        case SSL_R_NO_SUITABLE_KEY_SHARE: return "no-group";
        case SSL_R_SSLV3_ALERT_HANDSHAKE_FAILURE: return "handshake-alert";
        case SSL_R_UNSUPPORTED_PROTOCOL: return "protocol";
        case SSL_R_TLSV1_ALERT_PROTOCOL_VERSION: return "protocol-alert";
        case SSL_R_TLSV1_ALERT_UNKNOWN_CA: return "ca-alert";
        case SSL_R_SSLV3_ALERT_BAD_CERTIFICATE: return "identity-alert";
        case SSL_R_UNEXPECTED_EOF_WHILE_READING: return "truncated";
        case SSL_R_CERTIFICATE_VERIFY_FAILED:
            switch (SSL_get_verify_result(ssl)) {
                case X509_V_ERR_HOSTNAME_MISMATCH: return "wrong-name";
                case X509_V_ERR_UNABLE_TO_GET_ISSUER_CERT_LOCALLY: return "wrong-ca";
            }
    }
    fprintf(stderr, "Unexpected TLS reason %d\n", ERR_GET_REASON(error));
    exit(1);
}

static uint64_t nanoseconds(clockid_t clock) {
    struct timespec t;
    CHECK(clock_gettime(clock, &t) == 0);
    return (uint64_t)t.tv_sec * 1000000000 + (uint64_t)t.tv_nsec;
}

static void sample(SSL_CTX *ctx, bool server, const char *identity, const char *expected) {
    SSL *ssl = SSL_new(ctx);
    CHECK(ssl && SSL_set_fd(ssl, STDIN_FILENO) == 1);
    if (server) {
        SSL_set_accept_state(ssl);
    } else {
        SSL_set_connect_state(ssl);
        SSL_set_hostflags(ssl, X509_CHECK_FLAG_NO_PARTIAL_WILDCARDS |
                               X509_CHECK_FLAG_NEVER_CHECK_SUBJECT);
        CHECK(SSL_set1_host(ssl, identity) == 1 && SSL_set_tlsext_host_name(ssl, identity) == 1);
    }
    ERR_clear_error();
    uint64_t start = nanoseconds(CLOCK_MONOTONIC);
    uint64_t cpu = nanoseconds(CLOCK_PROCESS_CPUTIME_ID);
    int rc = SSL_do_handshake(ssl);
    if (rc != 1) {
        const char *reason = refusal(ssl, rc);
        CHECK(!strcmp(reason, expected));
        puts(reason);
    } else {
        cpu = nanoseconds(CLOCK_PROCESS_CPUTIME_ID) - cpu;
        uint64_t elapsed = nanoseconds(CLOCK_MONOTONIC) - start;
        const char *group = SSL_get0_group_name(ssl);
        CHECK(group && !strcasecmp(group, expected));
        CHECK(SSL_version(ssl) == TLS1_3_VERSION && h2_negotiated(ssl));
        if (!server) {
            CHECK(SSL_get_verify_result(ssl) == X509_V_OK && SSL_get0_peer_certificate(ssl));
        }
        printf("%s %llu %llu %llu\n", expected, (unsigned long long)elapsed,
               (unsigned long long)cpu, (unsigned long long)BIO_number_written(SSL_get_wbio(ssl)));
        int closed = SSL_shutdown(ssl);
        if (!closed) closed = SSL_shutdown(ssl);
        CHECK(closed == 1);
    }
    SSL_free(ssl);
}

static void report_peak(void) {
    /* VmHWM is reset on exec. ru_maxrss may include the launching interpreter. */
    FILE *status = fopen("/proc/self/status", "r");
    char line[256];
    long peak = 0;
    CHECK(status);
    while (fgets(line, sizeof(line), status)) {
        if (sscanf(line, "VmHWM: %ld kB", &peak) == 1) break;
    }
    CHECK(peak > 0 && !ferror(status));
    fclose(status);
    printf("peak_kib %ld\n", peak);
}

int main(int argc, char **argv) {
    CHECK(argc == 7 && OpenSSL_version_num() == OPENSSL_VERSION_NUMBER);
    bool server = !strcmp(argv[1], "server");
    CHECK(server || !strcmp(argv[1], "client"));
    SSL_CTX *ctx = make_profile(server, argv[2], argv[3]);
    unsigned long count = strtoul(argv[6], NULL, 10);
    CHECK(count > 0 && count <= 1024);
    for (unsigned i = 0; i < count; ++i) sample(ctx, server, argv[4], argv[5]);
    report_peak();
    SSL_CTX_free(ctx);
    return 0;
}
