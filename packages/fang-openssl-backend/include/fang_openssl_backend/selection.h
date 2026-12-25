#ifndef FANG_OPENSSL_BACKEND_SELECTION_H
#define FANG_OPENSSL_BACKEND_SELECTION_H

#include <openssl/opensslv.h>
#include <openssl/configuration.h>

/* Internal compile-time guard, not a Rattle FFI or a public application API. */
#if defined(FANG_OPENSSL_ISOLATED) == defined(FANG_OPENSSL_SYSTEM)
#error A Fang native translation unit must select exactly one OpenSSL backend
#endif

#if defined(FANG_OPENSSL_ISOLATED)
#if OPENSSL_VERSION_MAJOR != 3 || OPENSSL_VERSION_MINOR != 5 || OPENSSL_VERSION_PATCH != 10
#error Isolated provider requires the exact reviewed OpenSSL headers
#endif
#if !defined(OPENSSL_NO_DSO) || !defined(OPENSSL_NO_AUTOLOAD_CONFIG)
#error The isolated provider must disable DSO loading and ambient config autoload
#endif
#else
#if OPENSSL_VERSION_MAJOR != 3
#error The system OpenSSL compatibility backend requires OpenSSL 3
#endif
#endif

#endif
