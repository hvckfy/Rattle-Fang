#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <openssl/err.h>
#include <openssl/pem.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#include <fang_openssl_backend/tls_profile.h>

#if OPENSSL_VERSION_MAJOR != 3
#error OpenSSL 3 required
#endif

enum {
    INVALID = -1,
    TIMEOUT = -2,
    VERIFY = -3,
    PROTOCOL = -4,
    FAILURE = -5,
    RETRY_READ = -6,
    RETRY_WRITE = -7,
    MAX_PEM_BYTES = 1048576,
    MAX_KEY_BYTES = 65536,
    MAX_CHAIN = 16,
    MAX_CHUNK = 1048576
};
#define MAX_TIMEOUT_MS UINT64_C(86400000)

// Only the opt-in readiness owner passes zero. It checks an absolute budget
// outside the shim and asks for one OpenSSL attempt without a poll.
static bool deadline(uint64_t ms, uint64_t *end) {
    if (ms == 0) { *end = 0; return true; }
    struct timespec now;
    if (ms > MAX_TIMEOUT_MS || clock_gettime(CLOCK_MONOTONIC, &now) != 0) return false;
    const uint64_t start = (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
    if (start > UINT64_MAX - ms) return false;
    *end = start + ms;
    return true;
}

static int remaining(uint64_t end) {
    if (!end) return 1;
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
    if (!end) return events == POLLIN ? RETRY_READ : RETRY_WRITE;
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

// ALPN selection is exact. A nonempty incompatible list fails the handshake;
// without the extension OpenSSL does not call this callback, allowing HTTP/1.1.
static int select_http1(SSL *ssl, const unsigned char **out, unsigned char *outlen,
                        const unsigned char *in, unsigned int inlen, void *arg) {
    (void)ssl;
    (void)arg;
    const unsigned char *selected = NULL;
    unsigned int pos = 0;
    while (pos < inlen) {
        unsigned int n = in[pos++];
        if (!n || n > inlen - pos) return SSL_TLSEXT_ERR_ALERT_FATAL;
        if (n == 8 && memcmp(in + pos, "http/1.1", 8) == 0) selected = in + pos;
        pos += n;
    }
    if (!selected) return SSL_TLSEXT_ERR_ALERT_FATAL;
    *out = selected;
    *outlen = 8;
    return SSL_TLSEXT_ERR_OK;
}

static bool configure(SSL_CTX *ctx) {
    const uint64_t permissive = SSL_OP_IGNORE_UNEXPECTED_EOF |
        SSL_OP_ALLOW_UNSAFE_LEGACY_RENEGOTIATION | SSL_OP_LEGACY_SERVER_CONNECT |
        SSL_OP_NO_EXTENDED_MASTER_SECRET | SSL_OP_NO_ENCRYPT_THEN_MAC | SSL_OP_ALLOW_NO_DHE_KEX;
    const uint64_t required = SSL_OP_NO_RENEGOTIATION | SSL_OP_NO_COMPRESSION | SSL_OP_NO_TICKET;
    if (!fang_profile_server(ctx) ||
        SSL_CTX_set_max_early_data(ctx, 0) != 1 || SSL_CTX_set_num_tickets(ctx, 0) != 1) return false;
    SSL_CTX_set_verify(ctx, SSL_VERIFY_NONE, NULL); // No client certificate authentication in this slice.
    if (SSL_CTX_get_security_level(ctx) < 2) SSL_CTX_set_security_level(ctx, 2);
    SSL_CTX_clear_options(ctx, permissive);
    const uint64_t options = SSL_CTX_set_options(ctx, required);
    if ((options & permissive) || (options & required) != required) return false;
    SSL_CTX_set_session_cache_mode(ctx, SSL_SESS_CACHE_OFF);
    if (!fang_profile_limit_certificate_list(ctx, 262144)) return false;
    SSL_CTX_set_alpn_select_cb(ctx, select_http1, NULL);
    return true;
}

static bool white(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

// BIO_new_mem_buf borrows its caller's memory. These helpers never retain a BIO
// or a pointer to the supplied slices after the context creation call.
static bool skip_white(BIO *bio) {
    for (;;) {
        char *data = NULL;
        long n = BIO_get_mem_data(bio, &data);
        if (n < 0) return false;
        unsigned char discarded[256];
        int skip = 0;
        while (skip < n && skip < (int)sizeof discarded && white((unsigned char)data[skip])) ++skip;
        if (!skip) return true;
        if (BIO_read(bio, discarded, skip) != skip) return false;
    }
}

// Read exactly one bounded, headerless PEM block. OpenSSL's generic PEM reader
// can skip unrecognized prefixes, so identify and validate the framing first.
static bool pem_block(BIO *bio, const char *begin, const char *end,
                      unsigned char **der, long *der_len) {
    char *data = NULL;
    long pending = BIO_get_mem_data(bio, &data);
    if (pending <= 0) return false;
    size_t n = (size_t)pending, pos = 0, lines = 0;
    bool complete = false;
    while (pos < n) {
        size_t start = pos;
        while (pos < n && data[pos] != '\n') ++pos;
        size_t length = pos - start;
        if (length && data[start + length - 1] == '\r') --length;
        if (pos < n) ++pos;
        if (!lines) {
            if (length != strlen(begin) || memcmp(data + start, begin, length) != 0) return false;
        } else if (length == strlen(end) && memcmp(data + start, end, length) == 0) {
            if (lines < 2) return false;
            complete = true;
            break;
        } else {
            if (!length) return false;
            for (size_t i = 0; i < length; ++i) {
                unsigned char c = (unsigned char)data[start + i];
                if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
                      (c >= '0' && c <= '9') || c == '+' || c == '/' || c == '=')) return false;
            }
        }
        ++lines;
    }
    if (!complete) return false;
    BIO *block = BIO_new_mem_buf(data, (int)pos);
    if (!block) return false;
    char *name = NULL, *header = NULL;
    bool ok = PEM_read_bio(block, &name, &header, der, der_len) == 1 &&
              header && !*header && *der && *der_len > 0;
    BIO_free(block);
    OPENSSL_free(name);
    OPENSSL_free(header);
    if (ok) {
        unsigned char discard[256];
        size_t left = pos;
        while (left) {
            int take = left > sizeof discard ? (int)sizeof discard : (int)left;
            if (BIO_read(bio, discard, take) != take) { ok = false; break; }
            left -= (size_t)take;
        }
    }
    return ok;
}

static bool valid_dates(X509 *cert) {
    return X509_cmp_current_time(X509_get0_notBefore(cert)) < 0 &&
           X509_cmp_current_time(X509_get0_notAfter(cert)) > 0;
}

static bool load_chain(SSL_CTX *ctx, const uint8_t *bytes, size_t len) {
    BIO *bio = BIO_new_mem_buf(bytes, (int)len);
    if (!bio) return false;
    X509 *previous = NULL;
    bool ok = false;
    unsigned int count = 0, subordinate_cas = 0;
    for (;;) {
        if (!skip_white(bio)) goto done;
        if (BIO_ctrl_pending(bio) == 0) { ok = count > 0; break; }
        if (count == MAX_CHAIN) goto done;
        unsigned char *der = NULL;
        long len_der = 0;
        bool pem_ok = pem_block(bio, "-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----", &der, &len_der);
        const unsigned char *cursor = der;
        X509 *cert = pem_ok ? d2i_X509(NULL, &cursor, len_der) : NULL;
        bool consumed = cert && cursor == der + len_der;
        OPENSSL_free(der);
        if (!consumed) { X509_free(cert); goto done; }
        bool accepted = valid_dates(cert) && !(X509_get_extension_flags(cert) & EXFLAG_INVALID);
        if (accepted && !count) {
            // All configured signing suites require a signing-capable leaf.
            accepted = X509_check_ca(cert) == 0 &&
                       X509_check_purpose(cert, X509_PURPOSE_SSL_SERVER, 0) == 1 &&
                       (X509_get_ext_by_NID(cert, NID_key_usage, -1) < 0 ||
                        (X509_get_key_usage(cert) & KU_DIGITAL_SIGNATURE)) &&
                       SSL_CTX_use_certificate(ctx, cert) == 1;
        } else if (accepted) {
            EVP_PKEY *pubkey = X509_get_pubkey(cert);
            BASIC_CONSTRAINTS *constraints = X509_get_ext_d2i(cert, NID_basic_constraints, NULL, NULL);
            long pathlen = X509_get_pathlen(cert);
            accepted = constraints && constraints->ca && X509_check_ca(cert) == 1 &&
                       X509_check_purpose(cert, X509_PURPOSE_SSL_SERVER, 1) == 1 &&
                       (pathlen < 0 || (unsigned long)pathlen >= subordinate_cas) &&
                       pubkey && X509_check_issued(cert, previous) == X509_V_OK &&
                       X509_verify(previous, pubkey) == 1 && SSL_CTX_add1_chain_cert(ctx, cert) == 1;
            BASIC_CONSTRAINTS_free(constraints);
            EVP_PKEY_free(pubkey);
            if (X509_NAME_cmp(X509_get_subject_name(cert), X509_get_issuer_name(cert)) != 0) ++subordinate_cas;
        }
        if (!accepted) { X509_free(cert); goto done; }
        X509_free(previous);
        previous = cert;
        ++count;
    }
done:
    X509_free(previous);
    BIO_free(bio);
    return ok;
}

static bool load_key(SSL_CTX *ctx, const uint8_t *bytes, size_t len) {
    BIO *bio = BIO_new_mem_buf(bytes, (int)len);
    if (!bio) return false;
    bool ok = false;
    EVP_PKEY *key = NULL;
    EVP_PKEY_CTX *check = NULL;
    PKCS8_PRIV_KEY_INFO *info = NULL;
    unsigned char *der = NULL;
    long der_len = 0;
    // Accept exactly one unencrypted PKCS#8 private key. No password callback,
    // implicit alternate key decoding, or foreign filesystem access.
    if (!skip_white(bio) || !pem_block(bio, "-----BEGIN PRIVATE KEY-----", "-----END PRIVATE KEY-----", &der, &der_len) ||
        !skip_white(bio) || BIO_ctrl_pending(bio) != 0) goto done;
    const unsigned char *cursor = der;
    info = d2i_PKCS8_PRIV_KEY_INFO(NULL, &cursor, der_len);
    if (!info || cursor != der + der_len) goto done;
    key = EVP_PKCS82PKEY(info);
    if (key) check = EVP_PKEY_CTX_new_from_pkey(NULL, key, NULL);
    ok = check && EVP_PKEY_pairwise_check(check) == 1 &&
         SSL_CTX_use_PrivateKey(ctx, key) == 1 && SSL_CTX_check_private_key(ctx) == 1;
done:
    EVP_PKEY_CTX_free(check);
    EVP_PKEY_free(key);
    PKCS8_PRIV_KEY_INFO_free(info);
    if (der_len > 0) OPENSSL_clear_free(der, (size_t)der_len);
    else OPENSSL_free(der);
    BIO_free(bio);
    return ok;
}

// Numeric context/session handles are never reused. The registry lock protects
// membership and a single borrow flag, never network I/O. SSL_new retains a
// reference to its immutable SSL_CTX, so releasing an older certificate generation
// cannot invalidate an admitted session.
enum { H2_READ_BYTES = 4096, H2_WRITE_BYTES = 16384, H2_WANT_READ = -6, H2_WANT_WRITE = -7,
       H2_TRANSPORT_UNAVAILABLE = -8 };
typedef struct h2_stage {
    unsigned char input[H2_READ_BYTES], output[H2_WRITE_BYTES];
    size_t input_next, input_end, output_len;
    bool read_needs_write, peer_closed, shutting_down;
} h2_stage;

typedef struct context {
    bool h2;
    uint64_t id;
    SSL_CTX *ctx;
    struct context *next;
} context;

typedef struct session {
    uint64_t id;
    SSL *ssl;
    int fd;
    h2_stage *h2; /* never allocated on the HTTP/1 path */
    bool busy;
    bool closing;
    bool established;
    struct session *next;
} session;

static pthread_mutex_t registry_lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t last_id = 0;
static context *contexts = NULL;
static session *sessions = NULL;
static uint64_t live_h2 = 0; /* protected by registry_lock */

#if defined(FANG_HTTPS_H2)
#include <openssl/bio.h>
/* An application-owned, loopback-or-network connected nonblocking socket.
 * Exactly one SSL adopts this BIO. Its only fd operations are recv/send,
 * never close, dup, shutdown, fcntl or any changes to signal disposition. */
typedef struct h2_socket {
    int fd;
    bool eof;
} h2_socket;

static BIO_METHOD *h2_socket_method;
static pthread_once_t h2_socket_once = PTHREAD_ONCE_INIT;

static int h2_socket_create(BIO *bio) {
    BIO_set_data(bio, NULL);
    BIO_set_init(bio, 0);
    BIO_set_shutdown(bio, BIO_NOCLOSE);
    return 1;
}

static int h2_socket_destroy(BIO *bio) {
    if (!bio) return 0;
    free(BIO_get_data(bio));
    BIO_set_data(bio, NULL);
    BIO_set_init(bio, 0);
    BIO_set_shutdown(bio, BIO_NOCLOSE);
    return 1;
}

static bool h2_socket_retry(int error) {
    return error == EAGAIN || error == EWOULDBLOCK || error == EINTR;
}

static int h2_socket_read(BIO *bio, char *out, int length) {
    BIO_clear_retry_flags(bio);
    h2_socket *socket = BIO_get_data(bio);
    if (!socket || !BIO_get_init(bio) || !out || length < 0) { errno = EINVAL; return -1; }
    errno = 0;
    if (!length || socket->eof) return 0;
    ssize_t n = recv(socket->fd, out, (size_t)length, 0);
    int saved = errno;
    if (n == 0) socket->eof = true;
    if (n < 0 && h2_socket_retry(saved)) BIO_set_retry_read(bio);
    errno = saved;
    return (int)n; /* recv cannot exceed the positive int request */
}

static int h2_socket_write(BIO *bio, const char *input, int length) {
    BIO_clear_retry_flags(bio);
    h2_socket *socket = BIO_get_data(bio);
    if (!socket || !BIO_get_init(bio) || !input || length < 0) { errno = EINVAL; return -1; }
    errno = 0;
    if (!length) return 0;
    ssize_t n = send(socket->fd, input, (size_t)length, MSG_NOSIGNAL);
    int saved = errno;
    if (n < 0 && h2_socket_retry(saved)) BIO_set_retry_write(bio);
    if (n == 0) { errno = EIO; return -1; }
    errno = saved;
    return (int)n;
}

static long h2_socket_ctrl(BIO *bio, int command, long number, void *pointer) {
    h2_socket *socket = BIO_get_data(bio);
    switch (command) {
        case BIO_CTRL_FLUSH: return socket && BIO_get_init(bio) ? 1 : 0;
        case BIO_CTRL_PENDING:
        case BIO_CTRL_WPENDING: return 0; /* no native buffering */
        case BIO_CTRL_EOF: return socket && socket->eof ? 1 : 0;
        case BIO_CTRL_GET_CLOSE: return BIO_NOCLOSE;
        case BIO_CTRL_SET_CLOSE: return number == BIO_NOCLOSE ? 1 : 0;
        case BIO_C_GET_FD:
            if (!socket || !BIO_get_init(bio)) return -1;
            if (pointer) *(int *)pointer = socket->fd;
            return socket->fd;
        default: return 0; /* includes replace-fd, duplicate, KTLS and offload */
    }
}

static void h2_socket_initialize(void) {
    int type = BIO_get_new_index();
    if (type < 0) return;
    BIO_METHOD *method = BIO_meth_new(type | BIO_TYPE_SOURCE_SINK | BIO_TYPE_DESCRIPTOR,
                                      "fang h2 nonowning TCP");
    if (!method) return;
    if (!BIO_meth_set_create(method, h2_socket_create) ||
        !BIO_meth_set_destroy(method, h2_socket_destroy) ||
        !BIO_meth_set_read(method, h2_socket_read) ||
        !BIO_meth_set_write(method, h2_socket_write) ||
        !BIO_meth_set_ctrl(method, h2_socket_ctrl)) {
        BIO_meth_free(method);
        return;
    }
    /* Immutable and shared for process lifetime; no races with live SSLs. */
    h2_socket_method = method;
}
static bool h2_transport_available(void) {
    return pthread_once(&h2_socket_once, h2_socket_initialize) == 0 && h2_socket_method != NULL;
}
static bool h2_bind_transport(SSL *ssl, int fd) {
    if (!h2_transport_available() || SSL_get_rbio(ssl) || SSL_get_wbio(ssl) || !connected_socket(fd))
        return false;
    BIO *bio = BIO_new(h2_socket_method);
    if (!bio) return false;
    h2_socket *socket = calloc(1, sizeof *socket);
    if (!socket) { BIO_free(bio); return false; }
    socket->fd = fd;
    BIO_set_data(bio, socket);
    BIO_set_init(bio, 1);
    /* Both previous BIOs are NULL. SSL_set_bio adopts the one reference
     * for the matching rbio/wbio pair; only SSL_free will release it. */
    SSL_set_bio(ssl, bio, bio);
    return SSL_get_rbio(ssl) == bio && SSL_get_wbio(ssl) == bio;
}
#else
static bool h2_transport_available(void) { return false; }
static bool h2_bind_transport(SSL *ssl, int fd) { (void)ssl; (void)fd; return false; }
#endif

static int select_h2(SSL *ssl, const unsigned char **out, unsigned char *outlen,
                     const unsigned char *in, unsigned int inlen, void *arg) {
    (void)ssl; (void)arg;
    const unsigned char *match = NULL;
    for (unsigned int p = 0; p < inlen;) {
        unsigned int n = in[p++];
        if (!n || n > inlen - p) return SSL_TLSEXT_ERR_ALERT_FATAL;
        if (n == 2 && memcmp(in + p, "h2", 2) == 0) match = in + p;
        p += n;
    }
    if (!match) return SSL_TLSEXT_ERR_ALERT_FATAL;
    *out = match; *outlen = 2;
    return SSL_TLSEXT_ERR_OK;
}

/* Return a bit for each exact TLS wire suite (1.2 ECDHE/AEAD, or the three
 * existing classical TLS 1.3 suites). Cipher names never determine admission. */
static unsigned h2_suite_bit(const SSL_CIPHER *suite) {
    if (!suite) return 0;
    switch (SSL_CIPHER_get_protocol_id(suite)) {
        case 0xc02b: return 1u << 0; case 0xc02c: return 1u << 1;
        case 0xc02f: return 1u << 2; case 0xc030: return 1u << 3;
        case 0xcca8: return 1u << 4; case 0xcca9: return 1u << 5;
        case 0x1301: return 1u << 6; case 0x1302: return 1u << 7;
        case 0x1303: return 1u << 8;
        default: return 0;
    }
}

static unsigned h2_original_suites(SSL_CTX *ctx) {
    const STACK_OF(SSL_CIPHER) *suites = SSL_CTX_get_ciphers(ctx);
    unsigned mask = 0;
    if (suites) for (int i = 0; i < sk_SSL_CIPHER_num(suites); ++i)
        mask |= h2_suite_bit(sk_SSL_CIPHER_value(suites, i));
    return mask;
}

static bool h2_configure(SSL_CTX *ctx, unsigned original) {
    char v12[512] = "", v13[256] = "";
    size_t n12 = 0, n13 = 0;
    int low = 0, high = 0;
    const STACK_OF(SSL_CIPHER) *suites = SSL_CTX_get_ciphers(ctx);
    if (!suites || !fang_profile_bounds(ctx, &low, &high)) return false;
    for (int i = 0; i < sk_SSL_CIPHER_num(suites); ++i) {
        const SSL_CIPHER *c = sk_SSL_CIPHER_value(suites, i);
        unsigned bit = h2_suite_bit(c);
        if (!(bit & original)) continue;
        const char *name = SSL_CIPHER_get_name(c);
        if (bit < (1u << 6)) {
            if (!fang_profile_append_cipher(v12, sizeof v12, &n12, name)) return false;
        } else if (!fang_profile_append_cipher(v13, sizeof v13, &n13, name)) return false;
    }
    if (!n12 && low < TLS1_3_VERSION) low = TLS1_3_VERSION;
    if (!n13 && high > TLS1_2_VERSION) high = TLS1_2_VERSION;
    if (low > high || (low == TLS1_2_VERSION && SSL_CTX_set_cipher_list(ctx, v12) != 1)
        || (high == TLS1_3_VERSION && SSL_CTX_set_ciphersuites(ctx, v13) != 1)
        || !fang_profile_apply_bounds(ctx, low, high)) return false;
    /* The custom socket has no KTLS/offload control or foreign async completion. */
    const uint64_t disabled = SSL_OP_ENABLE_KTLS;
    if (SSL_CTX_clear_options(ctx, disabled) & disabled) return false;
    SSL_CTX_set_quiet_shutdown(ctx, 0);
    SSL_CTX_set_alpn_select_cb(ctx, select_h2, NULL);
    return SSL_CTX_get_quiet_shutdown(ctx) == 0;
}

static uint64_t make_context(bool h2, const uint8_t *chain, size_t chain_len,
                             const uint8_t *key, size_t key_len, int32_t *error) {
    *error = INVALID;
    if (!chain || !key || !chain_len || !key_len ||
        chain_len > MAX_PEM_BYTES || key_len > MAX_KEY_BYTES ||
        memchr(chain, 0, chain_len) || memchr(key, 0, key_len)) return 0;
    if (h2 && !h2_transport_available()) { *error = H2_TRANSPORT_UNAVAILABLE; return 0; }
    *error = FAILURE;
    SSL_CTX *ctx = SSL_CTX_new(TLS_server_method());
    if (!ctx) return 0;
    uint64_t id = 0;
    unsigned original = h2 ? h2_original_suites(ctx) : 0;
    if (!configure(ctx) || (h2 && !h2_configure(ctx, original))) goto done;
    *error = VERIFY;
    if (!load_chain(ctx, chain, chain_len) || !load_key(ctx, key, key_len)) goto done;
    *error = FAILURE;
    context *entry = calloc(1, sizeof *entry);
    if (!entry) goto done;
    entry->ctx = ctx;
    entry->h2 = h2;
    pthread_mutex_lock(&registry_lock);
    if (last_id != UINT64_MAX) {
        entry->id = ++last_id;
        entry->next = contexts;
        contexts = entry;
        id = entry->id;
    }
    pthread_mutex_unlock(&registry_lock);
    if (id) { ctx = NULL; *error = 0; }
    else free(entry);
done:
    SSL_CTX_free(ctx);
    ERR_clear_error();
    return id;
}

uint64_t fang_https_context(const uint8_t *chain, size_t n, const uint8_t *key, size_t k, int32_t *error) {
    return make_context(false, chain, n, key, k, error);
}
#if defined(FANG_HTTPS_H2)
uint64_t fang_https_context_alpn_h2(const uint8_t *chain, size_t n, const uint8_t *key, size_t k, int32_t *error) {
    return make_context(true, chain, n, key, k, error);
}
#endif

void fang_https_context_close(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    context **link = &contexts;
    while (*link && (*link)->id != id) link = &(*link)->next;
    context *entry = *link;
    if (entry) *link = entry->next;
    pthread_mutex_unlock(&registry_lock);
    if (entry) { SSL_CTX_free(entry->ctx); free(entry); }
}

uint64_t fang_https_session(uint64_t context_id, int32_t fd, int32_t *error) {
    *error = INVALID;
    if (!connected_socket(fd)) return 0;
    pthread_mutex_lock(&registry_lock);
    context *ctx = contexts;
    while (ctx && ctx->id != context_id) ctx = ctx->next;
    bool h2 = ctx && ctx->h2;
    SSL *ssl = ctx ? SSL_new(ctx->ctx) : NULL;
    pthread_mutex_unlock(&registry_lock);
    if (!ssl) return 0;
    *error = FAILURE;
    // Both paths retain the caller-owned fd; H2 never enters SSL_set_fd.
    if (h2 ? !h2_bind_transport(ssl, fd) : SSL_set_fd(ssl, fd) != 1) { SSL_free(ssl); return 0; }
    if (h2) {
        long required = SSL_MODE_ENABLE_PARTIAL_WRITE | SSL_MODE_AUTO_RETRY;
        SSL_clear_mode(ssl, SSL_MODE_ASYNC | SSL_MODE_ACCEPT_MOVING_WRITE_BUFFER);
        SSL_set_read_ahead(ssl, 0);
        if ((SSL_set_mode(ssl, required) & required) != required || SSL_get_read_ahead(ssl) != 0 ||
            (SSL_get_mode(ssl) & (SSL_MODE_ASYNC | SSL_MODE_ACCEPT_MOVING_WRITE_BUFFER))) {
            SSL_free(ssl); return 0;
        }
    } else SSL_set_mode(ssl, SSL_MODE_ENABLE_PARTIAL_WRITE);
    session *entry = calloc(1, sizeof *entry);
    if (!entry) { SSL_free(ssl); return 0; }
    if (h2 && !(entry->h2 = calloc(1, sizeof *entry->h2))) { SSL_free(ssl); free(entry); return 0; }
    entry->ssl = ssl;
    entry->fd = fd;
    uint64_t id = 0;
    pthread_mutex_lock(&registry_lock);
    bool duplicate = false;
    if (h2 || live_h2 != 0) for (session *p = sessions; p; p = p->next) {
        if (p->fd == fd && (h2 || p->h2)) { duplicate = true; break; }
    }
    if (!duplicate && last_id != UINT64_MAX) {
        entry->id = ++last_id;
        entry->next = sessions;
        sessions = entry;
        if (h2) ++live_h2;
        id = entry->id;
    }
    pthread_mutex_unlock(&registry_lock);
    if (!id) { SSL_free(ssl); free(entry->h2); free(entry); }
    else *error = 0;
    ERR_clear_error();
    return id;
}

static session *acquire(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    session *entry = sessions;
    while (entry && entry->id != id) entry = entry->next;
    if (entry && !entry->busy && !entry->closing) entry->busy = true;
    else entry = NULL;
    pthread_mutex_unlock(&registry_lock);
    return entry;
}

static void remove_locked(session *entry) {
    session **link = &sessions;
    while (*link && *link != entry) link = &(*link)->next;
    if (*link) { *link = entry->next; if (entry->h2) --live_h2; }
}

static void destroy(session *entry) {
    SSL_free(entry->ssl);
    if (entry->h2) { OPENSSL_cleanse(entry->h2, sizeof *entry->h2); free(entry->h2); }
    free(entry);
}

static void release(session *entry, bool failed) {
    pthread_mutex_lock(&registry_lock);
    entry->busy = false;
    bool discard = entry->closing || failed;
    if (discard) remove_locked(entry);
    pthread_mutex_unlock(&registry_lock);
    if (discard) destroy(entry);
}

void fang_https_session_close(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    session *entry = sessions;
    while (entry && entry->id != id) entry = entry->next;
    if (!entry) { pthread_mutex_unlock(&registry_lock); return; }
    if (entry->busy) {
        entry->closing = true;
        pthread_mutex_unlock(&registry_lock);
        return;
    }
    remove_locked(entry);
    pthread_mutex_unlock(&registry_lock);
    destroy(entry);
}

static bool retry(int32_t result) {
    return result == RETRY_READ || result == RETRY_WRITE;
}

static session *acquire_mode(uint64_t id, bool h2) {
    session *s = acquire(id);
    if (s && (s->h2 != NULL) != h2) { release(s, false); return NULL; }
    return s;
}

int32_t fang_https_handshake(uint64_t id, uint64_t timeout_ms) {
    uint64_t end;
    if (!deadline(timeout_ms, &end)) return INVALID;
    session *entry = acquire_mode(id, false);
    if (!entry) return INVALID;
    int32_t result = PROTOCOL;
    if (entry->established) goto done;
    for (;;) {
        int left = remaining(end);
        if (left < 0) { result = left; break; }
        ERR_clear_error();
        int n = SSL_accept(entry->ssl);
        if (n == 1) {
            left = remaining(end);
            if (left < 0) { result = left; break; }
            const unsigned char *protocol = NULL;
            unsigned int len = 0;
            SSL_get0_alpn_selected(entry->ssl, &protocol, &len);
            if (len && (len != 8 || memcmp(protocol, "http/1.1", 8) != 0)) break;
            entry->established = true;
            result = 0;
            break;
        }
        int how = SSL_get_error(entry->ssl, n);
        int waited = wait_socket(entry->fd, how, end);
        if (waited < 0) { result = waited; break; }
    }
done:
    ERR_clear_error();
    release(entry, result < 0 && !retry(result));
    return result;
}

static int32_t transfer(uint64_t id, uint8_t *out, const uint8_t *in,
                        size_t len, uint64_t timeout_ms) {
    uint64_t end;
    if (!deadline(timeout_ms, &end) || len > MAX_CHUNK || (!out && !in && len)) return INVALID;
    if (!len) {
        /* Retain the old zero-length no-op except on a live H2 session. */
        pthread_mutex_lock(&registry_lock);
        session *located = sessions;
        while (located && located->id != id) located = located->next;
        bool wrong_mode = located && located->h2;
        pthread_mutex_unlock(&registry_lock);
        return wrong_mode ? INVALID : 0;
    }
    session *entry = acquire_mode(id, false);
    if (!entry) return INVALID;
    int32_t result = PROTOCOL;
    if (!entry->established) goto done;
    for (;;) {
        int left = remaining(end);
        if (left < 0) { result = left; break; }
        size_t count = 0;
        ERR_clear_error();
        int n = out ? SSL_read_ex(entry->ssl, out, len, &count)
                    : SSL_write_ex(entry->ssl, in, len, &count);
        if (n == 1) {
            int after = remaining(end);
            result = after < 0 ? after : (count > 0 && count <= len ? (int32_t)count : PROTOCOL);
            break;
        }
        int how = SSL_get_error(entry->ssl, n);
        if (out && how == SSL_ERROR_ZERO_RETURN) {
            int after = remaining(end);
            result = after < 0 ? after : 0;
            break;
        }
        int waited = wait_socket(entry->fd, how, end);
        if (waited < 0) { result = waited; break; }
    }
done:
    ERR_clear_error();
    release(entry, result < 0 && !retry(result));
    return result;
}

int32_t fang_https_read(uint64_t id, uint8_t *out, size_t len, uint64_t timeout_ms) {
    return transfer(id, out, NULL, len, timeout_ms);
}

int32_t fang_https_write(uint64_t id, const uint8_t *in, size_t len, uint64_t timeout_ms) {
    return transfer(id, NULL, in, len, timeout_ms);
}

// One-way close_notify: never wait for the peer after OpenSSL reports that
// the local notification was sent. The caller drops the session afterwards.
int32_t fang_https_shutdown(uint64_t id, uint64_t timeout_ms) {
    uint64_t end;
    if (!deadline(timeout_ms, &end)) return INVALID;
    session *entry = acquire_mode(id, false);
    if (!entry) return INVALID;
    int32_t result = PROTOCOL;
    if (!entry->established) goto done;
    for (;;) {
        int left = remaining(end);
        if (left < 0) { result = left; break; }
        ERR_clear_error();
        int n = SSL_shutdown(entry->ssl);
        if (n == 0 || n == 1) {
            int after = remaining(end);
            result = after < 0 ? after : 0;
            break;
        }
        int how = SSL_get_error(entry->ssl, n);
        int waited = wait_socket(entry->fd, how, end);
        if (waited < 0) { result = waited; break; }
    }
done:
    ERR_clear_error();
    // A one-step WANT is the only nonterminal shutdown result.
    release(entry, !retry(result));
    return result;
}

#if defined(FANG_HTTPS_H2)
/* Owner contract: one SSL operation, no poll, no blocking, and no use of
 * SSL_get_error after other OpenSSL calls or on a different thread. An
 * unexpected EOF and SSL_ERROR_SYSCALL are fatal, not clean close. */
static int32_t h2_outcome(int how) {
    if (how == SSL_ERROR_WANT_READ) return H2_WANT_READ;
    if (how == SSL_ERROR_WANT_WRITE) return H2_WANT_WRITE;
    return PROTOCOL;
}
static bool h2_fatal(int32_t n) { return n < 0 && n != H2_WANT_READ && n != H2_WANT_WRITE; }
static int32_t h2_finish(session *s, int32_t n) {
    ERR_clear_error();
    release(s, h2_fatal(n));
    return n;
}
static bool h2_negotiated(SSL *ssl) {
    const unsigned char *selected = NULL;
    unsigned int length = 0;
    SSL_get0_alpn_selected(ssl, &selected, &length);
    if (!selected || length != 2 || memcmp(selected, "h2", 2) != 0 ||
        SSL_session_reused(ssl) || SSL_get_current_compression(ssl) != NULL) return false;
    unsigned bit = h2_suite_bit(SSL_get_current_cipher(ssl));
    int version = SSL_version(ssl);
    return bit && ((version == TLS1_2_VERSION && bit < (1u << 6)) ||
                   (version == TLS1_3_VERSION && bit >= (1u << 6)));
}

int32_t fang_https_handshake_step(uint64_t id) {
    session *s = acquire_mode(id, true);
    if (!s) return INVALID;
    if (s->established) return h2_finish(s, PROTOCOL);
    ERR_clear_error();
    int r = SSL_accept(s->ssl);
    if (r != 1) return h2_finish(s, h2_outcome(SSL_get_error(s->ssl, r)));
    if (!h2_negotiated(s->ssl)) return h2_finish(s, PROTOCOL);
    s->established = true;
    return h2_finish(s, 0);
}

/* Read into the same address/length on every call, even if a different
 * caller slice is offered after WANT. Retain surplus decrypted bytes within
 * the fixed stage. Neither consuming a slice nor pending() reads the socket. */
int32_t fang_https_read_step(uint64_t id, uint8_t *out, size_t length) {
    if (!out || !length || length > H2_READ_BYTES) return INVALID;
    session *s = acquire_mode(id, true);
    if (!s) return INVALID;
    h2_stage *st = s->h2;
    if (!s->established || st->output_len || st->shutting_down) return h2_finish(s, PROTOCOL);
    if (st->peer_closed) return h2_finish(s, 0);
    if (st->input_next == st->input_end) {
        size_t n = 0;
        ERR_clear_error();
        int r = SSL_read_ex(s->ssl, st->input, sizeof st->input, &n);
        if (r != 1) {
            int how = SSL_get_error(s->ssl, r);
            /* Once this read has needed outbound protocol work, a later
             * WANT_READ is the same exclusive continuation, not a new idle read. */
            if (how == SSL_ERROR_WANT_WRITE) st->read_needs_write = true;
            if (how == SSL_ERROR_ZERO_RETURN) {
                st->read_needs_write = false;
                st->peer_closed = true;
                return h2_finish(s, 0);
            }
            return h2_finish(s, h2_outcome(how));
        }
        st->read_needs_write = false;
        if (!n || n > sizeof st->input) return h2_finish(s, PROTOCOL);
        st->input_next = 0; st->input_end = n;
    }
    size_t take = st->input_end - st->input_next;
    if (take > length) take = length;
    memcpy(out, st->input + st->input_next, take);
    st->input_next += take;
    return h2_finish(s, (int32_t)take);
}

int32_t fang_https_write_step(uint64_t id, const uint8_t *in, size_t length) {
    if (!in || !length || length > H2_WRITE_BYTES) return INVALID;
    session *s = acquire_mode(id, true);
    if (!s) return INVALID;
    h2_stage *st = s->h2;
    if (!s->established || st->read_needs_write || st->shutting_down || st->peer_closed)
        return h2_finish(s, PROTOCOL);
    if (st->output_len) {
        if (length != st->output_len || memcmp(st->output, in, length) != 0)
            return h2_finish(s, PROTOCOL);
    } else {
        memcpy(st->output, in, length);
        st->output_len = length;
    }
    size_t n = 0;
    ERR_clear_error();
    int r = SSL_write_ex(s->ssl, st->output, st->output_len, &n);
    if (r != 1) return h2_finish(s, h2_outcome(SSL_get_error(s->ssl, r)));
    if (!n || n > st->output_len) return h2_finish(s, PROTOCOL);
    st->output_len = 0;
    return h2_finish(s, (int32_t)n);
}

int32_t fang_https_pending(uint64_t id) {
    session *s = acquire_mode(id, true);
    if (!s) return 0;
    h2_stage *st = s->h2;
    int32_t available = 0;
    if (s->established && !st->output_len && !st->shutting_down && !st->peer_closed && !st->read_needs_write)
        available = st->input_next < st->input_end || SSL_pending(s->ssl) > 0;
    release(s, false);
    return available;
}

int32_t fang_https_shutdown_step(uint64_t id) {
    session *s = acquire_mode(id, true);
    if (!s) return INVALID;
    h2_stage *st = s->h2;
    if (!s->established || st->output_len || st->read_needs_write) return h2_finish(s, PROTOCOL);
    st->shutting_down = true;
    ERR_clear_error();
    int r = SSL_shutdown(s->ssl);
    if (r < 0) return h2_finish(s, h2_outcome(SSL_get_error(s->ssl, r)));
    /* The pinned ordinary TLS engines return negative for blocked dispatch.
     * Zero is not success of a reciprocal shutdown; do not call SSL_get_error
     * on it. Wait for bounded reciprocal completion when flags/SSL_want on
     * a provider still indicate unfinished I/O. Never claim peer delivery. */
    if (r == 0) {
        if (SSL_want_write(s->ssl)) return h2_finish(s, H2_WANT_WRITE);
        if (SSL_want_read(s->ssl)) return h2_finish(s, H2_WANT_READ);
        if (!(SSL_get_shutdown(s->ssl) & SSL_SENT_SHUTDOWN)) return h2_finish(s, PROTOCOL);
    } else if (r != 1) return h2_finish(s, PROTOCOL);
    ERR_clear_error();
    release(s, true);
    return 0;
}

#endif /* FANG_HTTPS_H2 */
