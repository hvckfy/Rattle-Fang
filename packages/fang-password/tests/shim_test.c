#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <malloc.h>
#include <pthread.h>
#include <openssl/opensslv.h>

uint32_t fang_password_argon2id_atuin(const uint8_t *, size_t,
                                     const uint8_t *, size_t, uint8_t *, size_t);

#define CHECK(condition) do { if (!(condition)) return __LINE__; } while (0)

static int zeroed(const uint8_t *bytes, size_t n) {
    for (size_t i = 0; i < n; ++i) if (bytes[i] != 0) return 0;
    return 1;
}

#define WORK_AREA_BYTES (19456u * 1024u)

/* Hash more than once: glibc maps the first work area in any case. */
static void *hash_on_thread(void *status) {
    uint8_t salt[16] = {0}, tag[32];
    for (int i = 0; i < 3; ++i) {
        *(uint32_t *)status = fang_password_argon2id_atuin(NULL, 0, salt, 16, tag, 32);
        if (*(uint32_t *)status != 0) break;
    }
    return NULL;
}

/* No arena may keep a work area after the hashes return. */
static int work_areas_are_returned(void) {
#if defined(__GLIBC__)
    pthread_t threads[4];
    uint32_t status[4];
    for (int i = 0; i < 4; ++i) CHECK(pthread_create(&threads[i], NULL, hash_on_thread, &status[i]) == 0);
    for (int i = 0; i < 4; ++i) CHECK(pthread_join(threads[i], NULL) == 0);
    for (int i = 0; i < 4; ++i) CHECK(status[i] == 0);
    CHECK(mallinfo2().arena < WORK_AREA_BYTES);
    CHECK(mallinfo2().hblkhd < WORK_AREA_BYTES);
#endif
    return 0;
}

int main(void) {
    uint8_t salt[16] = {0};
    uint8_t password[1025] = {0};
    uint8_t first[34], second[32];
    memset(first, 0x7f, sizeof(first));
    CHECK(fang_password_argon2id_atuin(password, sizeof(password), salt, 16, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32) && first[0] == 0x7f && first[33] == 0x7f);
    memset(first, 0x7f, sizeof(first));
    CHECK(fang_password_argon2id_atuin(password, 1, salt, 15, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32) && first[0] == 0x7f && first[33] == 0x7f);
    memset(first, 0x7f, sizeof(first));
    CHECK(fang_password_argon2id_atuin(password, 1, salt, 16, first + 1, 31) == 1);
    for (size_t i = 0; i < sizeof(first); ++i) CHECK(first[i] == 0x7f);
    CHECK(fang_password_argon2id_atuin(NULL, 1, salt, 16, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32));
    CHECK(fang_password_argon2id_atuin(password, 1, NULL, 16, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32));

    uint32_t status = fang_password_argon2id_atuin(NULL, 0, salt, 16, first + 1, 32);
#if defined(FANG_OPENSSL_ISOLATED)
    CHECK(status == 0);
#elif OPENSSL_VERSION_NUMBER < 0x30200000L
    CHECK(status == 2);
#endif
    CHECK(first[0] == 0x7f && first[33] == 0x7f);
    if (status == 0) {
        CHECK(fang_password_argon2id_atuin(NULL, 0, salt, 16, second, 32) == 0);
        CHECK(memcmp(first + 1, second, 32) == 0);
        CHECK(fang_password_argon2id_atuin(password, 1, salt, 16, second, 32) == 0);
        CHECK(memcmp(first + 1, second, 32) != 0);
        int line = work_areas_are_returned();
        if (line != 0) return line;
    } else {
        CHECK(status == 2 && zeroed(first + 1, 32));
    }
    return 0;
}
