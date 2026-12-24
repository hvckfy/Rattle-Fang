#include "shim.h"
#include <assert.h>
#include <string.h>
#define SQL(s) (const uint8_t *)(s), sizeof(s)-1
int main(void) {
    int32_t err, kind;
    int64_t number;
    double real;
    uint64_t a=fang_sqlite_open(NULL,0,true,0,&err);
    assert(a && err==F_OK);
    assert(fang_sqlite_prepare(a,SQL("SELECT ?"),1,true,false)==F_OK);
    assert(fang_sqlite_step(a)==F_STATE);
    assert(fang_sqlite_bind(a,1,1,42,0,NULL,0)==F_OK);
    assert(fang_sqlite_bind(a,1,1,12,0,NULL,0)==F_STATE);
    assert(fang_sqlite_step(a)==F_ROW);
    assert(fang_sqlite_cell(a,0,&kind,&number,&real)==0 && kind==1 && number==42);
    assert(fang_sqlite_cell(a,64,&kind,&number,&real)==F_STATE);
    assert(fang_sqlite_step(a)==F_DONE);
    assert(fang_sqlite_step(a)==F_STATE);
    fang_sqlite_finish(a);
    fang_sqlite_close(a);
    fang_sqlite_close(a);
    uint64_t b=fang_sqlite_open(NULL,0,true,0,&err);
    assert(b && b!=a && err==F_OK);
    assert(fang_sqlite_prepare(a,SQL("SELECT 1"),0,true,false)==F_CLOSED);
    assert(fang_sqlite_prepare(UINT64_MAX,SQL("SELECT 1"),0,true,false)==F_CLOSED);
    assert(fang_sqlite_prepare(b,SQL("SELECT X'0100'"),0,true,false)==F_OK);
    assert(fang_sqlite_step(b)==F_ROW);
    assert(fang_sqlite_cell(b,0,&kind,&number,&real)==2 && kind==4);
    uint8_t buf[2]={9,9};
    assert(fang_sqlite_copy(b,0,buf,1)==F_DATA && buf[0]==9);
    assert(fang_sqlite_copy(b,0,buf,2)==F_OK && buf[0]==1 && buf[1]==0);
    fang_sqlite_finish(b);
    assert(fang_sqlite_prepare(b,SQL("SELECT ?,?,?,?,?"),5,true,false)==F_OK);
    static uint8_t large[1048576];
    for (size_t i=1;i<=4;i++)
        assert(fang_sqlite_bind(b,i,4,0,0,large,sizeof(large))==F_OK);
    assert(fang_sqlite_bind(b,5,4,0,0,large,sizeof(large))==F_LIMIT);
    fang_sqlite_close(b);
    uint64_t handles[64];
    for (size_t i=0;i<64;i++) {
        handles[i]=fang_sqlite_open(NULL,0,true,0,&err);
        assert(handles[i] && err==F_OK);
    }
    assert(fang_sqlite_open(NULL,0,true,0,&err)==0 && err==F_LIMIT);
    for (size_t i=0;i<64;i++) fang_sqlite_close(handles[i]);
    return 0;
}
