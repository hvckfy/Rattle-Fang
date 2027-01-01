/* Hosted-only probe appended to exact production shim by Bazel. This
 * exercises its private BIO/FFI path without exporting a diagnostic ABI. */
#include <arpa/inet.h>
#include <assert.h>
#include <signal.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/wait.h>

static void probe_nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL);
    assert(flags >= 0 && fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0);
}

static void probe_pair(int *server, int *client) {
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    assert(listener >= 0);
    struct sockaddr_in address = {0};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    assert(bind(listener, (struct sockaddr *)&address, sizeof address) == 0);
    assert(listen(listener, 1) == 0);
    socklen_t len = sizeof address;
    assert(getsockname(listener, (struct sockaddr *)&address, &len) == 0);
    *client = socket(AF_INET, SOCK_STREAM, 0);
    assert(*client >= 0 && connect(*client, (struct sockaddr *)&address, len) == 0);
    *server = accept(listener, NULL, NULL);
    assert(*server >= 0 && close(listener) == 0);
    probe_nonblocking(*server);
    probe_nonblocking(*client);
}

static void probe_default_sigpipe(void) {
    struct sigaction action = {0};
    action.sa_handler = SIG_DFL;
    assert(sigemptyset(&action.sa_mask) == 0);
    assert(sigaction(SIGPIPE, &action, NULL) == 0);
    sigset_t signals;
    assert(sigemptyset(&signals) == 0 && sigaddset(&signals, SIGPIPE) == 0);
    assert(pthread_sigmask(SIG_UNBLOCK, &signals, NULL) == 0);
}

static void probe_signal_unchanged(void) {
    struct sigaction action;
    sigset_t active;
    assert(sigaction(SIGPIPE, NULL, &action) == 0 && action.sa_handler == SIG_DFL);
    assert(pthread_sigmask(SIG_SETMASK, NULL, &active) == 0 && sigismember(&active, SIGPIPE) == 0);
}

static void probe_reset(int client, int server) {
    struct linger linger = {1, 0};
    assert(setsockopt(client, SOL_SOCKET, SO_LINGER, &linger, sizeof linger) == 0);
    assert(close(client) == 0);
    struct pollfd entry = {server, POLLIN | POLLOUT, 0};
    /* Wait explicitly for reset indication, not just ordinary writability. */
    for (unsigned i = 0; i < 1000; ++i) {
        assert(poll(&entry, 1, 1) >= 0);
        if (entry.revents & (POLLERR | POLLHUP)) return;
        struct timespec delay = {0, 1000000};
        nanosleep(&delay, NULL);
    }
    assert(!"TCP reset not observed");
}

static void probe_fd_retained(int fd) {
    assert(fcntl(fd, F_GETFL) >= 0);
    assert(close(fd) == 0);
}

static void probe_bio_freed(void *parent, void *ptr, CRYPTO_EX_DATA *ad,
                            int index, long argl, void *argp) {
    (void)parent; (void)ad; (void)index; (void)argl; (void)argp;
    if (ptr) ++*(unsigned *)ptr;
}

static void probe_bio_receipt(BIO *bio, unsigned *count) {
    int index = BIO_get_ex_new_index(0, NULL, NULL, NULL, probe_bio_freed);
    assert(index >= 0 && BIO_set_ex_data(bio, index, count) == 1);
}

