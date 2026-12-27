/* SQLite recompiles a statement inside its first step when another session
 * changed the schema. These checks record what the pinned engine then reports
 * through the shim. Every session is a separate connection to one disposable
 * database file. */
#include "shim.h"
#include "sqlite3.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SHAPE "SELECT * FROM shape"

static uint64_t open_file(const char *path) {
    int32_t err;
    uint64_t h=fang_sqlite_open((const uint8_t *)path,strlen(path),false,0,&err);
    assert(h && err==F_OK);
    return h;
}
static void prepare(uint64_t h,const char *sql,bool query) {
    assert(fang_sqlite_prepare(h,(const uint8_t *)sql,strlen(sql),0,query,false)==F_OK);
}
static int32_t execute(uint64_t h,const char *sql) {
    prepare(h,sql,false);
    int32_t rc=fang_sqlite_step(h);
    fang_sqlite_finish(h);
    return rc;
}
static int32_t cell(uint64_t h,size_t i,int64_t *number) {
    int32_t kind;
    double real;
    return fang_sqlite_cell(h,i,&kind,number,&real);
}
/* A SELECT * from the shape table with this many more constant columns. */
static void with_extra(char *sql,int extra) {
    strcpy(sql,"SELECT *");
    for (int i=0;i<extra;++i) strcat(sql,",0");
    strcat(sql," FROM shape");
}
/* The row in progress has exactly this many readable cells. */
static void check_row_width(uint64_t h,int32_t width) {
    int64_t number;
    assert(fang_sqlite_columns(h)==width);
    assert(cell(h,(size_t)width-1,&number)>=0);
    assert(cell(h,(size_t)width,&number)==F_STATE);
}
static void check_query_width(uint64_t h,int32_t width) {
    prepare(h,SHAPE,true);
    assert(fang_sqlite_step(h)==F_ROW);
    check_row_width(h,width);
    fang_sqlite_finish(h);
}
/* Two columns and two rows that the reader has already loaded and read. */
static void reset(uint64_t writer,uint64_t reader) {
    assert(execute(writer,"DROP TABLE IF EXISTS shape")==F_DONE);
    assert(execute(writer,"CREATE TABLE shape(a INTEGER, b INTEGER)")==F_DONE);
    assert(execute(writer,"INSERT INTO shape VALUES(1,2),(3,4)")==F_DONE);
    check_query_width(reader,2);
}
static void grow(uint64_t writer) {
    assert(execute(writer,"ALTER TABLE shape ADD COLUMN c DEFAULT 7")==F_DONE);
}

static void check_growth_and_shrink(uint64_t reader,uint64_t writer) {
    int64_t number;
    reset(writer,reader);
    prepare(reader,SHAPE,true);
    assert(fang_sqlite_columns(reader)==2);
    grow(writer);
    assert(fang_sqlite_columns(reader)==2);
    assert(fang_sqlite_step(reader)==F_ROW);
    check_row_width(reader,3);
    assert(cell(reader,2,&number)==0 && number==7);
    assert(fang_sqlite_step(reader)==F_ROW);
    check_row_width(reader,3);
    assert(fang_sqlite_step(reader)==F_DONE);
    fang_sqlite_finish(reader);

    prepare(reader,SHAPE,true);
    assert(fang_sqlite_columns(reader)==3);
    assert(execute(writer,"ALTER TABLE shape DROP COLUMN c")==F_DONE);
    assert(fang_sqlite_step(reader)==F_ROW);
    check_row_width(reader,2);
    fang_sqlite_finish(reader);
}
/* No interleaving is needed: prepare trusts the cached schema of its session,
 * so a change that finished before prepare still gives the old width. */
