/* Finite native consumer test, not a Rattle wrapper or a production API. */
#include <fang_openssl_backend/selection.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/provider.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pieces.h"

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Provider consumer check failed at line %d\n", __LINE__); exit(1); } } while (0)

static void remember_path(char *saved, const char *path, size_t capacity) {
    size_t len = strlen(path);
    CHECK(len > 0 && len < capacity);
    if (*saved) CHECK(strcmp(saved, path) == 0);
    else memcpy(saved, path, len + 1);
}

static void check_maps(void) {
    FILE *maps = fopen("/proc/self/maps", "r");
    CHECK(maps);
    char line[4096], ssl_path[4096] = "", crypto_path[4096] = "";
    while (fgets(line, sizeof(line), maps)) {
        char *path = strchr(line, '/');
        if (!path) continue;
        path[strcspn(path, "\n")] = '\0';
        if (strstr(path, "/libssl.so")) remember_path(ssl_path, path, sizeof(ssl_path));
        if (strstr(path, "/libcrypto.so")) remember_path(crypto_path, path, sizeof(crypto_path));
        CHECK(!strstr(path, "fang_inert_provider.so"));
    }
    CHECK(!ferror(maps));
    fclose(maps);
#if defined(FANG_OPENSSL_ISOLATED)
    CHECK(!*ssl_path && !*crypto_path);
    puts("Isolated process: no shared libssl/libcrypto mapping");
#else
    CHECK(*ssl_path && *crypto_path);
    printf("System process maps: %s; %s\n", ssl_path, crypto_path);
#endif
}

static void check_context(SSL_CTX *ctx, int restrictive) {
    CHECK(ctx);
    printf("Observed minimum version=%ld; security level=%d\n",
           (long)SSL_CTX_get_min_proto_version(ctx), SSL_CTX_get_security_level(ctx));
#if defined(FANG_OPENSSL_SYSTEM)
    if (restrictive) {
        CHECK(SSL_CTX_get_min_proto_version(ctx) == TLS1_3_VERSION);
        CHECK(SSL_CTX_get_security_level(ctx) == 3);
    }
#else
    /* Both clean and explicitly configured invocations must show the same
       pinned source default. This is native-library policy, not Fang policy. */
    (void)restrictive;
    CHECK(SSL_CTX_get_min_proto_version(ctx) == 0);
    CHECK(SSL_CTX_get_security_level(ctx) == 2);
#endif
}

int main(int argc, char **argv) {
    CHECK(argc >= 2 && argc <= 3);
    CHECK(!strcmp(argv[1], "clean") || !strcmp(argv[1], "restrictive"));
    CHECK(OpenSSL_version_num() == OPENSSL_VERSION_NUMBER);
    printf("Linked runtime: %s\n", OpenSSL_version(OPENSSL_VERSION));
    SSL_CTX *client = make_client_context(), *server = make_server_context();
    check_context(client, !strcmp(argv[1], "restrictive"));
    check_context(server, !strcmp(argv[1], "restrictive"));
    /* Exercise default-provider digest fetch in the same live image. */
    EVP_MD *sha = EVP_MD_fetch(NULL, "SHA256", "provider=default");
    CHECK(sha && EVP_MD_get_size(sha) == 32);
    EVP_MD_free(sha);
    if (argc == 3) {
#if defined(FANG_OPENSSL_ISOLATED)
        CHECK(OSSL_PROVIDER_set_default_search_path(NULL, argv[2]) == 1);
        OSSL_PROVIDER *external = OSSL_PROVIDER_load(NULL, "fang_inert_provider");
        CHECK(!external);
        puts("External inert provider refused");
#else
        CHECK(0 && "The external-module negative fixture is isolated-mode only");
#endif
    }
    check_maps();
    SSL_CTX_free(server);
    SSL_CTX_free(client);
    return 0;
}
