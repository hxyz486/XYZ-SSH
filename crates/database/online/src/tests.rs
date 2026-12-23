use super::*;

fn input(engine: Engine) -> Request<'static> {
    Request {
        engine,
        host: "127.0.0.1",
        port: 5432,
        database: "example",
        schema: "",
        username: "observer",
        password: "not-a-real-password",
        table: "orders",
    }
}

#[test]
fn rejects_system_and_credential_sources_before_connecting() {
    for engine in [Engine::Postgres, Engine::MySql] {
        for value in [
            "mysql",
            "INFORMATION_SCHEMA",
            "sys",
            "Pg_Catalog",
            "template1",
            "performance_schema",
            "pg_toast",
        ] {
            let mut request = input(engine);
            request.database = value;
            assert!(request.validate().is_err());
        }
        for value in [
            "",
            "pg_authid",
            "credentials",
            "secret",
            "reset_tokens",
            "session",
            "admins",
            "app_accounts",
            "auth_users",
            "accessKeys",
            "private_keys",
            "登录密码",
            "orders.2026",
            "orders ",
            "orders;",
            "name\"",
            "n\x60",
        ] {
            let mut request = input(engine);
            request.table = value;
            assert!(request.validate().is_err(), "{value}");
        }
        let mut request = input(engine);
        request.schema = "pg_catalog";
        assert!(request.validate().is_err());
        request.schema = "";
        request.password = "";
        assert!(request.validate().is_err());
        request.password = "unused";
        request.port = 0;
        assert!(request.validate().is_err());
    }
}

#[test]
fn local_only_when_unambiguous() {
    let mut request = input(Engine::Postgres);
    for host in ["localhost", "127.0.0.1", "::1"] {
        request.host = host;
        assert!(request.validate().unwrap().local)
    }
    for host in ["db.example.org", "192.0.2.10", "2001:db8::1"] {
        request.host = host;
        assert!(!request.validate().unwrap().local)
    }
    for host in [
        "",
        "db:1234",
        "db/test",
        "db?server=x",
        "/run/socket",
        "name@host",
        "0.0.0.0",
        "::",
    ] {
        request.host = host;
        assert!(request.validate().is_err())
    }
}

#[test]
fn single_table_read_only_projection_is_bounded() {
    for engine in [Engine::Postgres, Engine::MySql] {
        let request = input(engine);
        let target = request.validate().unwrap();
        let preview = Preview::new(
            engine,
            request.table,
            [
                "id",
                "password",
                "privateKey",
                "产品-编号",
                "token",
                "remark",
                "stray\"",
                "stray\x60",
            ]
            .map(str::to_owned)
            .to_vec(),
        )
        .unwrap();
        assert_eq!(preview.builder.columns(), ["id", "产品-编号", "remark"]);
        let sql = match engine {
            Engine::Postgres => preview.select::<Postgres>(engine, &target).into_string(),
            Engine::MySql => preview.select::<MySql>(engine, &target).into_string(),
        };
        for excluded in [
            "password",
            "privateKey",
            "token",
            "*",
            "stray",
            request.username,
            request.password,
        ] {
            assert!(!sql.contains(excluded));
        }
        assert!(sql.starts_with("SELECT CASE WHEN OCTET_LENGTH("));
        assert_eq!(sql.matches("CASE WHEN").count(), 3);
        if engine == Engine::Postgres {
            assert!(sql.ends_with(" FROM ONLY \"public\".\"orders\" LIMIT 20001"));
        } else {
            assert!(sql.ends_with(" FROM \x60example\x60.\x60orders\x60 LIMIT 20001"));
        }
    }
}

#[test]
fn snapshot_supports_paging_search_and_export() {
    let mut preview = Preview::new(
        Engine::Postgres,
        "orders",
        vec!["id".into(), "title".into()],
    )
    .unwrap();
    assert!(
        preview
            .add(vec![Some("1".into()), Some("测试".into())])
            .unwrap()
    );
    assert!(preview.add(vec![Some("2".into()), None]).unwrap());
    assert!(
        preview
            .add(vec![Some("3".into()), Some("token=excluded-marker".into())])
            .unwrap()
    );
    assert!(preview.add(vec![None]).is_err());
    preview.size = DATA_BYTES;
    assert!(
        !preview
            .add(vec![Some("4".into()), Some("extra".into())])
            .unwrap()
    );
    let db = preview.finish("PostgreSQL");
    let rows = db.page("orders", 2, 1).unwrap();
    assert_eq!(rows.total, 3);
    assert_eq!(rows.rows, [["2", "NULL"]]);
    assert!(db.notes()[0].contains("不完整"));
    assert_eq!(db.search(None, "^测试$", true, 2).unwrap()[0].row, 1);
    assert!(
        db.search(None, "excluded-marker", false, 2)
            .unwrap()
            .is_empty()
    );
    assert!(
        !String::from_utf8(db.export("orders", "json", "", false).unwrap())
            .unwrap()
            .contains("excluded-marker")
    );
}

#[test]
fn request_limits_and_schema_defaults() {
    for engine in [Engine::Postgres, Engine::MySql] {
        let mut request = input(engine);
        request.schema = "business";
        assert_eq!(request.validate().is_ok(), engine == Engine::Postgres);
        assert!(Preview::new(engine, "orders", vec!["password".into()]).is_err());
        assert!(
            Preview::new(
                engine,
                "orders",
                (0..=COLUMNS).map(|i| format!("qty_{i}")).collect()
            )
            .is_err()
        );
        let mut p = Preview::new(engine, "orders", vec!["qty".into()]).unwrap();
        p.count = ROWS;
        assert!(!p.add(vec![Some("42".into())]).unwrap());
        assert!(p.truncated);
    }
}
