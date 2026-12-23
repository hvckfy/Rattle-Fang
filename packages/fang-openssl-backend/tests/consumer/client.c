#include <fang_openssl_backend/selection.h>
#include "pieces.h"
SSL_CTX *make_client_context(void) {
    return SSL_CTX_new(TLS_client_method());
}
