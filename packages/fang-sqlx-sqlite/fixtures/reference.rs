// Ordinary stock fixture only, copied into the pinned atuin-server Cargo
// workspace by the hosted caller. Uses actual SQLx 0.9.1 migration machinery,
// fixed public source directory and private disposable database files.
use sqlx::migrate::Migrator;
use sqlx::sqlite::{SqliteConnectOptions, SqliteConnection, SqliteJournalMode};
use sqlx::{Connection, Row};
use std::fs::OpenOptions;
use uuid::Uuid;

static MIGRATOR: Migrator = sqlx::migrate!("./src/db/sqlite/migrations");
const PREFIX8_VERSION: i64 = 20260827000000;
const CATALOG: &str = "SELECT type, name, tbl_name, sql FROM main.sqlite_schema WHERE name COLLATE NOCASE = '_sqlx_migrations' OR tbl_name COLLATE NOCASE = '_sqlx_migrations' ORDER BY type, name LIMIT 3";
const LEDGER: &str = "SELECT version, description, CAST(installed_on AS TEXT), CAST(success AS INTEGER), checksum, execution_time, typeof(version), typeof(description), typeof(installed_on), typeof(success), typeof(checksum), typeof(execution_time) FROM main._sqlx_migrations ORDER BY version LIMIT 10";
const STORE: &str = "SELECT id, client_id, host, idx, timestamp, version, tag, data, cek, user_id, CAST(created_at AS TEXT), typeof(id), typeof(client_id), typeof(host), typeof(created_at) FROM main.store ORDER BY user_id, idx LIMIT 3";
const OBJECT: &str = "SELECT COUNT(*) FROM main.sqlite_schema WHERE type = ? AND name = ?";

#[derive(Debug, PartialEq, Eq)]
struct CatalogRow {
    kind: String,
    name: String,
    table: String,
    sql: Option<String>,
}
#[derive(Debug, PartialEq, Eq)]
struct LedgerRow {
    version: i64,
    description: String,
    installed_on: String,
    success: i64,
    checksum: Vec<u8>,
    execution_time: i64,
}
#[derive(Debug, PartialEq, Eq)]
struct StoreRow {
    id: Uuid,
    client: Uuid,
    host: Uuid,
    idx: i64,
    timestamp: i64,
    version: String,
    tag: String,
    data: String,
    cek: String,
    marker: i64,
    created: String,
}

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut output = String::new();
    for byte in bytes { write!(&mut output, "{byte:02x}").unwrap(); }
    output
}
fn uuid(marker: u8) -> Uuid {
    let mut bytes = [0u8; 16];
    bytes[6] = 0x70;
    bytes[8] = 0x80;
    bytes[15] = marker;
    Uuid::from_bytes(bytes)
}

async fn catalog(db: &mut SqliteConnection) -> Vec<CatalogRow> {
    let temp = sqlx::query("SELECT 1 FROM temp.sqlite_schema LIMIT 1")
        .fetch_all(&mut *db).await.unwrap();
    assert!(temp.is_empty());
    let rows = sqlx::query(CATALOG).fetch_all(&mut *db).await.unwrap();
    assert_eq!(rows.len(), 2);
    let output: Vec<CatalogRow> = rows.iter().map(|row| CatalogRow {
        kind: row.try_get(0).unwrap(),
        name: row.try_get(1).unwrap(),
        table: row.try_get(2).unwrap(),
        sql: row.try_get(3).unwrap(),
    }).collect();
    assert_eq!(output[0].kind, "index");
    // Observe actual intrinsic name and NULL SQL rather than assume a
    // raw normalized definition. Native must accept these actual rows.
    assert!(output[0].sql.is_none());
    assert_eq!(output[0].table, "_sqlx_migrations");
    assert_eq!(output[1].kind, "table");
    assert_eq!(output[1].name, "_sqlx_migrations");
    assert_eq!(output[1].table, "_sqlx_migrations");
    let sql = output[1].sql.as_ref().unwrap();
    assert!(!sql.is_empty() && sql.len() <= 1024);
    assert!(!output[0].name.is_empty() && output[0].name.len() <= 128);
    output
}

async fn ledger(db: &mut SqliteConnection, count: usize) -> Vec<LedgerRow> {
    let rows = sqlx::query(LEDGER).fetch_all(&mut *db).await.unwrap();
    assert_eq!(rows.len(), count);
    rows.iter().map(|row| {
        // CAST preserves the actual text/integer only after verifying native
        // storage classes; avoids SQLx declared TIMESTAMP/BOOLEAN coercion.
        for (i, ty) in ["integer", "text", "text", "integer", "blob", "integer"].iter().enumerate() {
            assert_eq!(row.try_get::<String, _>(6 + i).unwrap(), *ty);
        }
        let value = LedgerRow {
            version: row.try_get(0).unwrap(), description: row.try_get(1).unwrap(),
            installed_on: row.try_get(2).unwrap(), success: row.try_get(3).unwrap(),
            checksum: row.try_get(4).unwrap(), execution_time: row.try_get(5).unwrap(),
        };
        assert!(!value.installed_on.is_empty());
        assert_eq!(value.success, 1);
        assert!(value.execution_time >= -1);
        assert_eq!(value.checksum.len(), 48);
        value
    }).collect()
}

