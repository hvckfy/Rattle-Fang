#include "shim.h"

#include <openssl/evp.h>
#include <stdio.h>
#include <string.h>

#define MAX_INPUT_BYTES 65536u
#define DIGEST_BYTES 48u
#define SENTINEL 0xa5u

static bool unchanged(const uint8_t *data, size_t len) {
    for (size_t i = 0; i < len; ++i) {
        if (data[i] != SENTINEL) return false;
    }
    return true;
}

static bool equivalent(const uint8_t *input, size_t input_len) {
    static const uint8_t empty = 0;
    const uint8_t *data = input_len == 0 ? &empty : input;
    unsigned char expected[EVP_MAX_MD_SIZE] = {0};
    unsigned int expected_len = 0;
    uint8_t actual[DIGEST_BYTES + 1];
    memset(actual, SENTINEL, sizeof actual);

    const EVP_MD *algorithm = EVP_sha384();
    return algorithm &&
           EVP_Digest(data, input_len, expected, &expected_len, algorithm, NULL) == 1 &&
           expected_len == DIGEST_BYTES &&
           fang_sha384_digest(input, input_len, actual, DIGEST_BYTES) &&
           memcmp(actual, expected, DIGEST_BYTES) == 0 &&
           actual[DIGEST_BYTES] == SENTINEL;
}

static bool invalid_calls_do_not_publish(const uint8_t *input) {
    uint8_t output[DIGEST_BYTES + 1];
    memset(output, SENTINEL, sizeof output);

    return !fang_sha384_digest(input, MAX_INPUT_BYTES + 1, output, DIGEST_BYTES) &&
           unchanged(output, sizeof output) &&
           !fang_sha384_digest(input, 1, output, DIGEST_BYTES - 1) &&
           unchanged(output, sizeof output) &&
           !fang_sha384_digest(input, 1, output, DIGEST_BYTES + 1) &&
           unchanged(output, sizeof output) &&
           !fang_sha384_digest(input, 1, NULL, DIGEST_BYTES) &&
           !fang_sha384_digest(NULL, 1, output, DIGEST_BYTES) &&
           unchanged(output, sizeof output);
}

int main(void) {
    uint8_t input[MAX_INPUT_BYTES + 1];
    for (size_t i = 0; i < sizeof input; ++i) {
        input[i] = (uint8_t)(i % 251u);
    }

    static const size_t lengths[] = {
        0, 1, 111, 112, 113, 127, 128, 129,
        MAX_INPUT_BYTES - 1, MAX_INPUT_BYTES,
    };
    for (size_t i = 0; i < sizeof lengths / sizeof lengths[0]; ++i) {
        if (!equivalent(input, lengths[i])) {
            fputs("SHA-384 shim digest mismatch\n", stderr);
            return 1;
        }
    }

    if (!equivalent(NULL, 0) || !invalid_calls_do_not_publish(input)) {
        fputs("SHA-384 shim boundary failed\n", stderr);
        return 1;
    }
    return 0;
}
