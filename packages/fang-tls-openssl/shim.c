#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <openssl/crypto.h>
#include <openssl/err.h>
#include <openssl/evp.h>
#include <openssl/hmac.h>
#include <openssl/rand.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>

#if OPENSSL_VERSION_MAJOR != 3
#error OpenSSL 3 required
#endif

enum {
    INVALID = -1,
    TIMEOUT = -2,
    VERIFY = -3,
    PROTOCOL = -4,
    FAILURE = -5,
    MAX_BYTES = 1048576,
    MAX_CA_BYTES = 8388608,
    MAX_NAME = 253,
    MAX_PATH_BYTES = 4095,
    MAX_ITERATIONS = 1000000,
    MAX_CERT_LIST = 262144,
    MAX_CHAIN_DEPTH = 16,
    MIN_SECURITY_LEVEL = 2
};
#define MAX_TIMEOUT_MS UINT64_C(86400000)

static bool deadline(uint64_t ms, uint64_t *end) {
    struct timespec now;
    if (!ms || ms > MAX_TIMEOUT_MS || clock_gettime(CLOCK_MONOTONIC, &now) != 0) return false;
    const uint64_t start = (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
    if (start > UINT64_MAX - ms) return false;
    *end = start + ms;
    return true;
}

static int remaining(uint64_t end) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return FAILURE;
    const uint64_t current = (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
    if (current >= end) return TIMEOUT;
    const uint64_t left = end - current;
    return left > INT_MAX ? INT_MAX : (int)left;
}

static int wait_socket(int fd, int ssl_error, uint64_t end) {
    short events;
    if (ssl_error == SSL_ERROR_WANT_READ) events = POLLIN;
    else if (ssl_error == SSL_ERROR_WANT_WRITE) events = POLLOUT;
    else return PROTOCOL;
    for (;;) {
        int left = remaining(end);
        if (left < 0) return left;
        struct pollfd p = {fd, events, 0};
        int r = poll(&p, 1, left);
        if (r > 0) return p.revents & POLLNVAL ? FAILURE : 1;
        if (!r) return TIMEOUT;
        if (errno != EINTR) return FAILURE;
    }
}

static bool copy_cstr(char *out, size_t capacity, const uint8_t *input, size_t len) {
    if (!input || !len || len >= capacity || memchr(input, 0, len)) return false;
    memcpy(out, input, len);
    out[len] = '\0';
    return true;
}

// The socket stays owned by Rattle. SSL_set_fd creates a BIO with BIO_NOCLOSE.
// Only connected nonblocking stream sockets may enter the foreign boundary.
static bool connected_socket(int fd) {
    int flags = fcntl(fd, F_GETFL);
    int kind = 0;
    socklen_t len = sizeof kind;
    struct sockaddr_storage address;
    socklen_t addrlen = sizeof address;
    return flags >= 0 && (flags & O_NONBLOCK) &&
           getsockopt(fd, SOL_SOCKET, SO_TYPE, &kind, &len) == 0 &&
           kind == SOCK_STREAM &&
           getpeername(fd, (struct sockaddr *)&address, &addrlen) == 0 &&
           (address.ss_family == AF_INET || address.ss_family == AF_INET6);
}

// Open a bounded regular trust file before handing its stable descriptor to
// OpenSSL. This also rejects FIFOs/devices instead of blocking on them.
static bool load_ca(SSL_CTX *ctx, const char *path) {
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return false;
    struct stat st;
    char fdpath[64];
    int n = snprintf(fdpath, sizeof fdpath, "/proc/self/fd/%d", fd);
    bool ok = n > 0 && (size_t)n < sizeof fdpath &&
              fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
              st.st_size > 0 && st.st_size <= MAX_CA_BYTES &&
              SSL_CTX_load_verify_locations(ctx, fdpath, NULL) == 1;
    close(fd);
    return ok;
}

static bool dns_name(const char *name) {
    size_t label = 0;
    bool last_dash = false;
    for (const unsigned char *p = (const unsigned char *)name; *p; ++p) {
        const unsigned char c = *p;
        if (c == '.') {
            if (!label || last_dash) return false;
            label = 0;
            last_dash = false;
        } else {
            bool alnum = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9');
            if ((!alnum && c != '-') || (!label && c == '-') || ++label > 63) return false;
            last_dash = c == '-';
        }
    }
    return label > 0 && !last_dash;
}

static bool authenticate_name(SSL *ssl, const char *name) {
    unsigned char ip[16];
    if (inet_pton(AF_INET, name, ip) == 1 || inet_pton(AF_INET6, name, ip) == 1) {
        return X509_VERIFY_PARAM_set1_ip_asc(SSL_get0_param(ssl), name) == 1;
    }
    if (!dns_name(name)) return false;
    SSL_set_hostflags(ssl, X509_CHECK_FLAG_NO_PARTIAL_WILDCARDS | X509_CHECK_FLAG_NEVER_CHECK_SUBJECT);
    return SSL_set1_host(ssl, name) == 1 && SSL_set_tlsext_host_name(ssl, name) == 1;
}

// Do not export C pointers: every numeric handle is checked against this registry.
// The lock protects membership and a single borrow flag, never socket I/O.
// IDs are never reused; a stale identifier cannot operate on a new SSL object.
typedef struct session {
    uint64_t id;
    SSL *ssl;
    int fd;
    bool busy;
    bool closing;
    struct session *next;
} session;

static pthread_mutex_t registry_lock = PTHREAD_MUTEX_INITIALIZER;
static session *registry = NULL;
static uint64_t last_id = 0;

static void destroy(session *entry) {
    SSL_free(entry->ssl);
    free(entry);
}

static uint64_t register_session(SSL *ssl, int fd) {
    session *entry = calloc(1, sizeof *entry);
    if (!entry) return 0;
    entry->ssl = ssl;
    entry->fd = fd;
    pthread_mutex_lock(&registry_lock);
    if (last_id == UINT64_MAX) {
        pthread_mutex_unlock(&registry_lock);
        free(entry);
        return 0;
    }
    entry->id = ++last_id;
    entry->next = registry;
    registry = entry;
    uint64_t id = entry->id;
    pthread_mutex_unlock(&registry_lock);
    return id;
}

static session *acquire(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    session *entry = registry;
    while (entry && entry->id != id) entry = entry->next;
    if (entry && (!entry->busy && !entry->closing)) entry->busy = true;
    else entry = NULL;
    pthread_mutex_unlock(&registry_lock);
    return entry;
}

static void remove_locked(session *entry) {
    session **link = &registry;
    while (*link && *link != entry) link = &(*link)->next;
    if (*link) *link = entry->next;
}

static void release(session *entry, bool failed) {
    pthread_mutex_lock(&registry_lock);
    entry->busy = false;
    bool discard = entry->closing || failed;
    if (discard) remove_locked(entry);
    pthread_mutex_unlock(&registry_lock);
    if (discard) destroy(entry);
}

void fang_tls_close(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    session *entry = registry;
    while (entry && entry->id != id) entry = entry->next;
    if (!entry) {
        pthread_mutex_unlock(&registry_lock);
        return;
    }
    if (entry->busy) {
        entry->closing = true;
        pthread_mutex_unlock(&registry_lock);
        return;
    }
    remove_locked(entry);
    pthread_mutex_unlock(&registry_lock);
    destroy(entry);
}

uint64_t fang_tls_open(int32_t fd, const uint8_t *identity, size_t identity_len,
                       const uint8_t *ca_file, size_t ca_len, uint64_t timeout_ms, int32_t *error) {
    char name[MAX_NAME + 1], path[MAX_PATH_BYTES + 1];
    uint64_t end;
    *error = INVALID;
    if (!deadline(timeout_ms, &end) || !connected_socket(fd) ||
        !copy_cstr(name, sizeof name, identity, identity_len) ||
        !copy_cstr(path, sizeof path, ca_file, ca_len)) return 0;

    SSL_CTX *ctx = SSL_CTX_new(TLS_client_method());
    if (!ctx) { *error = FAILURE; return 0; }
    SSL *ssl = NULL;
    uint64_t id = 0;
    *error = FAILURE;
    if (SSL_CTX_set_min_proto_version(ctx, TLS1_2_VERSION) != 1 ||
        SSL_CTX_set_max_proto_version(ctx, TLS1_3_VERSION) != 1) goto done;
    SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
    SSL_CTX_set_security_level(ctx, MIN_SECURITY_LEVEL);
    SSL_CTX_set_options(ctx, SSL_OP_NO_RENEGOTIATION | SSL_OP_NO_COMPRESSION);
    SSL_CTX_set_session_cache_mode(ctx, SSL_SESS_CACHE_OFF);
    // Retain a modest bound on certificate-chain length in the peer handshake.
    SSL_CTX_set_verify_depth(ctx, MAX_CHAIN_DEPTH);
    SSL_CTX_set_max_cert_list(ctx, MAX_CERT_LIST);
    *error = VERIFY;
    if (!load_ca(ctx, path)) goto done;
    ssl = SSL_new(ctx);
    if (!ssl) { *error = FAILURE; goto done; }
    if (!authenticate_name(ssl, name)) goto done;
    if (SSL_set_fd(ssl, fd) != 1) { *error = FAILURE; goto done; }
    SSL_set_mode(ssl, SSL_MODE_ENABLE_PARTIAL_WRITE);
    for (;;) {
        int left = remaining(end);
        if (left < 0) { *error = left; goto done; }
        ERR_clear_error();
        int n = SSL_connect(ssl);
        if (n == 1) break;
        int how = SSL_get_error(ssl, n);
        if (SSL_get_verify_result(ssl) != X509_V_OK) { *error = VERIFY; goto done; }
        int waited = wait_socket(fd, how, end);
        if (waited < 0) { *error = waited; goto done; }
    }
    *error = VERIFY;
    if (!SSL_get0_peer_certificate(ssl) || SSL_get_verify_result(ssl) != X509_V_OK) goto done;
    int left = remaining(end);
    if (left < 0) { *error = left; goto done; }
    id = register_session(ssl, fd);
    if (id) { ssl = NULL; *error = 0; }
    else *error = FAILURE;
done:
    SSL_free(ssl);
    SSL_CTX_free(ctx);
    ERR_clear_error();
    return id;
}

static int32_t io_transfer(uint64_t id, uint8_t *out, const uint8_t *in,
                           size_t len, uint64_t timeout_ms) {
    uint64_t end;
    if (!deadline(timeout_ms, &end) || len > MAX_BYTES || (!out && !in && len)) return INVALID;
    if (!len) return 0;
    session *entry = acquire(id);
    if (!entry) return INVALID;
    int32_t result = FAILURE;
    for (;;) {
        int left = remaining(end);
        if (left < 0) { result = left; break; }
        size_t count = 0;
        ERR_clear_error();
        int r = out ? SSL_read_ex(entry->ssl, out, len, &count)
                    : SSL_write_ex(entry->ssl, in, len, &count);
        if (r == 1) {
            result = count > 0 && count <= len ? (int32_t)count : PROTOCOL;
            break;
        }
        int how = SSL_get_error(entry->ssl, r);
        if (out && how == SSL_ERROR_ZERO_RETURN) { result = 0; break; }
        int waited = wait_socket(entry->fd, how, end);
        if (waited < 0) { result = waited; break; }
    }
    ERR_clear_error();
    // In particular a timed-out SSL_write must not be retried with another
    // buffer. Permanently invalidate the session on every failed operation.
    release(entry, result < 0);
    return result;
}

int32_t fang_tls_read(uint64_t id, uint8_t *out, size_t len, uint64_t timeout_ms) {
    return io_transfer(id, out, NULL, len, timeout_ms);
}

int32_t fang_tls_write(uint64_t id, const uint8_t *in, size_t len, uint64_t timeout_ms) {
    return io_transfer(id, NULL, in, len, timeout_ms);
}

// All primitives use OpenSSL; length/cost checks are repeated at the FFI boundary.
static const unsigned char empty = 0;
static const unsigned char *non_null(const unsigned char *data, size_t len) {
    return len ? data : &empty;
}

bool fang_crypto_sha256(const uint8_t *data, size_t len, uint8_t *out, size_t out_len) {
    if (len > MAX_BYTES || out_len != 32 || !out) return false;
    unsigned int n = 0;
    bool ok = EVP_Digest(non_null(data, len), len, out, &n, EVP_sha256(), NULL) == 1 && n == 32;
    if (!ok) OPENSSL_cleanse(out, out_len);
    return ok;
}

bool fang_crypto_hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *data,
                             size_t len, uint8_t *out, size_t out_len) {
    if (key_len > MAX_BYTES || len > MAX_BYTES || out_len != 32 || !out) return false;
    unsigned int n = 0;
    bool ok = HMAC(EVP_sha256(), non_null(key, key_len), (int)key_len,
                   non_null(data, len), len, out, &n) != NULL && n == 32;
    if (!ok) OPENSSL_cleanse(out, out_len);
    return ok;
}

