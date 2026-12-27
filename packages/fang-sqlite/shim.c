#include "shim.h"
#include "sqlite3.h"
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <math.h>

#define SLOTS 64u
#define MAX_SQL 65536u
#define MAX_VALUE 1048576u
#define MAX_PARAMS 128u
#define MAX_BIND_BYTES (4u * MAX_VALUE)
#define MAX_COLUMNS 64u
#define MAX_PATH 4095u
#define VM_TICKS 1000u
#define MAX_BUSY_MS 5000u

/* Each slot has a stable lock. No handle is a pointer; stale generations are
 * rejected before dereferencing anything. Different DBs do not share an
 * operation lock. Only the bounded slot registry is process-global. */
typedef struct {
    pthread_mutex_t lock;
    uint64_t generation;
    sqlite3 *db;
    sqlite3_stmt *stmt;
    bool row, done, internal_tx, poisoned;
    size_t params, bound, bind_bytes;
    int width; /* Columns of the first row, or 0 before it. */
    unsigned ticks;
} slot;
static slot slots[SLOTS];
static pthread_once_t once = PTHREAD_ONCE_INIT;
static bool initialized;
static void init(void) {
    for (size_t i=0; i<SLOTS; ++i)
        if (pthread_mutex_init(&slots[i].lock, NULL) != 0) return;
    initialized = true;
}

static int32_t result(int rc) {
    switch (rc & 255) {
    case SQLITE_OK: return F_OK;
    case SQLITE_ROW: return F_ROW;
    case SQLITE_DONE: return F_DONE;
    case SQLITE_BUSY: case SQLITE_LOCKED: return F_BUSY;
    case SQLITE_CONSTRAINT: return F_CONSTRAINT;
    case SQLITE_TOOBIG: case SQLITE_FULL: return F_LIMIT;
    case SQLITE_NOMEM: return F_MEMORY;
    case SQLITE_INTERRUPT: return F_INTERRUPTED;
    case SQLITE_ERROR: case SQLITE_AUTH: case SQLITE_RANGE: return F_INPUT;
    case SQLITE_CORRUPT: case SQLITE_NOTADB: return F_DATA;
    default: return F_DATABASE;
    }
}
static slot *acquire(uint64_t id) {
    if (!id || pthread_once(&once, init) != 0 || !initialized) return NULL;
    uint64_t n=id-1;
    slot *s=&slots[n%SLOTS];
    if (pthread_mutex_lock(&s->lock) != 0) return NULL;
    if (!s->db || s->generation != n/SLOTS) {
        pthread_mutex_unlock(&s->lock);
        return NULL;
    }
    return s;
}
static int32_t release(slot *s, int32_t rc) {
    pthread_mutex_unlock(&s->lock);
    return rc;
}
static void finish(slot *s) {
    if (s->stmt) sqlite3_finalize(s->stmt);
    s->stmt=NULL; s->row=false; s->done=false; s->params=0; s->bound=0; s->bind_bytes=0; s->width=0;
}
static int progress(void *context) {
    slot *s=context;
    if (!s->ticks) return 1;
    --s->ticks;
    return s->ticks == 0;
}
static int authorize(void *context, int action, const char *a, const char *b,
                     const char *db, const char *trigger) {
    (void)a; (void)b; (void)db; (void)trigger;
    slot *s=context;
    switch (action) {
    case SQLITE_ATTACH: case SQLITE_DETACH: case SQLITE_PRAGMA:
    case SQLITE_CREATE_VTABLE: case SQLITE_DROP_VTABLE: return SQLITE_DENY;
    case SQLITE_TRANSACTION: case SQLITE_SAVEPOINT:
        return s->internal_tx ? SQLITE_OK : SQLITE_DENY;
    default: return SQLITE_OK;
    }
}