static void probe_bio(void) {
    int server, client;
    probe_pair(&server, &client);
    assert(h2_transport_available());
    SSL_CTX *context = SSL_CTX_new(TLS_server_method());
    assert(context);
    SSL *ssl = SSL_new(context);
    assert(context && ssl && h2_bind_transport(ssl, server));
    BIO *bio = SSL_get_rbio(ssl);
    assert(bio && bio == SSL_get_wbio(ssl));
    unsigned frees = 0;
    probe_bio_receipt(bio, &frees);
    assert(BIO_get_fd(bio, NULL) == server);
    int assigned = -1;
    assert(BIO_get_fd(bio, &assigned) == server && assigned == server);
    assert(BIO_get_close(bio) == BIO_NOCLOSE && BIO_set_close(bio, BIO_CLOSE) == 0);
    assert(BIO_set_fd(bio, client, BIO_NOCLOSE) == 0 && BIO_get_fd(bio, NULL) == server);
    assert(BIO_flush(bio) == 1 && BIO_pending(bio) == 0 && BIO_wpending(bio) == 0);
    char byte = '?';
    assert(BIO_read(bio, &byte, 1) < 0 && BIO_should_read(bio) && !BIO_should_write(bio));
    assert(byte == '?' && !BIO_eof(bio));
    assert(send(client, "r", 1, MSG_NOSIGNAL) == 1);
    struct pollfd ready = {server, POLLIN, 0};
    assert(poll(&ready, 1, 1000) > 0);
    assert(BIO_read(bio, &byte, 1) == 1 && byte == 'r' && !BIO_should_retry(bio));
    assert(BIO_write(bio, "w", 1) == 1);
    ready.fd = client;
    assert(poll(&ready, 1, 1000) > 0);
    assert(recv(client, &byte, 1, 0) == 1 && byte == 'w');
    probe_reset(client, server);
    /* Linux commonly reports ECONNRESET first, then EPIPE. Both sends use
     * the same production callback, with default/unmasked SIGPIPE. */
    bool broken = false;
    for (unsigned i = 0; i < 8; ++i) {
        int n = BIO_write(bio, "x", 1);
        assert(n < 0 && !BIO_should_retry(bio));
        if (errno == EPIPE) broken = true;
    }
    assert(broken);
    probe_signal_unchanged();
    SSL_free(ssl);
    assert(frees == 1);
    SSL_CTX_free(context);
    probe_fd_retained(server);
    printf("real BIO fatal EPIPE; shared SSL BIO freed exactly %u time(s); fd retained\n", frees);
    fflush(stdout);
}

static unsigned char *probe_file(const char *path, size_t *length) {
    FILE *f = fopen(path, "rb");
    assert(f && fseek(f, 0, SEEK_END) == 0);
    long n = ftell(f);
    assert(n > 0 && n <= MAX_PEM_BYTES && fseek(f, 0, SEEK_SET) == 0);
    *length = (size_t)n;
    unsigned char *data = malloc(*length);
    assert(data && fread(data, 1, *length, f) == *length && fclose(f) == 0);
    return data;
}

static SSL *probe_client(int fd, const char *ca, SSL_CTX **out) {
    *out = SSL_CTX_new(TLS_client_method());
    assert(*out && SSL_CTX_load_verify_locations(*out, ca, NULL) == 1);
    SSL_CTX_set_verify(*out, SSL_VERIFY_PEER, NULL);
    SSL *client = SSL_new(*out);
    static const unsigned char offer[] = {2, 'h', '2'};
    assert(client && SSL_set_fd(client, fd) == 1 && SSL_set1_host(client, "localhost") == 1);
    assert(SSL_set_tlsext_host_name(client, "localhost") == 1);
    assert(SSL_set_alpn_protos(client, offer, sizeof offer) == 0);
    assert(SSL_set_min_proto_version(client, TLS1_3_VERSION) == 1);
    assert(SSL_set_max_proto_version(client, TLS1_3_VERSION) == 1);
    return client;
}

static void probe_handshake(SSL *client, uint64_t session) {
    bool peer_ready = false, ours_ready = false;
    for (unsigned i = 0; i < 4000; ++i) {
        if (!peer_ready) {
            ERR_clear_error();
            int n = SSL_connect(client);
            if (n == 1) peer_ready = true;
            else { int why = SSL_get_error(client, n); assert(why == SSL_ERROR_WANT_READ || why == SSL_ERROR_WANT_WRITE); }
        }
        if (!ours_ready) {
            int32_t result = fang_https_handshake_step(session);
            if (!result) ours_ready = true;
            else assert(result == H2_WANT_READ || result == H2_WANT_WRITE);
        }
        if (ours_ready && peer_ready) {
            const unsigned char *selected = NULL;
            unsigned n = 0;
            SSL_get0_alpn_selected(client, &selected, &n);
            assert(n == 2 && memcmp(selected, "h2", 2) == 0);
            assert(SSL_get_verify_result(client) == X509_V_OK);
            return;
        }
        struct timespec delay = {0, 1000000};
        nanosleep(&delay, NULL);
    }
    assert(!"TLS handshake exceeded turn cap");
}

