use xyz_database::{Database, business_summary, is_business_table};

fn le16(b: &mut [u8], i: usize, value: usize) {
    b[i..i + 2].copy_from_slice(&(value as u16).to_le_bytes());
}
fn le32(b: &mut [u8], i: usize, value: usize) {
    b[i..i + 4].copy_from_slice(&(value as u32).to_le_bytes());
}
fn be(b: &mut [u8], i: usize, size: usize, value: usize) {
    b[i..i + size].copy_from_slice(&(value as u64).to_be_bytes()[8 - size..]);
}

fn pg_page(payload: &[u8], count: usize) -> Vec<u8> {
    let mut page = vec![0u8; 8192];
    let length = 24 + payload.len();
    let start = 8192 - length.next_multiple_of(8);
    for (j, v) in [28, start, 8192, 8196].into_iter().enumerate() {
        le16(&mut page, 12 + 2 * j, v)
    }
    le32(&mut page, 24, start | (1 << 15) | (length << 17));
    le16(&mut page, start + 18, count);
    page[start + 22] = 24;
    page[start + 24..start + length].copy_from_slice(payload);
    page
}
fn pg_catalogs() -> (Vec<u8>, Vec<u8>) {
    let mut rel = vec![0; 118];
    le32(&mut rel, 0, 23456);
    rel[4..10].copy_from_slice(b"orders");
    le32(&mut rel, 68, 2200);
    le32(&mut rel, 88, 45678);
    rel[115] = b'r';
    le16(&mut rel, 116, 2);

    let mut attrs = vec![];
    for (n, name, oid, len) in [(2, "password", 25, 65535), (1, "qty", 23, 4)] {
        let mut field = vec![0; 102];
        le32(&mut field, 0, 23456);
        field[4..4 + name.len()].copy_from_slice(name.as_bytes());
        le32(&mut field, 68, oid);
        le16(&mut field, 76, len);
        le16(&mut field, 78, n);
        field[93] = b'i';
        attrs.extend(pg_page(&field, 24));
    }
    (pg_page(&rel, 33), attrs)
}
fn pg_open(from_catalog: bool, data: Vec<u8>) -> Result<Database, String> {
    let (class, attrs) = pg_catalogs();
    let root = "/pg/base/16384";
    let (name, first) = if from_catalog {
        ("1259", class.clone())
    } else {
        ("45678", data.clone())
    };
    Database::open_with(&format!("{root}/{name}"), first, |path, limit| {
        let buf = match path.strip_prefix("/pg/base/16384/").unwrap() {
            "PG_VERSION" => b"14\n".to_vec(),
            "1259" => class.clone(),
            "1249" => attrs.clone(),
            "45678" => data.clone(),
            _ => panic!("unexpected read"),
        };
        assert!(buf.len() < limit);
        Ok(buf)
    })
}
#[test]
fn postgres_catalog_and_single_segment() {
    for all in [false, true] {
        // A non-UTF8 text field excluded by projection must never be decoded.
        let page = pg_page(&[42, 0, 0, 0, 11, 255, 255, 255, 255], 2);
        let db = pg_open(all, page).unwrap();
        let rows = db.page("orders", 1, 10).unwrap();
        assert_eq!(rows.columns, ["qty"]);
        assert_eq!(rows.rows, [["42"]]);
        assert!(db.notes()[0].contains("PostgreSQL 14"));
        let empty = pg_open(all, Vec::new()).unwrap();
        assert_eq!(empty.tables()[0].rows, 0);
    }
}
#[test]
fn postgres_rejects_damaged_or_missing_pages() {
    let mut page = pg_page(&[42, 0, 0, 0], 1);
    le16(&mut page, 12, 10000);
    assert!(pg_open(false, page).is_err());
    assert!(pg_open(true, vec![0; 1234]).is_err());
    assert!(
        Database::open_with("/pg/base/1000/1259", vec![], |_, _| Err("denied".into())).is_err()
    );
    assert!(Database::open_with("/pg/base/../1259", vec![], |_, _| panic!()).is_err());
}