static void check_change_before_prepare(uint64_t reader,uint64_t writer) {
    reset(writer,reader);
    grow(writer);
    prepare(reader,SHAPE,true);
    assert(fang_sqlite_columns(reader)==2);
    assert(fang_sqlite_step(reader)==F_ROW);
    check_row_width(reader,3);
    fang_sqlite_finish(reader);
}
static void check_failed_reprepare(uint64_t reader,uint64_t writer) {
    int64_t number;
    reset(writer,reader);
    prepare(reader,SHAPE,true);
    assert(execute(writer,"DROP TABLE shape")==F_DONE);
    assert(fang_sqlite_step(reader)==F_INPUT);
    assert(cell(reader,0,&number)==F_STATE);
    fang_sqlite_finish(reader);

    /* 64 result columns that become 65. */
    char sql[256];
    with_extra(sql,62);
    reset(writer,reader);
    prepare(reader,sql,true);
    assert(fang_sqlite_columns(reader)==64);
    grow(writer);
    assert(fang_sqlite_step(reader)==F_INPUT);
    assert(cell(reader,0,&number)==F_STATE);
    fang_sqlite_finish(reader);
    check_query_width(reader,3);
}
/* The width that is known before the first step is still admitted there. */
static void check_admission_before_step(uint64_t reader,uint64_t writer) {
    char sql[256];
    reset(writer,reader);
    with_extra(sql,63);
    assert(fang_sqlite_prepare(reader,(const uint8_t *)sql,strlen(sql),0,true,false)==F_INPUT);
    assert(fang_sqlite_columns(reader)==F_STATE);
    assert(fang_sqlite_step(reader)==F_STATE);
    check_query_width(reader,2);
}
static void check_busy(uint64_t reader,uint64_t writer,const char *path) {
    int64_t number;
    sqlite3 *owner;
    reset(writer,reader);
    prepare(reader,SHAPE,true);
    grow(writer);
    assert(sqlite3_open(path,&owner)==SQLITE_OK);
    assert(sqlite3_exec(owner,"BEGIN EXCLUSIVE",NULL,NULL,NULL)==SQLITE_OK);
    assert(fang_sqlite_step(reader)==F_BUSY);
    assert(cell(reader,0,&number)==F_STATE);
    assert(fang_sqlite_step(reader)==F_STATE);
    fang_sqlite_finish(reader);
    assert(sqlite3_exec(owner,"ROLLBACK",NULL,NULL,NULL)==SQLITE_OK);
    assert(sqlite3_close(owner)==SQLITE_OK);
    check_query_width(reader,3);
}
/* A started read keeps its snapshot, so the width of its first row holds for
 * every later row. A rollback journal refuses the change; WAL admits it. */
static void check_change_between_rows(uint64_t reader,uint64_t writer,int32_t change) {
    reset(writer,reader);
    prepare(reader,SHAPE,true);
    assert(fang_sqlite_step(reader)==F_ROW);
    check_row_width(reader,2);
    assert(execute(writer,"ALTER TABLE shape ADD COLUMN c DEFAULT 7")==change);
    assert(fang_sqlite_step(reader)==F_ROW);
    check_row_width(reader,2);
    assert(fang_sqlite_step(reader)==F_DONE);
    fang_sqlite_finish(reader);
    check_query_width(reader,change==F_DONE ? 3 : 2);
}

static void database_path(char *out,size_t size,const char *name) {
    const char *directory=getenv("TEST_TMPDIR");
    assert(directory);
    int n=snprintf(out,size,"%s/%s",directory,name);
    assert(n>0 && (size_t)n<size);
}
int main(void) {
    char path[4096];
    database_path(path,sizeof path,"journal.db");
    uint64_t reader=open_file(path),writer=open_file(path);
    check_growth_and_shrink(reader,writer);
    check_change_before_prepare(reader,writer);
    check_failed_reprepare(reader,writer);
    check_admission_before_step(reader,writer);
    check_busy(reader,writer,path);
    check_change_between_rows(reader,writer,F_BUSY);
    fang_sqlite_close(reader);
    fang_sqlite_close(writer);

    database_path(path,sizeof path,"wal.db");
    sqlite3 *setup;
    assert(sqlite3_open(path,&setup)==SQLITE_OK);
    assert(sqlite3_exec(setup,"PRAGMA journal_mode=WAL",NULL,NULL,NULL)==SQLITE_OK);
    assert(sqlite3_close(setup)==SQLITE_OK);
    reader=open_file(path);
    writer=open_file(path);
    check_change_between_rows(reader,writer,F_DONE);
    fang_sqlite_close(reader);
    fang_sqlite_close(writer);
    return 0;
}