static void probe_phase(unsigned phase, const char *ca, const uint8_t *chain, size_t chain_len,
                        const uint8_t *key, size_t key_len) {
    int server, client_fd;
    probe_pair(&server, &client_fd);
    int saved_flags = fcntl(server, F_GETFL);
    int32_t error = 0;
    uint64_t context = fang_https_context_alpn_h2(chain, chain_len, key, key_len, &error);
    assert(context && !error);
    uint64_t session = fang_https_session(context, server, &error);
    assert(session && !error);
    unsigned frees = 0;
    struct session *entry = acquire_mode(session, true);
    assert(entry);
    probe_bio_receipt(SSL_get_rbio(entry->ssl), &frees);
    release(entry, false);
    assert(!fang_https_session(context, server, &error)); /* never duplicate one fd */
    fang_https_context_close(context);
    assert(fang_https_handshake(session, 100) == INVALID); /* must not retire H2 */
    SSL_CTX *client_ctx = NULL;
    SSL *peer = NULL;
    if (phase == 0) {
        assert(fang_https_handshake_step(session) == H2_WANT_READ);
        /* Split TLS header; peer vanishes before a full record. */
        static const char partial[] = {0x16, 0x03, 0x03, 0};
        assert(send(client_fd, partial, sizeof partial, MSG_NOSIGNAL) == (ssize_t)sizeof partial);
        assert(fang_https_handshake_step(session) == H2_WANT_READ);
    } else {
        peer = probe_client(client_fd, ca, &client_ctx);
        probe_handshake(peer, session);
        unsigned char guard = 0x73;
        assert(fang_https_read(session, &guard, 1, 100) == INVALID && guard == 0x73);
        assert(fang_https_write(session, (const uint8_t *)"x", 1, 100) == INVALID);
        assert(fang_https_shutdown(session, 100) == INVALID);
        assert(fang_https_read_step(session, &guard, 1) == H2_WANT_READ && guard == 0x73);
        assert(fang_https_pending(session) == 0);
    }
    SSL_free(peer);
    SSL_CTX_free(client_ctx);
    probe_reset(client_fd, server);
    int32_t result;
    unsigned char out[4] = {1, 2, 3, 4};
    if (phase == 0) result = fang_https_handshake_step(session);
    else if (phase == 1) result = fang_https_read_step(session, out, sizeof out);
    else if (phase == 2) result = fang_https_write_step(session, out, sizeof out);
    else result = fang_https_shutdown_step(session);
    /* Reset has already reached the real TCP fd. It is not a clean TLS EOF
     * or proof that a close alert was sent. No pending session survives. */
    assert(h2_fatal(result));
    assert(memcmp(out, (const unsigned char[]){1,2,3,4}, sizeof out) == 0);
    assert(fang_https_handshake_step(session) == INVALID);
    assert(fang_https_pending(session) == 0 && frees == 1);
    fang_https_session_close(session);
    assert(frees == 1);
    assert(fcntl(server, F_GETFL) == saved_flags);
    probe_signal_unchanged();
    probe_fd_retained(server);
    printf("real default-SIGPIPE TCP reset phase=%u result=%d\n", phase, result);
    fflush(stdout);
}

/* C state canaries follow the exact provider path and use its real foreign
 * entry points. Simulate only the private transition marker here; the real
 * KeyUpdate/backpressure cases above/below exercise OpenSSL itself. */
static void probe_cross_read_exclusive(const char *ca, const uint8_t *chain, size_t chain_len,
                                       const uint8_t *key, size_t key_len) {
    for (unsigned action = 0; action < 2; ++action) {
        int server, client_fd, error = 0;
        probe_pair(&server, &client_fd);
        uint64_t context = fang_https_context_alpn_h2(chain, chain_len, key, key_len, &error);
        assert(context && !error);
        uint64_t id = fang_https_session(context, server, &error);
        assert(id && !error);
        fang_https_context_close(context);
        SSL_CTX *ctx = NULL;
        SSL *peer = probe_client(client_fd, ca, &ctx);
        probe_handshake(peer, id);
        struct session *entry = acquire_mode(id, true);
        assert(entry);
        entry->h2->read_needs_write = true; // simulated earlier WANT_WRITE
        release(entry, false);
        unsigned char guard = 0x75;
        assert(fang_https_read_step(id, &guard, 1) == H2_WANT_READ && guard == 0x75);
        int32_t result = action ? fang_https_shutdown_step(id) : fang_https_write_step(id, &guard, 1);
        assert(h2_fatal(result));
        assert(fang_https_handshake_step(id) == INVALID);
        fang_https_session_close(id);
        SSL_free(peer);
        SSL_CTX_free(ctx);
        assert(close(client_fd) == 0);
        probe_fd_retained(server);
    }
    puts("cross-read WANT_WRITE-to-WANT_READ retains exclusive provider latch");
    fflush(stdout);
}