fn frm() -> Vec<u8> {
    let mut b = vec![0; 512];
    b[..3].copy_from_slice(&[254, 1, 10]);
    b[64..67].copy_from_slice(b"//\0");
    le32(&mut b, 67, 128);
    let form = 128;
    le16(&mut b, form + 258, 1);
    let rec = form + 288;
    le16(&mut b, rec + 3, 11);
    b[rec + 5] = 2;
    b[rec + 13] = 3;
    let names = b"\xffqty\xff\0";
    b[rec + 17..rec + 17 + names.len()].copy_from_slice(names);
    le16(&mut b, form + 268, names.len());
    le16(&mut b, 6, 80);
    b[80..82].copy_from_slice(&[1, 1]);
    b[90] = 1;
    le16(&mut b, 94, 1);
    le16(&mut b, 101, 4);
    b[103..112].copy_from_slice(b"\xffPRIMARY\xff");
    b
}
fn myi(size: usize, dynamic: bool) -> Vec<u8> {
    let mut index = vec![0; 320];
    index[..4].copy_from_slice(&[254, 254, 7, 1]);
    for (off, value) in [
        (4, usize::from(dynamic)),
        (6, 320),
        (8, 176),
        (10, 100),
        (12, 176),
        (308, 1),
        (315, 4),
    ] {
        be(&mut index, off, 2, value)
    }
    for (off, value) in [
        (28, 1),
        (36, usize::from(!dynamic)),
        (44, if dynamic { 1 } else { 2 }),
        (60, 320),
        (68, size),
    ] {
        be(&mut index, off, 8, value)
    }
    be(&mut index, 176 + 44, 4, 5);
    be(&mut index, 176 + 64, 4, 2);
    index
}
#[test]
fn myisam_active_rows_only_static_and_dynamic() {
    for (dynamic, data) in [
        (false, vec![1, 42, 0, 0, 0, 0, 99, 0, 0, 0]),
        (true, vec![1, 0, 5, 1, 42, 0, 0, 0]),
    ] {
        let db = Database::open_with(
            "/app/orders.MYI",
            myi(data.len(), dynamic),
            |path, limit| match path {
                "/app/orders.frm" => Ok(frm()),
                "/app/orders.MYD" => {
                    assert_eq!(data.len() + 1, limit);
                    Ok(data.clone())
                }
                _ => panic!(),
            },
        )
        .unwrap();
        let rows = db.page("orders", 1, 8).unwrap();
        assert_eq!(rows.columns, ["qty"]);
        assert_eq!(rows.rows, [["42"]]);
    }
}
#[test]
fn myisam_requires_whole_matching_pair() {
    let data = vec![1, 42, 0, 0, 0, 0, 99, 0, 0, 0];
    let wrong = myi(11, false);
    assert!(
        Database::open_with("/app/orders.MYD", data, |path, _| match path {
            "/app/orders.frm" => Ok(frm()),
            "/app/orders.MYI" => Ok(wrong.clone()),
            _ => panic!(),
        })
        .is_err()
    );
    assert!(Database::open_with("/app/tokens.MYD", vec![], |_, _| panic!()).is_err());
}
fn ibd() -> Vec<u8> {
    let mut b = vec![0; 4 * 16384];
    let p = &mut b[3 * 16384..];
    be(p, 4, 4, 3);
    p[8..16].fill(255);
    for (off, v) in [
        (24, 0x45bf),
        (40, 160),
        (42, 0x8000),
        (54, 1),
        (97, 128 - 99),
        (126, 112 + 16384 - 128),
    ] {
        be(p, off, 2, v)
    }
    be(p, 66, 8, 755);
    be(p, 128, 4, 42);
    b
}
#[test]
fn innodb_compact_leaf_and_deletion_marker() {
    let load = |b| {
        Database::open_with("/app/orders.ibd", b, |path, _| {
            assert_eq!(path, "/app/orders.frm");
            Ok(frm())
        })
    };
    let mut b = ibd();
    assert_eq!(
        load(b.clone()).unwrap().page("orders", 1, 10).unwrap().rows,
        [["42"]]
    );
    b[3 * 16384 + 123] = 32;
    assert_eq!(load(b.clone()).unwrap().tables()[0].rows, 0);
    b[3 * 16384 + 24] = 0;
    assert!(load(b).is_err());
}

