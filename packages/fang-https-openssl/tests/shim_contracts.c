/* White-box checks for the server boundary. Use real OpenSSL contexts,
 * BIOs and loopback descriptors. Only the clock, poll and a single write
 * are scripted, so late progress and retry results are deterministic. */
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#include <openssl/ssl.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); abort(); \
} } while (0)

static int poll_calls, clock_error;
static uint64_t ticks, write_delay;
static int test_clock(clockid_t id, struct timespec *out) {
    CHECK(id == CLOCK_MONOTONIC);
    if (clock_error) return -1;
    out->tv_sec = (time_t)(ticks / 1000);
    out->tv_nsec = (long)(ticks % 1000) * 1000000;
    return 0;
}

static int test_poll(struct pollfd *p, nfds_t n, int timeout) {
    CHECK(n == 1 && p->fd == 17 && p->events == POLLOUT && timeout == 5);
    if (++poll_calls == 1) {
        ticks += 5;
        errno = EINTR;
        return -1;
    }
    p->revents = POLLNVAL;
    return 1;
}

static int test_write(SSL *ssl, const void *buf, size_t len, size_t *sent) {
    CHECK(ssl && buf && len == 4);
    ticks += write_delay;
    *sent = 2;
    return 1;
}

#define clock_gettime test_clock
#define poll test_poll
#define SSL_write_ex test_write
#include "../shim.c"
#undef SSL_write_ex
#undef poll
#undef clock_gettime

static void check_time(void) {
    uint64_t end = 78;
    clock_error = 1;
    CHECK(!deadline(1, &end) && end == 78 && remaining(end) == FAILURE);
    CHECK(deadline(0, &end) && end == 0 && remaining(end) == 1);
    CHECK(wait_socket(17, SSL_ERROR_WANT_READ, end) == RETRY_READ);
    CHECK(wait_socket(17, SSL_ERROR_WANT_WRITE, end) == RETRY_WRITE && !poll_calls);
    clock_error = 0;
    ticks = UINT64_MAX - 1;
    CHECK(!deadline(2, &end) && !deadline(MAX_TIMEOUT_MS + 1, &end));
    CHECK(deadline(1, &end) && end == UINT64_MAX && remaining(end) == 1);
    ticks = 1500;
    CHECK(remaining(end) == INT_MAX);
    CHECK(wait_socket(17, SSL_ERROR_WANT_WRITE, 1505) == TIMEOUT && poll_calls == 1);
    CHECK(wait_socket(17, SSL_ERROR_WANT_WRITE, 1510) == FAILURE && poll_calls == 2);
}

static void check_alpn(void) {
    static const unsigned char valid[] = "\002h2\010http/1.1";
    static const unsigned char zero[] = "\010http/1.1\000";
    static const unsigned char truncated[] = "\010http/1.1\003h2";
    static const unsigned char wrong[] = "\011http/1.10";
    const unsigned char *out = NULL;
    unsigned char len = 42;
    for (unsigned int n = 0; n < sizeof valid - 1; ++n) {
        CHECK(select_http1(NULL, &out, &len, valid, n, NULL) == SSL_TLSEXT_ERR_ALERT_FATAL);
        CHECK(out == NULL && len == 42);
    }
    CHECK(select_http1(NULL, &out, &len, zero, sizeof zero - 1, NULL) == SSL_TLSEXT_ERR_ALERT_FATAL);
    CHECK(select_http1(NULL, &out, &len, truncated, sizeof truncated - 1, NULL) == SSL_TLSEXT_ERR_ALERT_FATAL);
    CHECK(select_http1(NULL, &out, &len, wrong, sizeof wrong - 1, NULL) == SSL_TLSEXT_ERR_ALERT_FATAL);
    CHECK(out == NULL && len == 42);
    CHECK(select_http1(NULL, &out, &len, valid, sizeof valid - 1, NULL) == SSL_TLSEXT_ERR_OK);
    CHECK(out == valid + 4 && len == 8 && !memcmp(out, "http/1.1", len));
}