static void probe_unclean_fin(const char *ca, const uint8_t *chain, size_t chain_len,
                              const uint8_t *key, size_t key_len) {
    for (unsigned split = 0; split < 2; ++split) {
        int server, client_fd, error = 0;
        probe_pair(&server, &client_fd);
        uint64_t context = fang_https_context_alpn_h2(chain, chain_len, key, key_len, &error);
        assert(context && !error);
        uint64_t id = fang_https_session(context, server, &error);
        assert(id && !error);
        fang_https_context_close(context);
        SSL_CTX *ctx = NULL;
        SSL *peer = probe_client(client_fd, ca, &ctx);
        probe_handshake(peer, id);
        SSL_free(peer);
        SSL_CTX_free(ctx);
        if (split) {
            /* Partial TLS application record, then a clean TCP FIN without
             * authenticated TLS close_notify. Never pass any plaintext. */
            static const unsigned char partial[] = {0x17, 0x03, 0x03, 0, 0x21, 0x42};
            assert(send(client_fd, partial, sizeof partial, MSG_NOSIGNAL) == (ssize_t)sizeof partial);
        }
        assert(shutdown(client_fd, SHUT_WR) == 0);
        unsigned char guard = 0x71;
        int32_t result = H2_WANT_READ;
        for (unsigned i = 0; i < 1000 && !h2_fatal(result); ++i) {
            result = fang_https_read_step(id, &guard, 1);
            assert(result != 0 && result != 1 && guard == 0x71);
            if (!h2_fatal(result)) {
                struct timespec delay = {0, 1000000};
                nanosleep(&delay, NULL);
            }
        }
        assert(h2_fatal(result) && fang_https_pending(id) == 0);
        fang_https_session_close(id);
        assert(close(client_fd) == 0);
        probe_fd_retained(server);
        printf("unclean TCP FIN split_record=%u rejected as fatal, not TLS EOF\n", split);
        fflush(stdout);
    }
}