uint64_t fang_sqlite_open(const uint8_t *path, size_t n, bool memory, uint32_t busy,
                         int32_t *err) {
    if (!err) return 0;
    *err=F_INPUT;
    if (sqlite3_libversion_number()!=3055000 || sqlite3_threadsafe()!=1 ||
        !sqlite3_compileoption_used("OMIT_LOAD_EXTENSION")) { *err=F_DATABASE; return 0; }
    if (busy>MAX_BUSY_MS || (memory && n!=0) ||
        (!memory && (!path || !n || n>MAX_PATH || memchr(path,0,n)))) return 0;
    char name[MAX_PATH+1];
    if (memory) memcpy(name, ":memory:", 9);
    else {
        memcpy(name,path,n); name[n]=0;
        if (strcmp(name,":memory:")==0 || strncmp(name,"file:",5)==0) return 0;
    }
    if (pthread_once(&once, init)!=0 || !initialized) { *err=F_DATABASE; return 0; }
    for (size_t i=0; i<SLOTS; ++i) {
        slot *s=&slots[i];
        if (pthread_mutex_trylock(&s->lock)!=0) continue;
        if (s->db || s->generation>=UINT64_MAX/SLOTS-1) {
            pthread_mutex_unlock(&s->lock); continue;
        }
        sqlite3 *db=NULL;
        int flags=SQLITE_OPEN_READWRITE|SQLITE_OPEN_CREATE|SQLITE_OPEN_FULLMUTEX|SQLITE_OPEN_NOFOLLOW;
        if (memory) flags|=SQLITE_OPEN_MEMORY;
        int rc=sqlite3_open_v2(name,&db,flags,NULL);
        if (rc==SQLITE_OK && sqlite3_db_readonly(db,"main")!=0) rc=SQLITE_READONLY;
        if (rc==SQLITE_OK) rc=sqlite3_db_config(db,SQLITE_DBCONFIG_DEFENSIVE,1,NULL);
        if (rc==SQLITE_OK) rc=sqlite3_db_config(db,SQLITE_DBCONFIG_TRUSTED_SCHEMA,0,NULL);
        if (rc==SQLITE_OK) rc=sqlite3_busy_timeout(db,(int)busy);
        if (rc==SQLITE_OK) {
            sqlite3_limit(db,SQLITE_LIMIT_LENGTH,MAX_VALUE);
            sqlite3_limit(db,SQLITE_LIMIT_SQL_LENGTH,MAX_SQL);
            sqlite3_limit(db,SQLITE_LIMIT_COLUMN,MAX_COLUMNS);
            sqlite3_limit(db,SQLITE_LIMIT_VARIABLE_NUMBER,MAX_PARAMS);
            sqlite3_limit(db,SQLITE_LIMIT_EXPR_DEPTH,100);
            sqlite3_limit(db,SQLITE_LIMIT_COMPOUND_SELECT,16);
            sqlite3_limit(db,SQLITE_LIMIT_TRIGGER_DEPTH,16);
            sqlite3_limit(db,SQLITE_LIMIT_VDBE_OP,100000);
            sqlite3_limit(db,SQLITE_LIMIT_ATTACHED,0);
            rc=sqlite3_set_authorizer(db,authorize,s);
        }
        if (rc!=SQLITE_OK) {
            if (db) sqlite3_close(db);
            *err=result(rc); pthread_mutex_unlock(&s->lock); return 0;
        }
        s->db=db; s->poisoned=false; s->internal_tx=false; s->ticks=VM_TICKS;
        ++s->generation;
        sqlite3_progress_handler(db,1000,progress,s);
        uint64_t id=s->generation*SLOTS+i+1;
        *err=F_OK; pthread_mutex_unlock(&s->lock); return id;
    }
    *err=F_LIMIT; return 0;
}
void fang_sqlite_close(uint64_t id) {
    slot *s=acquire(id); if (!s) return;
    finish(s);
    /* There are no other statements or retained SQLite pointers, so close
       rolls back any unfinished transaction and releases the file. */
    sqlite3_close_v2(s->db); s->db=NULL;
    pthread_mutex_unlock(&s->lock);
}
int32_t fang_sqlite_prepare(uint64_t id,const uint8_t *sql,size_t n,size_t count,bool query,bool in_tx) {
    if (!sql || !n || n>MAX_SQL || count>MAX_PARAMS || memchr(sql,0,n)) return F_INPUT;
    slot *s=acquire(id); if (!s) return F_CLOSED;
    if (s->stmt || s->poisoned || in_tx==!!sqlite3_get_autocommit(s->db)) return release(s,F_STATE);
    /* nByte is the exact slice length; SQLite does not retain the input. */
    s->ticks=VM_TICKS;
    const char *tail=NULL;
    int rc=sqlite3_prepare_v3(s->db,(const char*)sql,(int)n,0,&s->stmt,&tail);
    if (rc!=SQLITE_OK) { finish(s); return release(s,result(rc)); }
    if (!s->stmt || !tail || tail<(const char*)sql || tail>(const char*)sql+n) {
        finish(s); return release(s,F_INPUT);
    }
    for (const char *p=tail; p<(const char*)sql+n; ++p)
        if (!isspace((unsigned char)*p)) { finish(s); return release(s,F_INPUT); }
    int cols=sqlite3_column_count(s->stmt);
    if (sqlite3_bind_parameter_count(s->stmt)!=(int)count ||
        (query && (!sqlite3_stmt_readonly(s->stmt) || cols<1 || cols>(int)MAX_COLUMNS)) ||
        (!query && cols!=0)) { finish(s); return release(s,F_INPUT); }
    /* Only anonymous '?' placeholders, in order, and all must be bound. */
    for (size_t i=1;i<=count;++i)
        if (sqlite3_bind_parameter_name(s->stmt,(int)i)) { finish(s); return release(s,F_INPUT); }
    s->params=count;
    return release(s,F_OK);
}
int32_t fang_sqlite_bind(uint64_t id,size_t index,int32_t kind,int64_t integer,double real,
                        const uint8_t *data,size_t n) {
    if (n>MAX_VALUE || (!data && n)) return F_LIMIT;
    slot *s=acquire(id); if (!s) return F_CLOSED;
    if (!s->stmt || s->done || s->row || index!=s->bound+1 || index>s->params)
        return release(s,F_STATE);
    if (n>MAX_BIND_BYTES-s->bind_bytes) return release(s,F_LIMIT);
    static const uint8_t empty=0;
    if (!data) data=&empty;
    int rc;
    switch (kind) {
    case 0: rc=sqlite3_bind_null(s->stmt,(int)index); break;
    case 1: rc=sqlite3_bind_int64(s->stmt,(int)index,integer); break;
    case 2: if (!isfinite(real)) return release(s,F_INPUT);
        rc=sqlite3_bind_double(s->stmt,(int)index,real); break;
    case 3: rc=sqlite3_bind_text(s->stmt,(int)index,(const char*)data,(int)n,SQLITE_TRANSIENT); break;
    case 4: rc=sqlite3_bind_blob(s->stmt,(int)index,data,(int)n,SQLITE_TRANSIENT); break;
    default: return release(s,F_INPUT);
    }
    if (rc==SQLITE_OK) { ++s->bound; s->bind_bytes+=n; }
    return release(s,result(rc));
}
int32_t fang_sqlite_step(uint64_t id) {
    slot *s=acquire(id); if (!s) return F_CLOSED;
    if (!s->stmt || s->done || s->bound!=s->params) return release(s,F_STATE);
    int rc=sqlite3_step(s->stmt);
    s->row=rc==SQLITE_ROW; s->done=rc!=SQLITE_ROW;
    if (s->row) {
        /* The first step can recompile the statement with another width. The
           caller sizes and charges every row by the first one, so refuse a
           later row that differs. */
        int width=sqlite3_column_count(s->stmt);
        if (!s->width) s->width=width;
        if (width!=s->width) { s->row=false; s->done=true; return release(s,F_DATA); }
    }
    return release(s,result(rc));
}
int32_t fang_sqlite_columns(uint64_t id) {
    slot *s=acquire(id); if (!s) return F_CLOSED;
    if (!s->stmt) return release(s,F_STATE);
    return release(s,sqlite3_column_count(s->stmt));
}
static int cell_type(slot *s,size_t i) {
    if (!s->stmt || !s->row || i>=(size_t)sqlite3_column_count(s->stmt)) return F_STATE;
    return sqlite3_column_type(s->stmt,(int)i);
}
static int32_t bytes(slot *s,size_t i,int type,const void **out,int *n) {
    const void *p=type==SQLITE_TEXT ? (const void*)sqlite3_column_text(s->stmt,(int)i)
                                  : sqlite3_column_blob(s->stmt,(int)i);
    /* A NULL pointer can mean zero-length BLOB or failed conversion. Check
       SQLite's connection error immediately, before any other engine API. */
    if (!p) {
        if (sqlite3_errcode(s->db)==SQLITE_NOMEM) return F_MEMORY;
        if (type==SQLITE_TEXT) return F_DATA;
    }
    *n=sqlite3_column_bytes(s->stmt,(int)i);
    if (*n==0 && sqlite3_errcode(s->db)==SQLITE_NOMEM) return F_MEMORY;
    if (*n<0 || *n>(int)MAX_VALUE) return F_LIMIT;
    if (!p && *n) return F_DATA;
    *out=p;
    return F_OK;
}
int32_t fang_sqlite_cell(uint64_t id,size_t i,int32_t *kind,int64_t *integer,double *real) {
    if (!kind || !integer || !real) return F_INPUT;
    *kind=0; *integer=0; *real=0.0;
    slot *s=acquire(id); if (!s) return F_CLOSED;
    int type=cell_type(s,i);
    switch (type) {
    case SQLITE_NULL: return release(s,0);
    case SQLITE_INTEGER: *kind=1; *integer=sqlite3_column_int64(s->stmt,(int)i); return release(s,0);
    case SQLITE_FLOAT: *kind=2; *real=sqlite3_column_double(s->stmt,(int)i); return release(s,0);
    case SQLITE_TEXT: case SQLITE_BLOB: {
        int n=0; const void *p=NULL;
        int32_t rc=bytes(s,i,type,&p,&n);
        if (rc!=F_OK) return release(s,rc);
        *kind=type==SQLITE_TEXT ? 3 : 4;
        return release(s,n);
    }
    default: return release(s,F_STATE);
    }
}
int32_t fang_sqlite_copy(uint64_t id,size_t i,uint8_t *out,size_t cap) {
    if (cap>MAX_VALUE || (!out && cap)) return F_LIMIT;
    slot *s=acquire(id); if (!s) return F_CLOSED;
    int type=cell_type(s,i);
    if (type!=SQLITE_TEXT && type!=SQLITE_BLOB) return release(s,F_STATE);
    int n=0; const void *p=NULL;
    int32_t rc=bytes(s,i,type,&p,&n);
    if (rc!=F_OK) return release(s,rc);
    if ((size_t)n!=cap) return release(s,F_DATA);
    if (n) memcpy(out,p,(size_t)n);
    return release(s,F_OK);
}
void fang_sqlite_finish(uint64_t id) {
    slot *s=acquire(id); if (!s) return;
    finish(s); pthread_mutex_unlock(&s->lock);
}
int32_t fang_sqlite_tx(uint64_t id,int32_t op) {
    slot *s=acquire(id); if (!s) return F_CLOSED;
    if (s->stmt || s->poisoned) return release(s,F_STATE);
    bool active=!sqlite3_get_autocommit(s->db);
    const char *sql=NULL;
    if (op==0 && !active) sql="BEGIN IMMEDIATE";
    else if (op==1 && active) sql="COMMIT";
    else if (op==2 && active) sql="ROLLBACK";
    else if (op==2 && !active) return release(s,F_OK);
    else return release(s,F_STATE);
    s->ticks=VM_TICKS;
    s->internal_tx=true;
    int rc=sqlite3_exec(s->db,sql,NULL,NULL,NULL);
    s->internal_tx=false;
    if (op==2 && rc!=SQLITE_OK) s->poisoned=true;
    return release(s,result(rc));
}
