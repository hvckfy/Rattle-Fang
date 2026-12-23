#ifndef FANG_SQLITE_SHIM_H
#define FANG_SQLITE_SHIM_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
/* Stable, redacted result vocabulary, not SQLite's raw extended codes. */
enum { F_OK=0, F_ROW=1, F_DONE=2, F_INPUT=-1, F_LIMIT=-2,
       F_BUSY=-3, F_CONSTRAINT=-4, F_DATABASE=-5, F_CLOSED=-6,
       F_STATE=-7, F_INTERRUPTED=-8, F_MEMORY=-9, F_DATA=-10 };
uint64_t fang_sqlite_open(const uint8_t *, size_t, bool, uint32_t, int32_t *);
void fang_sqlite_close(uint64_t);
int32_t fang_sqlite_prepare(uint64_t, const uint8_t *, size_t, size_t, bool, bool);
int32_t fang_sqlite_bind(uint64_t, size_t, int32_t, int64_t, double, const uint8_t *, size_t);
int32_t fang_sqlite_step(uint64_t);
int32_t fang_sqlite_columns(uint64_t);
int32_t fang_sqlite_cell(uint64_t, size_t, int32_t *, int64_t *, double *);
int32_t fang_sqlite_copy(uint64_t, size_t, uint8_t *, size_t);
void fang_sqlite_finish(uint64_t);
int32_t fang_sqlite_tx(uint64_t, int32_t);
#endif