static void probe_progress(const char *ca, const uint8_t *chain, size_t chain_len,
                           const uint8_t *key, size_t key_len) {
    int server, client_fd, error = 0;
    probe_pair(&server, &client_fd);
    int small = 4096;
    assert(setsockopt(server, SOL_SOCKET, SO_SNDBUF, &small, sizeof small) == 0);
    uint64_t context = fang_https_context_alpn_h2(chain, chain_len, key, key_len, &error);
    assert(context && !error);
    uint64_t session = fang_https_session(context, server, &error);
    assert(session && !error);
    fang_https_context_close(context);
    SSL_CTX *client_ctx = NULL;
    SSL *peer = probe_client(client_fd, ca, &client_ctx);
    probe_handshake(peer, session);

    // Independent peer initiates TLS 1.3 KeyUpdate with requested response.
    // No application bytes accompany it. Then send a fragmented app read.
    assert(SSL_key_update(peer, SSL_KEY_UPDATE_REQUESTED) == 1);
    ERR_clear_error();
    int k = SSL_do_handshake(peer);
    if (k != 1) { int how = SSL_get_error(peer, k); assert(how == SSL_ERROR_WANT_READ || how == SSL_ERROR_WANT_WRITE); }
    unsigned char first[3] = {0, 0, 0}, second[7] = {0,0,0,0,0,0,0};
    int32_t n = fang_https_read_step(session, first, sizeof first);
    assert(n == H2_WANT_READ || n == H2_WANT_WRITE);
    assert(first[0] == 0);
    bool wrote = false, consumed = false;
    for (unsigned i = 0; i < 4000; ++i) {
        if (!wrote) {
            size_t count = 0;
            ERR_clear_error();
            int r = SSL_write_ex(peer, "abcdefg", 7, &count);
            if (r == 1) { assert(count == 7); wrote = true; }
            else { int why = SSL_get_error(peer, r); assert(why == SSL_ERROR_WANT_READ || why == SSL_ERROR_WANT_WRITE); }
        }
        n = fang_https_read_step(session, second, sizeof second);
        if (n > 0) { assert(n == 7 && memcmp(second, "abcdefg", 7) == 0); consumed = true; break; }
        assert(n == H2_WANT_READ || n == H2_WANT_WRITE);
        struct timespec delay = {0, 1000000};
        nanosleep(&delay, NULL);
    }
    assert(consumed && first[0] == 0);
    // A parked ordinary read cannot prevent a worker's completed response.
    assert(fang_https_read_step(session, first, sizeof first) == H2_WANT_READ);
    unsigned char data[16384], other[16384], received[16384];
    size_t accepted = 0, delivered = 0, retry_len = 0;
    bool saw_want = false;
    for (unsigned chunk = 0; chunk < 256; ++chunk) {
        memset(data, 'a', sizeof data);
        int32_t result = fang_https_write_step(session, data, sizeof data);
        if (result == H2_WANT_READ || result == H2_WANT_WRITE) {
            saw_want = true; retry_len = sizeof data; break;
        }
        assert(result > 0 && result <= (int32_t)sizeof data);
        accepted += (size_t)result;
    }
    assert(saw_want && retry_len);
    memcpy(other, data, sizeof data); // retry from different caller pointer
    for (unsigned i = 0; i < 5000 && (retry_len || delivered < accepted); ++i) {
        size_t got = 0;
        ERR_clear_error();
        int r = SSL_read_ex(peer, received, sizeof received, &got);
        if (r == 1) {
            assert(got && got <= sizeof received);
            for (size_t j = 0; j < got; ++j) assert(received[j] == 'a');
            delivered += got;
        } else {
            int why = SSL_get_error(peer, r);
            assert(why == SSL_ERROR_WANT_READ || why == SSL_ERROR_WANT_WRITE);
        }
        if (retry_len) {
            int32_t result = fang_https_write_step(session, other, retry_len);
            if (result > 0) { assert((size_t)result <= retry_len); accepted += (size_t)result; retry_len = 0; }
            else assert(result == H2_WANT_READ || result == H2_WANT_WRITE);
        }
        struct timespec delay = {0, 1000000};
        nanosleep(&delay, NULL);
    }
    assert(!retry_len && accepted == delivered);
    ERR_clear_error();
    int result = SSL_shutdown(peer);
    if (result < 0) {
        int why = SSL_get_error(peer, result);
        assert(why == SSL_ERROR_WANT_READ || why == SSL_ERROR_WANT_WRITE);
    }
    bool closed = false;
    for (unsigned i = 0; i < 2000; ++i) {
        if (result < 0) {
            ERR_clear_error();
            result = SSL_shutdown(peer);
            if (result < 0) { int how = SSL_get_error(peer, result); assert(how == SSL_ERROR_WANT_READ || how == SSL_ERROR_WANT_WRITE); }
        }
        n = fang_https_read_step(session, first, sizeof first);
        if (!n) { closed = true; break; }
        assert(n == H2_WANT_READ || n == H2_WANT_WRITE);
        struct timespec delay = {0, 1000000};
        nanosleep(&delay, NULL);
    }
    assert(closed);
    bool done = false;
    for (unsigned i = 0; i < 2000; ++i) {
        n = fang_https_shutdown_step(session);
        if (!n) { done = true; break; }
        assert(n == H2_WANT_READ || n == H2_WANT_WRITE);
        struct timespec delay = {0, 1000000};
        nanosleep(&delay, NULL);
    }
    assert(done);
    assert(fang_https_handshake_step(session) == INVALID);
    fang_https_session_close(session);
    SSL_free(peer);
    SSL_CTX_free(client_ctx);
    assert(close(client_fd) == 0);
    probe_signal_unchanged();
    probe_fd_retained(server);
    puts("TLS1.3 KeyUpdate, stable varying caller reads, write WANT/retry, exact plaintext and authenticated EOF");
    fflush(stdout);
}

int main(int argc, char **argv) {
    assert(argc == 4);
    size_t chain_len, key_len;
    unsigned char *chain = probe_file(argv[2], &chain_len), *key = probe_file(argv[3], &key_len);
    for (unsigned phase = 0; phase <= 7; ++phase) {
        pid_t child = fork();
        assert(child >= 0);
        if (!child) {
            probe_default_sigpipe();
            if (phase == 4) probe_bio();
            else if (phase == 5) probe_progress(argv[1], chain, chain_len, key, key_len);
            else if (phase == 6) probe_cross_read_exclusive(argv[1], chain, chain_len, key, key_len);
            else if (phase == 7) probe_unclean_fin(argv[1], chain, chain_len, key, key_len);
            else probe_phase(phase, argv[1], chain, chain_len, key, key_len);
            _exit(0);
        }
        int status = 0;
        assert(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    }
    OPENSSL_cleanse(key, key_len);
    free(key);
    free(chain);
    puts("all four SSL reset phases and direct EPIPE production BIO survived; fd and signals retained");
    return 0;
}
