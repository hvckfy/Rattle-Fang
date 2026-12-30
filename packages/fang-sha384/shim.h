#ifndef FANG_SHA384_SHIM_H
#define FANG_SHA384_SHIM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

bool fang_sha384_digest(const uint8_t *input, size_t input_len,
                        uint8_t *output, size_t output_len);

#endif