async fn ordinary(db: &mut SqliteConnection, count: usize) -> Vec<StoreRow> {
    let rows = sqlx::query(STORE).fetch_all(&mut *db).await.unwrap();
    assert_eq!(rows.len(), count);
    rows.iter().map(|row| {
        for col in [11usize, 12, 13] {
            assert_eq!(row.try_get::<String, _>(col).unwrap(), "blob");
        }
        assert_eq!(row.try_get::<String, _>(14).unwrap(), "text");
        let value = StoreRow {
            id: row.try_get(0).unwrap(), client: row.try_get(1).unwrap(), host: row.try_get(2).unwrap(),
            idx: row.try_get(3).unwrap(), timestamp: row.try_get(4).unwrap(),
            version: row.try_get(5).unwrap(), tag: row.try_get(6).unwrap(),
            data: row.try_get(7).unwrap(), cek: row.try_get(8).unwrap(),
            marker: row.try_get(9).unwrap(), created: row.try_get(10).unwrap(),
        };
        assert!(!value.created.is_empty());
        value
    }).collect()
}

async fn seed_ordinary_pair(db: &mut SqliteConnection) {
    // A nonfunctional synthetic referential parent marker, not a real
    // account, credential, registration, login or session. The required
    // public stock schema fields contain inert fixture placeholders only.
    let mut tx = db.begin().await.unwrap();
    sqlx::query("INSERT INTO users(id, username, email, password) VALUES(?, ?, ?, ?)")
        .bind(7i64).bind("fixture-reference-marker").bind("fixture.invalid")
        .bind("fixture-not-a-credential").execute(&mut *tx).await.unwrap();
    for (marker, id, idx) in [(7i64, 1u8, 1i64), (8i64, 2u8, 2i64)] {
        sqlx::query("INSERT INTO store(id, client_id, host, idx, timestamp, version, tag, data, cek, user_id) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
            .bind(uuid(id)).bind(uuid(id + 10)).bind(uuid(id + 20))
            .bind(idx).bind(9007199254740993i64 + idx)
            .bind("v1").bind("fixture").bind("synthetic").bind("fixture-cek")
            .bind(marker).execute(&mut *tx).await.unwrap();
    }
    tx.commit().await.unwrap();
}

async fn object_count(db: &mut SqliteConnection, kind: &str, name: &str) -> i64 {
    sqlx::query_scalar::<_, i64>(OBJECT).bind(kind).bind(name)
        .fetch_one(&mut *db).await.unwrap()
}
async fn final_catalog_checks(db: &mut SqliteConnection) {
    assert_eq!(object_count(db, "table", "store").await, 1);
    assert_eq!(object_count(db, "index", "record_uniq").await, 1);
    assert_eq!(object_count(db, "table", "history").await, 1);
    assert_eq!(object_count(db, "table", "store_idx_cache").await, 0);
    assert_eq!(object_count(db, "index", "store_idx_cache_uniq").await, 0);
}

fn emit(catalog_rows: &[CatalogRow], ledger: &[LedgerRow], store: &[StoreRow]) {
    println!("CATALOG {} {}", hex(catalog_rows[0].name.as_bytes()),
        hex(catalog_rows[1].sql.as_ref().unwrap().as_bytes()));
    for row in ledger {
        println!("LEDGER {} {} {} {}", row.version, row.description, row.success, hex(&row.checksum));
    }
    println!("STORE_COUNT {}", store.len());
    for row in store {
        println!("STORE {} {} {} {} {} {} {} {} {} {}", hex(row.id.as_bytes()),
            hex(row.client.as_bytes()), hex(row.host.as_bytes()), row.idx, row.timestamp,
            row.version, row.tag, row.data, row.cek, row.marker);
    }
    println!("STOCK_SQLITE_COMPLETE");
}

fn verify_ledger_identity(rows: &[LedgerRow]) {
    assert_eq!(MIGRATOR.iter().count(), 9);
    for (row, migration) in rows.iter().zip(MIGRATOR.iter()) {
        assert!(!migration.no_tx);
        assert_eq!(row.version, migration.version);
        assert_eq!(row.description.as_str(), &*migration.description);
        assert_eq!(row.checksum.as_slice(), &*migration.checksum);
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let mut args = std::env::args();
    let _program = args.next().unwrap();
    let mode = args.next().unwrap();
    let path = args.next().unwrap();
    assert!(args.next().is_none());
    assert!(matches!(mode.as_str(),
        "prepare-empty" | "prepare-prefix8" | "prepare-rollback" | "stock-full" | "stock-upgrade" |
        "validate-empty" | "validate-retained"));
    let create = matches!(mode.as_str(), "prepare-empty" | "prepare-prefix8" | "prepare-rollback" | "stock-full");
    if create {
        drop(OpenOptions::new().write(true).create_new(true).open(&path).unwrap());
    }
    // Only the controlled hosted caller supplies a path it owns; existing
    // modes never create a database. No application source/user DB path.
    let opts = SqliteConnectOptions::new().filename(&path)
        .journal_mode(SqliteJournalMode::Wal).create_if_missing(create);
    let mut db = SqliteConnection::connect_with(&opts).await.unwrap();
    let engine = sqlx::query("SELECT sqlite_version(), sqlite_source_id()").fetch_one(&mut db).await.unwrap();
    let version: String = engine.try_get(0).unwrap();
    let source_id: String = engine.try_get(1).unwrap();
    println!("SQLITE_ENGINE {}|{}", version, source_id);

    if mode == "prepare-empty" || mode == "prepare-rollback" || mode == "stock-full" {
        MIGRATOR.run_to(0, &mut db).await.unwrap();
        let initial_catalog = catalog(&mut db).await;
        assert!(ledger(&mut db, 0).await.is_empty());
        if mode == "prepare-empty" {
            // Fixed independently observed stock migration checksums, from
            // the actual compiled SQLx migration source resolver/macro.
            assert_eq!(MIGRATOR.iter().count(), 9);
            for migration in MIGRATOR.iter() {
                assert!(!migration.no_tx);
                assert_eq!(migration.checksum.len(), 48);
                println!("SOURCE {} {} {}", migration.version, migration.description,
                    hex(migration.checksum.as_ref()));
            }
            emit(&initial_catalog, &[], &[]);
        } else if mode == "prepare-rollback" {
            // Fixed benign conflict outside the SQLx ledger. This makes
            // the actual second stock span fail after CREATE TABLE store.
            sqlx::query("CREATE TABLE fixture_conflict(id INTEGER)").execute(&mut db).await.unwrap();
            sqlx::query("CREATE INDEX record_uniq ON fixture_conflict(id)").execute(&mut db).await.unwrap();
            assert_eq!(object_count(&mut db, "table", "store").await, 0);
            let current_catalog = catalog(&mut db).await;
            assert_eq!(current_catalog, initial_catalog);
            emit(&current_catalog, &[], &[]);
        } else {
            MIGRATOR.run(&mut db).await.unwrap();
            let after_catalog = catalog(&mut db).await;
            assert_eq!(after_catalog, initial_catalog);
            let rows = ledger(&mut db, 9).await;
            verify_ledger_identity(&rows);
            final_catalog_checks(&mut db).await;
            let stored = ordinary(&mut db, 0).await;
            emit(&after_catalog, &rows, &stored);
        }
    } else if mode == "prepare-prefix8" {
        MIGRATOR.run_to(PREFIX8_VERSION, &mut db).await.unwrap();
        let rows = ledger(&mut db, 8).await;
        verify_ledger_identity(&rows);
        seed_ordinary_pair(&mut db).await;
        let stored = ordinary(&mut db, 2).await;
        assert_eq!((stored[0].marker, stored[1].marker), (7, 8));
        let current_catalog = catalog(&mut db).await;
        emit(&current_catalog, &rows, &stored);
    } else if mode == "stock-upgrade" {
        let before_catalog = catalog(&mut db).await;
        let before = ledger(&mut db, 8).await;
        let before_store = ordinary(&mut db, 2).await;
        assert_eq!((before_store[0].marker, before_store[1].marker), (7, 8));
        MIGRATOR.run(&mut db).await.unwrap();
        let after_catalog = catalog(&mut db).await;
        assert_eq!(after_catalog, before_catalog);
        let after = ledger(&mut db, 9).await;
        verify_ledger_identity(&after);
        assert_eq!(&after[..8], before.as_slice()); // all six fields, same DB
        let stored = ordinary(&mut db, 1).await;
        assert_eq!(stored[0], before_store[0]); // every ordinary field
        final_catalog_checks(&mut db).await;
        emit(&after_catalog, &after, &stored);
    } else {
        let count = if mode == "validate-retained" { 1 } else { 0 };
        let before_catalog = catalog(&mut db).await;
        let before = ledger(&mut db, 9).await;
        verify_ledger_identity(&before);
        let before_store = ordinary(&mut db, count).await;
        if count == 1 { assert_eq!(before_store[0].marker, 7); }
        // Actual stock read/validation after native apply or complete no-op.
        MIGRATOR.run(&mut db).await.unwrap();
        let after_catalog = catalog(&mut db).await;
        let after = ledger(&mut db, 9).await;
        let stored = ordinary(&mut db, count).await;
        assert_eq!(after_catalog, before_catalog);
        assert_eq!(after, before);
        assert_eq!(stored, before_store);
        final_catalog_checks(&mut db).await;
        emit(&after_catalog, &after, &stored);
    }
    db.close().await.unwrap();
}
