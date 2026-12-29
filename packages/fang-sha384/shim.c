#include "shim.h"

#include <openssl/evp.h>
#include <string.h>

#define MAX_INPUT_BYTES 65536u
#define DIGEST_BYTES 48u

bool fang_sha384_digest(const uint8_t *input, size_t input_len,
                        uint8_t *output, size_t output_len) {
    if (input_len > MAX_INPUT_BYTES || output_len != DIGEST_BYTES ||
        !output || (input_len != 0 && !input)) {
        return false;
    }

    /* Rattle slices may pass null for empty input. */
    static const uint8_t empty = 0;
    const uint8_t *data = input_len == 0 ? &empty : input;

    /* Only publish a complete fixed-size digest after provider success. */
    unsigned char digest[EVP_MAX_MD_SIZE] = {0};
    unsigned int digest_len = 0;
    const EVP_MD *algorithm = EVP_sha384();
    if (!algorithm ||
        EVP_Digest(data, input_len, digest, &digest_len, algorithm, NULL) != 1 ||
        digest_len != DIGEST_BYTES) {
        return false;
    }
    memcpy(output, digest, DIGEST_BYTES);
    return true;
}