fn annotated_frm() -> Vec<u8> {
    custom_frm([
        ("id", 3, 11, 0, 1, ""),
        ("user_id", 3, 11, 0, 5, ""),
        ("sum_net", 246, 12, 0x203, 9, "实际到账金额"),
        ("status", 1, 1, 0, 14, "提现状态：0待审核,6成功,7已取消"),
    ])
}
fn custom_frm<const N: usize>(definitions: [(&str, u8, usize, usize, u8, &str); N]) -> Vec<u8> {
    let mut data = frm();
    data.resize(1024, 0);
    data[416..].fill(0);
    le16(&mut data, 128 + 258, definitions.len());
    let mut names = vec![255];
    let mut comments = Vec::new();
    for (i, (name, kind, width, flags, offset, comment)) in definitions.into_iter().enumerate() {
        let p = 416 + 17 * i;
        le16(&mut data, p + 3, width);
        data[p + 5] = offset;
        le16(&mut data, p + 8, flags);
        data[p + 13] = kind;
        le16(&mut data, p + 15, comment.len());
        comments.extend_from_slice(comment.as_bytes());
        names.extend_from_slice(name.as_bytes());
        names.push(255);
    }
    names.push(0);
    le16(&mut data, 128 + 268, names.len());
    le16(&mut data, 128 + 284, comments.len());
    let p = 416 + 17 * definitions.len();
    let q = p + names.len();
    data[p..q].copy_from_slice(&names);
    data[q..q + comments.len()].copy_from_slice(&comments);
    data
}

#[test]
fn schema_preflight_requires_a_supported_unambiguous_projection() {
    let schema = annotated_frm();
    for name in [
        "withdraw",
        "/db/withdraw.frm",
        r"D:\data\wallet_withdrawals.IBD",
    ] {
        assert!(is_business_table(name, &schema));
    }
    for name in [
        "",
        "orders.frm",
        "admin_withdraw.frm",
        "/db/../withdraw.frm",
        "withdraw.txt",
    ] {
        assert!(!is_business_table(name, &schema));
    }
    assert!(!is_business_table("withdraw", &frm()));
    assert!(!is_business_table("withdraw", &schema[..300]));
    let mut oversized = schema.clone();
    oversized.resize(128 * 1024 + 1, 0);
    assert!(!is_business_table("withdraw", &oversized));
}

#[test]
fn business_summary_withdrawal_uses_actual_amount_and_validates_pair() {
    let mut data = ibd();
    let p = 3 * 16384 + 145;
    data[p..p + 10].copy_from_slice(&[0, 0, 0, 17, 128, 0, 3, 232, 1, 6]);
    let path = r"D:\offline\sample_cashouts.IBD";
    let out = business_summary(path, data.clone(), annotated_frm())
        .unwrap()
        .join("\n");
    assert!(
        out.contains("合计 1000.01 元") && out.contains("1 人中有 1 人"),
        "{out}"
    );
    assert!(out.contains("6 标为提现成功"));
    assert!(business_summary("sales.csv", data.clone(), annotated_frm()).is_err());
    assert!(business_summary("sales.ibd", data.clone(), annotated_frm()).is_err());
    assert!(business_summary("credentials.ibd", data.clone(), annotated_frm()).is_err());
    assert!(business_summary(path, data.clone(), vec![0; 12]).is_err());
    assert!(business_summary(path, data.clone(), vec![0; 128 * 1024 + 1]).is_err());
    data[p + 9] = 9;
    let out = business_summary(path, data, annotated_frm())
        .unwrap()
        .join("\n");
    assert!(out.contains("状态码映射") && !out.contains("合计 1000"));
}

#[test]
fn business_summary_decodes_person_only_in_the_labeled_state() {
    let mut data = ibd();
    let p = &mut data[3 * 16384..];
    be(p, 40, 2, 220);
    be(p, 54, 2, 2);
    be(p, 126, 2, 180 - 128);
    be(p, 178, 2, 112 + 16384 - 180);
    be(p, 180, 4, 43);
    // Deliberately invalid UTF-8 in unrelated fields and in the first person's
    // name. Decoding anything but the requested business cells would fail.
    for (start, code) in [(128, 6), (180, 7)] {
        p[start - 6] = 9;
        p[start - 7] = 3;
        p[start + 17..start + 29].fill(255);
        p[start + 29] = code;
    }
    p[197..206].copy_from_slice("示例甲".as_bytes());
    for label in ["审核中", "认证中"] {
        let note = format!("审核状态：6.认证成功7.{label}8.认证失败");
        let schema = custom_frm([
            ("id", 3, 11, 0, 1, ""),
            ("person", 15, 36, 0, 5, "业务姓名"),
            ("details", 15, 64, 0, 42, "备注"),
            ("stage", 1, 1, 0, 108, &note),
        ]);
        assert!(is_business_table("applications.frm", &schema));
        let out = business_summary("applications.ibd", data.clone(), schema)
            .unwrap()
            .join("\n");
        assert!(out.contains(&format!("7 标为{label}")), "{out}");
        assert!(
            out.contains("第 2 行　示例甲") && !out.contains("第 1 行"),
            "{out}"
        );
        assert!(out.contains("快照共 2 条"));
        assert_eq!(out.contains("请核对审核列表"), label == "认证中");
    }
}

