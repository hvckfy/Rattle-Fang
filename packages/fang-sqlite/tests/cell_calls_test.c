/* Counts the engine and lock calls that the shim makes for one value, as the
 * wrapper reads it: fang_sqlite_cell, then fang_sqlite_copy for TEXT and BLOB.
 * The shim source is included here so that only its own calls are counted. */
#include "sqlite3.h"
#include <assert.h>
#include <pthread.h>
#include <string.h>

typedef struct { int locks,counts,types,values,lengths; } calls;
static calls seen;
static const int *forced_length;
static const int *forced_width;

static int counted_lock(pthread_mutex_t *m) { ++seen.locks; return pthread_mutex_lock(m); }
static int counted_count(sqlite3_stmt *s) {
    ++seen.counts;
    int n=sqlite3_column_count(s);
    return forced_width ? *forced_width : n;
}
static int counted_type(sqlite3_stmt *s,int i) { ++seen.types; return sqlite3_column_type(s,i); }
static const unsigned char *counted_text(sqlite3_stmt *s,int i) {
    ++seen.values; return sqlite3_column_text(s,i);
}
static const void *counted_blob(sqlite3_stmt *s,int i) {
    ++seen.values; return sqlite3_column_blob(s,i);
}
static int counted_length(sqlite3_stmt *s,int i) {
    ++seen.lengths;
    int n=sqlite3_column_bytes(s,i);
    return forced_length ? *forced_length : n;
}
#define pthread_mutex_lock counted_lock
#define sqlite3_column_count counted_count
#define sqlite3_column_type counted_type
#define sqlite3_column_text counted_text
#define sqlite3_column_blob counted_blob
#define sqlite3_column_bytes counted_length
#include "shim.c"

static uint64_t db;

static void first_row(const char *sql) {
    assert(fang_sqlite_prepare(db,(const uint8_t *)sql,strlen(sql),0,true,false)==F_OK);
    assert(fang_sqlite_step(db)==F_ROW);
    seen=(calls){0};
}
static void execute(const char *sql) {
    assert(fang_sqlite_prepare(db,(const uint8_t *)sql,strlen(sql),0,false,false)==F_OK);
    assert(fang_sqlite_step(db)==F_DONE);
    fang_sqlite_finish(db);
}
static int32_t cell(int32_t *kind) {
    int64_t integer;
    double real;
    return fang_sqlite_cell(db,0,kind,&integer,&real);
}
static void check_calls(calls expected) {
    assert(seen.locks==expected.locks);
    assert(seen.counts==expected.counts);
    assert(seen.types==expected.types);
    assert(seen.values==expected.values);
    assert(seen.lengths==expected.lengths);
}
static void check_scalar(const char *sql,int32_t expected_kind) {
    int32_t kind;
    first_row(sql);
    assert(cell(&kind)==0 && kind==expected_kind);
    check_calls((calls){.locks=1,.counts=1,.types=1});
    fang_sqlite_finish(db);
}
static void check_payload(const char *sql,int32_t expected_kind,const char *payload,size_t n) {
    int32_t kind;
    uint8_t out[8];
    assert(n<=sizeof out);
    first_row(sql);
    assert(cell(&kind)==(int32_t)n && kind==expected_kind);
    check_calls((calls){.locks=1,.counts=1,.types=1,.values=1,.lengths=1});
    assert(fang_sqlite_copy(db,0,out,n)==F_OK && memcmp(out,payload,n)==0);
    check_calls((calls){.locks=2,.counts=2,.types=2,.values=2,.lengths=2});
    fang_sqlite_finish(db);
}
static void check_refused_length(int length) {
    int32_t kind;
    first_row("SELECT 'abc'");
    forced_length=&length;
    assert(cell(&kind)==F_LIMIT && kind==0);
    forced_length=NULL;
    check_calls((calls){.locks=1,.counts=1,.types=1,.values=1,.lengths=1});
    fang_sqlite_finish(db);
}
/* The engine is not known to change the width between rows, so force it. */
static void check_changed_width(int width) {
    int32_t kind;
    first_row("SELECT 1,2 UNION ALL SELECT 3,4");
    forced_width=&width;
    assert(fang_sqlite_step(db)==F_DATA);
    forced_width=NULL;
    assert(cell(&kind)==F_STATE);
    assert(fang_sqlite_step(db)==F_STATE);
    fang_sqlite_finish(db);
}
/* Each row costs one lock and one width read, besides its cells. */
static void check_row_calls(void) {
    first_row("SELECT 1,2 UNION ALL SELECT 3,4");
    assert(fang_sqlite_step(db)==F_ROW);
    check_calls((calls){.locks=1,.counts=1});
    assert(fang_sqlite_step(db)==F_DONE);
    check_calls((calls){.locks=2,.counts=1});
    fang_sqlite_finish(db);
}
/* The engine expands this zeroblob when its bytes are first asked for. With a
 * constant size it would already do so in the step. */
static void check_refused_allocation(void) {
    int32_t kind;
    execute("CREATE TABLE size(n)");
    execute("INSERT INTO size VALUES(900000)");
    first_row("SELECT zeroblob(n) FROM size");
    sqlite3_hard_heap_limit64(sqlite3_memory_used());
    assert(cell(&kind)==F_MEMORY && kind==0);
    sqlite3_hard_heap_limit64(0);
    check_calls((calls){.locks=1,.counts=1,.types=1,.values=1});
    fang_sqlite_finish(db);
}
int main(void) {
    int32_t err;
    db=fang_sqlite_open(NULL,0,true,0,&err);
    assert(db && err==F_OK);
    check_scalar("SELECT NULL",0);
    check_scalar("SELECT 42",1);
    check_scalar("SELECT 1.5",2);
    check_payload("SELECT 'abc'",3,"abc",3);
    check_payload("SELECT X'00FF'",4,"\0\xff",2);
    check_payload("SELECT ''",3,"",0);
    check_payload("SELECT X''",4,"",0);
    check_payload("SELECT CAST(X'FF' AS TEXT)",3,"\xff",1);
    check_refused_length((int)MAX_VALUE+1);
    check_refused_length(-2);
    check_refused_allocation();
    check_row_calls();
    check_changed_width(3);
    check_changed_width(1);
    fang_sqlite_close(db);
    return 0;
}