static void check_pem(void) {
    const char *begin = "-----BEGIN CERTIFICATE-----";
    const char *end = "-----END CERTIFICATE-----";
    static const char block[] = "-----BEGIN CERTIFICATE-----\r\nAQID\r\n-----END CERTIFICATE-----\r\n \tX";
    BIO *bio = BIO_new_mem_buf(block, sizeof block - 1);
    unsigned char *der = NULL;
    long length = 0;
    CHECK(bio && pem_block(bio, begin, end, &der, &length));
    CHECK(length == 3 && !memcmp(der, "\001\002\003", 3));
    OPENSSL_free(der);
    CHECK(skip_white(bio) && BIO_ctrl_pending(bio) == 1);
    char trailing;
    CHECK(BIO_read(bio, &trailing, 1) == 1 && trailing == 'X');
    BIO_free(bio);
    const char *bad[] = {
        "-----BEGIN CERTIFICATE-----\nAQID\n",
        "-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n",
        "-----BEGIN CERTIFICATE-----\nAQID\n-----END PRIVATE KEY-----\n",
        "-----BEGIN CERTIFICATE-----\nAQ ID\n-----END CERTIFICATE-----\n",
        "prefix\n-----BEGIN CERTIFICATE-----\nAQID\n-----END CERTIFICATE-----\n"
    };
    for (size_t i = 0; i < sizeof bad / sizeof *bad; ++i) {
        bio = BIO_new_mem_buf(bad[i], -1);
        der = NULL;
        length = 0;
        CHECK(bio && !pem_block(bio, begin, end, &der, &length));
        CHECK(BIO_ctrl_pending(bio) == strlen(bad[i]));
        OPENSSL_free(der);
        BIO_free(bio);
    }
    int32_t error = 0;
    static const uint8_t embedded[] = {'a', 0, 'b'};
    CHECK(!fang_https_context(embedded, sizeof embedded, embedded, 1, &error) && error == INVALID);
    CHECK(!fang_https_context(embedded, 1, embedded, sizeof embedded, &error) && error == INVALID);
}

static void *close_borrowed(void *p) {
    fang_https_session_close(*(const uint64_t *)p);
    return NULL;
}

static void check_sessions(void) {
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    int client = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in local = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    socklen_t len = sizeof local;
    CHECK(listener >= 0 && client >= 0 && !connected_socket(client));
    CHECK(bind(listener, (struct sockaddr *)&local, len) == 0 && listen(listener, 1) == 0);
    CHECK(getsockname(listener, (struct sockaddr *)&local, &len) == 0);
    CHECK(connect(client, (struct sockaddr *)&local, len) == 0);
    int server = accept(listener, NULL, NULL);
    CHECK(server >= 0 && !connected_socket(server));
    int flags = fcntl(server, F_GETFL);
    CHECK(flags >= 0 && fcntl(server, F_SETFL, flags | O_NONBLOCK) == 0 && connected_socket(server));

    /* No certificate is needed for registry operations. SSL_new must pin
     * the admitted generation, including through a concurrent close. */
    contexts = calloc(1, sizeof *contexts);
    CHECK(contexts);
    contexts->ctx = SSL_CTX_new(TLS_server_method());
    CHECK(contexts->ctx && configure(contexts->ctx));
    CHECK(SSL_CTX_get_num_tickets(contexts->ctx) == 0 && SSL_CTX_get_max_early_data(contexts->ctx) == 0);
    CHECK(SSL_CTX_get_session_cache_mode(contexts->ctx) == SSL_SESS_CACHE_OFF);
    contexts->id = ++last_id;
    uint64_t generation = contexts->id;
    int32_t error;
    CHECK(!fang_https_session(0, server, &error) && error == INVALID);
    uint64_t id = fang_https_session(generation, server, &error);
    CHECK(id > generation && error == 0);
    session *held = acquire(id);
    CHECK(held && !acquire(id));
    pthread_t thread;
    CHECK(pthread_create(&thread, NULL, close_borrowed, &id) == 0);
    CHECK(pthread_join(thread, NULL) == 0 && held->closing && !acquire(id));
    release(held, false);
    CHECK(!sessions && !acquire(id) && connected_socket(server));
    fang_https_session_close(id);
    last_id = UINT64_MAX - 1;
    id = fang_https_session(generation, server, &error);
    CHECK(id == UINT64_MAX && error == 0);
    CHECK(!fang_https_session(generation, server, &error) && error == FAILURE && last_id == UINT64_MAX);
    fang_https_context_close(generation);
    CHECK(!contexts && !fang_https_session(generation, server, &error) && error == INVALID);
    held = acquire(id);
    CHECK(held && SSL_get_SSL_CTX(held->ssl));
    held->established = true;
    release(held, false);
    const uint8_t bytes[] = "data";
    CHECK(fang_https_write(id, bytes, 4, 10) == 2);
    write_delay = 10;
    CHECK(fang_https_write(id, bytes, 4, 10) == TIMEOUT && !sessions);
    CHECK(fang_https_write(id, bytes, 4, 10) == INVALID && connected_socket(server));
    CHECK(!close(server) && !close(client) && !close(listener));
}

int main(void) {
    check_time();
    check_alpn();
    check_pem();
    check_sessions();
    return 0;
}