#[test]
fn innodb_packed_decimal_and_comment_based_mapping() {
    let load = |data| {
        Database::open_with("/demo/wallet_withdrawals.ibd", data, |_, _| {
            Ok(annotated_frm())
        })
    };
    let mut data = ibd();
    let pos = 3 * 16384 + 128 + 4 + 13;
    data[pos..pos + 10].copy_from_slice(&[0, 0, 0, 17, 128, 0, 3, 232, 1, 6]);
    let db = load(data.clone()).unwrap();
    for (code, n) in [("6", 1), ("7", 0)] {
        let selected = Database::open_business_rows(
            "/demo/wallet_withdrawals.ibd",
            data.clone(),
            &["sum_net", "status"],
            ("status", code),
            |_, _| Ok(annotated_frm()),
        )
        .unwrap();
        assert_eq!(selected.tables()[0].rows, n);
    }
    let subset = Database::open_physical_columns(
        "/demo/wallet_withdrawals.ibd",
        data.clone(),
        &["sum_net", "status"],
        |_, _| Ok(annotated_frm()),
    )
    .unwrap();
    assert_eq!(subset.tables()[0].columns, ["sum_net", "status"]);
    assert_eq!(
        subset.page("wallet_withdrawals", 1, 1).unwrap().rows,
        [["1000.01", "6"]]
    );
    assert!(
        Database::open_physical_columns("data.csv", b"id\n1".to_vec(), &["id"], |_, _| panic!())
            .is_err()
    );
    assert_eq!(
        db.page("wallet_withdrawals", 1, 5).unwrap().rows,
        [["42", "17", "1000.01", "6"]]
    );
    let audit = db.audit("wallet_withdrawals").join("\n");
    assert!(audit.contains("6 标为提现成功"), "{audit}");
    assert!(audit.contains("合计 1000.01 元"));
    assert!(audit.contains("1 人中有 1 人"));
    for b in &mut data[pos + 4..pos + 9] {
        *b = !*b;
    }
    assert_eq!(
        load(data.clone())
            .unwrap()
            .page("wallet_withdrawals", 1, 1)
            .unwrap()
            .rows[0][2],
        "-1000.01"
    );
    data[pos + 8] = 0; // negative representation of 255 cannot be a two-digit group
    assert!(load(data).is_err());
}

#[test]
fn innodb_reaches_status_after_nullable_utf8_char_and_skipped_blob() {
    let mut f = annotated_frm();
    let c = 416 + 17;
    f[c + 13] = 254; // UTF-8 CHAR(3)
    f[c + 14] = 33;
    le16(&mut f, c + 3, 9);
    le16(&mut f, c + 8, 0x8000);
    f[c + 17 + 13] = 252; // BLOB column is never decoded
    let load = |data| Database::open_with("/demo/orders.ibd", data, |_, _| Ok(f.clone()));
    let mut data = ibd();
    let p = &mut data[3 * 16384..];
    p[121] = 3;
    p[120] = 2;
    p[145..151].copy_from_slice(&[b'a', b'b', b' ', 255, 255, 6]);
    let db = load(data.clone()).unwrap();
    assert_eq!(db.page("orders", 1, 1).unwrap().rows, [["42", "ab", "6"]]);
    let p = &mut data[3 * 16384..];
    p[122] = 1;
    p[121] = 2;
    p[145..148].copy_from_slice(&[255, 255, 7]);
    let db = load(data).unwrap();
    assert_eq!(db.page("orders", 1, 1).unwrap().rows, [["42", "NULL", "7"]]);
}
