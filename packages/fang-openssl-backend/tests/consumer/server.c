#include <fang_openssl_backend/selection.h>
#include "pieces.h"
SSL_CTX *make_server_context(void) {
    return SSL_CTX_new(TLS_server_method());
}
