#ifndef FANG_PROVIDER_PIECES_H
#define FANG_PROVIDER_PIECES_H
#include <openssl/ssl.h>

SSL_CTX *make_client_context(void);
SSL_CTX *make_server_context(void);

#endif
