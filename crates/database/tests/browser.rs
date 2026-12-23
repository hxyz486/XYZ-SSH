use serde_json::Value;
use std::io::Write;
use xyz_database::Database;

fn sqlite_fixture() -> Vec<u8> {
    // Compact, synthetic two-page file written by SQLite, page_size=512.
    // orders(id INTEGER PRIMARY KEY, label TEXT, password TEXT, amount INTEGER, payload BLOB)
    let mut file = vec![0u8; 1024];
    for (start, hex) in [
        (
            0,
            "53514c69746520666f726d61742033000200010100402020000000000000000200000000000000000000000100000004000000000000000000000001000000000000000000000000000000000000000000000000000000000000000000000000000000000d000000010180000180",
        ),
        (
            384,
            "7e01071719190181577461626c656f72646572736f726465727302435245415445205441424c45206f72646572732028696420494e5445474552205052494d415259204b45592c206c6162656c20544558542c2070617373776f726420544558542c20616d6f756e7420494e54454745522c207061796c6f616420424c4f4229",
        ),
        (512, "0d0000000201c00001e001c0"),
        (
            960,
            "1d81200600192b0200e6b58be8af956578636c756465642d6d61726b657227101e2b0600192b011064656d6f2d316578636c756465642d6d61726b6572f9ff01",
        ),
    ] {
        for j in (0..hex.len()).step_by(2) {
            file[start + j / 2] = u8::from_str_radix(&hex[j..j + 2], 16).unwrap();
        }
    }
    file
}
#[test]
fn sqlite_projection_typed_values_and_wal_notice() {
    let mut bytes = sqlite_fixture();
    bytes[18..20].copy_from_slice(&[2, 2]);
    let db = Database::open("demo.db", bytes).unwrap();
    assert_eq!(db.tables()[0].columns, ["id", "label", "amount", "payload"]);
    assert_eq!(
        db.page("orders", 1, 1).unwrap().rows[0],
        ["43", "demo-1", "-7", "二进制 · 2 字节"]
    );
    assert_eq!(
        db.page("orders", 2, 1).unwrap().rows[0],
        ["160", "测试", "10000", "NULL"]
    );
    assert!(db.notes()[0].contains("WAL"));
    assert_eq!(db.search(None, "测试", false, 20).unwrap()[0].row, 2);
    assert!(
        db.search(None, "excluded-marker", false, 20)
            .unwrap()
            .is_empty()
    );
    assert!(db.page("orders", 3, 1).unwrap().rows.is_empty());
    assert!(db.page("orders", 0, 1).is_err());
    assert!(db.page("orders", 1, 0).is_err());
    let data = db.export("orders", "JSON", "", false).unwrap();
    let value: Value = serde_json::from_slice(&data).unwrap();
    assert_eq!(value[1]["payload"], Value::Null);
    assert!(!value.to_string().contains("excluded-marker"));
}
#[test]
fn malformed_main_files_are_rejected() {
    let mut data = sqlite_fixture();
    for len in [1, 87, 513, 1023] {
        assert!(Database::open("sample.db", data[..len].to_vec()).is_err())
    }
    for (at, n) in [(16, 0), (19, 7), (100, 255), (512, 5), (520, 255), (960, 0)] {
        let orig = data[at];
        data[at] = n;
        assert!(Database::open("sample.db", data.clone()).is_err(), "{at}");
        data[at] = orig;
    }
}
#[test]
fn many_pages_search_and_fully_filtered_export() {
    let mut sql="CREATE TABLE orders(id INT, order_no TEXT, amount DECIMAL(8,2), password TEXT); CREATE TABLE empty(id INT);".to_string();
    for i in 1..=120 {
        sql.push_str(&format!(
            "INSERT INTO orders VALUES ({i},'DD-{i:05}',12.30,'excluded-marker');"
        ));
    }
    sql.push_str("INSERT INTO shipments(id,order_no) VALUES (903,'DD-00103');");
    let db = Database::open("orders.sql", sql.into_bytes()).unwrap();
    assert_eq!(db.tables().len(), 3);
    assert_eq!(db.page("empty", 1, 20).unwrap().total, 0);
    let hits = db.search(None, "dd-00103", false, 50).unwrap();
    assert_eq!(hits.len(), 2);
    assert_eq!(hits[0].row, 103);
    let p = db.page("orders", 3, 50).unwrap();
    assert_eq!(p.total, 120);
    assert_eq!(p.rows.len(), 20);
    assert_eq!(p.rows[2], ["103", "DD-00103", "12.30"]);
    assert_eq!(
        db.search(Some("orders"), "^DD-0010[0-9]$", true, 50)
            .unwrap()
            .len(),
        10
    );
    assert!(
        db.search(Some("orders"), "^DD-0010[0-9]$", false, 50)
            .unwrap()
            .is_empty()
    );
    assert!(db.search(None, "(", true, 20).is_err());
    let all = db.export("orders", "json", "", false).unwrap();
    assert_eq!(
        serde_json::from_slice::<Value>(&all)
            .unwrap()
            .as_array()
            .unwrap()
            .len(),
        120
    );
    let csv = db.export("orders", "csv", "^DD-0010[0-9]$", true).unwrap();
    assert_eq!(String::from_utf8(csv).unwrap().lines().count(), 11);
}
#[test]
fn mysql_comments_and_gzip_and_reordered_columns() {
    let sql = r#"-- example
    /*!40101 SET NAMES utf8 */;
    CREATE DATABASE /*!32312 IF NOT EXISTS*/ demo;
    USE demo; DROP TABLE IF EXISTS orders;
    CREATE TABLE [orders] (id INT, password TEXT, label VARCHAR(50), PRIMARY KEY (id)) ENGINE=InnoDB;
    INSERT INTO orders VALUES (1,'excluded-marker','quoted ; ) ''value''');
    REPLACE INTO orders(label,id) VALUES ('test, two',2);
    INSERT IGNORE INTO orders(id,label) VALUES (3,'quote\'s');
    "#;
    let mut zip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
    zip.write_all(sql.as_bytes()).unwrap();
    let db = Database::open("dump.sql.gz", zip.finish().unwrap()).unwrap();
    let p = db.page("orders", 1, 3).unwrap();
    assert_eq!(p.rows[0], ["1", "quoted ; ) 'value'"]);
    assert_eq!(p.rows[1], ["2", "test, two"]);
    assert_eq!(p.rows[2], ["3", "quote's"]);
}
#[test]
fn refuse_ambiguous_sql() {
    for sql in [
        "INSERT INTO sample VALUES (1,'data');",
        "INSERT INTO sample(id,id) VALUES(1,'data');",
        "INSERT INTO sample(id) VALUES(1),(now());",
        "INSERT INTO sample(id) VALUES(1); ALTER TABLE sample DROP id;",
        "INSERT INTO sample(id) VALUES(1); USE other;",
        "CREATE TABLE sample (id INT, password TEXT); INSERT INTO sample VALUES (2);",
        "INSERT INTO sample(id) VALUES(1); INSERT INTO sample VALUES(2);",
        "INSERT INTO sample(id) VALUES(1); INSERT INTO sample(password) VALUES('x');",
        "INSERT INTO sample(id) VALUES(1); UPDATE sample SET id=2;",
        "INSERT INTO sample(id) VALUES(1)",
        "/*!40101 SET SQL_MODE='NO_BACKSLASH_ESCAPES' */;INSERT INTO sample(id) VALUES(1);",
    ] {
        assert!(
            Database::open("snapshot.sql", sql.as_bytes().to_vec()).is_err(),
            "{sql}"
        )
    }
}
#[test]
fn csv_escape_and_hidden_notes() {
    let csv = "id,accessToken,密码,remark,price\n1,excluded-marker,excluded-marker,=123,-24\n2,x,x,token=excluded-marker,80\n3,x,x,\"hello, world\",20\n";
    let db = Database::open("demo.csv", csv.as_bytes().to_vec()).unwrap();
    let p = db.page("demo", 1, 3).unwrap();
    assert_eq!(p.columns, ["id", "remark", "price"]);
    assert_eq!(p.rows[1][1], "已遮蔽");
    let out = String::from_utf8(db.export("demo", "csv", "", false).unwrap()).unwrap();
    assert!(!out.contains("excluded-marker"));
    assert!(out.contains("'=123,-24"));
    assert!(out.contains("\"hello, world\""));
}
#[test]
fn json_tables_and_sparse_lines() {
    let data=br#"{"users":[{"id":42,"display":"demo","password":"excluded-marker","nested":{"token":"excluded-marker"}}],"sessions":[{"id":"x"}]}"#;
    let db = Database::open("demo.json", data.to_vec()).unwrap();
    assert_eq!(db.tables().len(), 1);
    assert!(db.search(None, "excluded", false, 100).unwrap().is_empty());
    let jsonl = b"{\"id\":1}\n{\"name\":\"two\"}\n";
    let db = Database::open("demo.jsonl", jsonl.to_vec()).unwrap();
    assert_eq!(db.page("demo", 1, 2).unwrap().rows[0], ["1", "NULL"]);
}
#[test]
fn can_share_across_workers() {
    fn check<T: Send + Sync>() {}
    check::<Database>();
}
