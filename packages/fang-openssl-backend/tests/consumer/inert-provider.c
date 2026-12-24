/* CI-only passive sentinel, linked without any provider or OpenSSL library.
 * If unexpectedly initialized, emit a marker and reject registration. */
#include <stdio.h>
struct core_handle;
struct core_dispatch;
int OSSL_provider_init(const struct core_handle *handle, const struct core_dispatch *in,
                       const struct core_dispatch **out, void **context) {
    (void)handle;
    (void)in;
    (void)out;
    (void)context;
    fputs("FANG_INERT_PROVIDER_INITIALIZED\n", stderr);
    return 0;
}
