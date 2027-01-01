/* White-box checks for the client boundary. Link this translation unit by
 * itself. The test substitutes only the clock, poll, one read and the CA
 * loader, leaving the shim predicates and ownership transitions intact. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <openssl/ssl.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); abort(); \
} } while (0)

static uint64_t ticks, read_delay;
static int poll_calls, ca_calls;
static size_t read_count;
static int test_clock(clockid_t id, struct timespec *out) {
    CHECK(id == CLOCK_MONOTONIC);
    out->tv_sec = (time_t)(ticks / 1000);
    out->tv_nsec = (long)(ticks % 1000) * 1000000 + 999999;
    return 0;
}

static int test_poll(struct pollfd *p, nfds_t n, int timeout) {
    CHECK(n == 1 && p->fd == 17 && p->events == POLLIN);
    CHECK(timeout == (poll_calls == 0 ? 10 : 3));
    if (++poll_calls == 1) {
        ticks += 7;
        errno = EINTR;
        return -1;
    }
    p->revents = POLLIN;
    return 1;
}

static int test_read(SSL *ssl, void *out, size_t len, size_t *used) {
    CHECK(ssl && len == 4);
    ticks += read_delay;
    if (read_count) ((uint8_t *)out)[0] = 42;
    *used = read_count;
    return 1;
}

static int test_ca(SSL_CTX *ctx, const char *path, const char *dir) {
    struct stat st;
    CHECK(ctx && !dir && !strncmp(path, "/proc/self/fd/", 14));
    CHECK(stat(path, &st) == 0 && S_ISREG(st.st_mode) && st.st_size == 8388608);
    ++ca_calls;
    return 1;
}

#define clock_gettime test_clock
#define poll test_poll
#define SSL_read_ex test_read
#define SSL_CTX_load_verify_locations test_ca
#include "../shim.c"
#undef SSL_CTX_load_verify_locations
#undef SSL_read_ex
#undef poll
#undef clock_gettime

static void check_time(void) {
    uint64_t end = 78;
    CHECK(!deadline(0, &end) && !deadline(MAX_TIMEOUT_MS + 1, &end) && end == 78);
    ticks = UINT64_MAX - 10;
    CHECK(!deadline(11, &end) && end == 78);
    CHECK(deadline(10, &end) && end == UINT64_MAX);
    CHECK(remaining(end) == 10);
    ticks = 1500;
    CHECK(remaining(end) == INT_MAX);
    CHECK(deadline(MAX_TIMEOUT_MS, &end) && end == 1500 + MAX_TIMEOUT_MS);
    CHECK(wait_socket(17, SSL_ERROR_WANT_READ, 1510) == 1 && poll_calls == 2);
    CHECK(wait_socket(17, SSL_ERROR_WANT_WRITE, ticks) == TIMEOUT && poll_calls == 2);
    CHECK(wait_socket(17, SSL_ERROR_SSL, ticks + 1) == PROTOCOL && poll_calls == 2);
}

static void check_identity(SSL_CTX *ctx) {
    char name[5] = "safe";
    CHECK(!copy_cstr(name, sizeof name, NULL, 1));
    CHECK(!copy_cstr(name, sizeof name, (const uint8_t *)"x", 0));
    CHECK(!copy_cstr(name, sizeof name, (const uint8_t *)"abcde", 5));
    CHECK(!copy_cstr(name, sizeof name, (const uint8_t *)"x\0y", 3));
    CHECK(!strcmp(name, "safe"));
    CHECK(copy_cstr(name, sizeof name, (const uint8_t *)"abcd", 4) && !strcmp(name, "abcd"));
    char label[65];
    memset(label, 'x', sizeof label);
    label[64] = 0;
    CHECK(!dns_name(label));
    label[63] = 0;
    CHECK(dns_name(label) && dns_name("A-b.example1"));
    CHECK(!dns_name("-a") && !dns_name("a-.b") && !dns_name(".b") &&
          !dns_name("a..b") && !dns_name("a.") && !dns_name("a_b"));
    SSL *ssl = SSL_new(ctx);
    CHECK(ssl && !authenticate_name(ssl, "a..b"));
    CHECK(authenticate_name(ssl, "a.example"));
    const char *sni = SSL_get_servername(ssl, TLSEXT_NAMETYPE_host_name);
    CHECK(sni && !strcmp(sni, "a.example"));
    SSL_free(ssl);
    ssl = SSL_new(ctx);
    CHECK(ssl && authenticate_name(ssl, "127.0.0.1"));
    CHECK(SSL_get_servername(ssl, TLSEXT_NAMETYPE_host_name) == NULL);
    CHECK(authenticate_name(ssl, "::1"));
    CHECK(SSL_get_servername(ssl, TLSEXT_NAMETYPE_host_name) == NULL);
    SSL_free(ssl);
}

static void check_ca(SSL_CTX *ctx) {
    const char *tmp = getenv("TEST_TMPDIR");
    char path[MAX_PATH_BYTES + 1];
    int n = snprintf(path, sizeof path, "%s/fang-ca-boundary-XXXXXX", tmp ? tmp : "/tmp");
    CHECK(n > 0 && (size_t)n < sizeof path);
    int fd = mkstemp(path);
    CHECK(fd >= 0);
    CHECK(!load_ca(ctx, path) && !load_ca(ctx, "/dev/null"));
    CHECK(ftruncate(fd, MAX_CA_BYTES + 1) == 0 && !load_ca(ctx, path));
    CHECK(ftruncate(fd, MAX_CA_BYTES) == 0 && load_ca(ctx, path) && ca_calls == 1);
    CHECK(close(fd) == 0 && unlink(path) == 0);
}

static void *close_borrowed(void *p) {
    fang_tls_close(*(const uint64_t *)p);
    return NULL;
}

static uint64_t admit(SSL_CTX *ctx) {
    SSL *ssl = SSL_new(ctx);
    CHECK(ssl);
    uint64_t id = register_session(ssl, -1);
    CHECK(id);
    return id;
}

static void check_sessions(SSL_CTX *ctx) {
    uint8_t out[4] = {0, 5, 6, 7};
    uint64_t id = admit(ctx);
    session *held = acquire(id);
    CHECK(held && !acquire(id));
    pthread_t thread;
    CHECK(pthread_create(&thread, NULL, close_borrowed, &id) == 0);
    CHECK(pthread_join(thread, NULL) == 0);
    CHECK(held->closing && held->busy && !acquire(id));
    release(held, false);
    fang_tls_close(id);
    CHECK(!registry && fang_tls_read(id, out, sizeof out, 1) == INVALID);
    uint64_t next = admit(ctx);
    CHECK(next > id && !acquire(id));
    read_count = 1;
    CHECK(fang_tls_read(next, out, sizeof out, 10) == 1 && out[0] == 42 && out[1] == 5);
    read_delay = 10;
    CHECK(fang_tls_read(next, out, sizeof out, 10) == TIMEOUT && !registry);
    read_delay = 0;
    read_count = 0;
    CHECK(fang_tls_read(admit(ctx), out, sizeof out, 10) == PROTOCOL && !registry);
    read_count = sizeof out + 1;
    CHECK(fang_tls_read(admit(ctx), out, sizeof out, 10) == PROTOCOL && !registry);
    last_id = UINT64_MAX - 1;
    CHECK(admit(ctx) == UINT64_MAX);
    SSL *unowned = SSL_new(ctx);
    CHECK(unowned && !register_session(unowned, -1) && last_id == UINT64_MAX);
    SSL_free(unowned);
    fang_tls_close(UINT64_MAX);
    CHECK(!registry);
}

int main(void) {
    SSL_CTX *ctx = SSL_CTX_new(TLS_client_method());
    CHECK(ctx);
    check_time();
    check_identity(ctx);
    check_ca(ctx);
    check_sessions(ctx);
    SSL_CTX_free(ctx);
    return 0;
}