bool fang_crypto_pbkdf2_sha256(const uint8_t *password, size_t pass_len, const uint8_t *salt,
                               size_t salt_len, uint32_t iterations, uint8_t *out, size_t out_len) {
    if (pass_len > MAX_BYTES || salt_len > MAX_BYTES || out_len != 32 || !out ||
        !iterations || iterations > MAX_ITERATIONS) return false;
    bool ok = PKCS5_PBKDF2_HMAC((const char *)non_null(password, pass_len), (int)pass_len,
                              non_null(salt, salt_len), (int)salt_len, (int)iterations,
                              EVP_sha256(), 32, out) == 1;
    if (!ok) OPENSSL_cleanse(out, out_len);
    return ok;
}

bool fang_crypto_random_fill(uint8_t *out, size_t len) {
    if (len > MAX_BYTES) return false;
    if (!len) return true;
    bool ok = RAND_bytes(out, (int)len) == 1;
    if (!ok) OPENSSL_cleanse(out, len);
    return ok;
}

bool fang_crypto_constant_time_eq(const uint8_t *a, size_t a_len, const uint8_t *b, size_t b_len) {
    if (a_len != b_len || a_len > MAX_BYTES) return false;
    return !a_len || CRYPTO_memcmp(a, b, a_len) == 0;
}

void fang_crypto_cleanse(uint8_t *data, size_t len) {
    if (len) OPENSSL_cleanse(data, len);
}
