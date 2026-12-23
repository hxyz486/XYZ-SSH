use std::{cell::RefCell, collections::BTreeMap, sync::atomic::AtomicBool};
use xyz_analysis::{Entry, Finding, Source, analyze};
#[derive(Default)]
struct Tree {
    files: BTreeMap<String, Vec<u8>>,
    read: RefCell<Vec<String>>,
}
impl Tree {
    fn file(&mut self, path: &str, bytes: impl AsRef<[u8]>) {
        self.files.insert(path.into(), bytes.as_ref().into());
    }
    fn run(&self, path: &str, deep: bool) -> Vec<Finding> {
        analyze(self, path, deep, &AtomicBool::new(false))
    }
}
impl Source for Tree {
    fn list(&self, p: &str) -> Result<Vec<Entry>, String> {
        let prefix = format!("{}/", p.trim_end_matches('/'));
        let mut map = BTreeMap::new();
        for (file, data) in &self.files {
            let Some(u) = file.strip_prefix(&prefix) else {
                continue;
            };
            let name = u.split('/').next().unwrap().to_owned();
            map.insert(
                name.clone(),
                Entry {
                    name,
                    dir: u.contains('/'),
                    size: if file.starts_with("/proc/") {
                        0
                    } else {
                        data.len() as u64
                    },
                },
            );
        }
        if map.is_empty() {
            return Err("no directory".into());
        }
        Ok(map.into_values().collect())
    }
    fn read(&self, p: &str, limit: usize) -> Result<Vec<u8>, String> {
        self.read.borrow_mut().push(p.into());
        let bytes = self.files.get(p).ok_or("no file")?;
        Ok(bytes[..limit.min(bytes.len())].to_vec())
    }
}
fn check(v: &[Finding], label: &str, value: &str) {
    assert!(
        v.iter()
            .any(|f| f.label == label && f.value.contains(value)),
        "missing {label}/{value} in {v:#?}"
    );
}
#[test]
fn linux_system_and_service_config() {
    let mut tree = Tree::default();
    for (p, s) in [
        (
            "/usr/lib/os-release",
            "NAME=Linux\nPRETTY_NAME=\"Linux Test\"\n",
        ),
        ("/etc/hostname", "sample-server\n"),
        ("/etc/timezone", "Asia/Shanghai\n"),
        ("/proc/sys/kernel/osrelease", "6.1.0-demo\n"),
        ("/proc/uptime", "90600.02 0.00\n"),
        ("/proc/stat", "cpu 1 2 3\nbtime 1704067200\n"),
        ("/proc/meminfo", "MemTotal: 4194304 kB\n"),
        (
            "/proc/cpuinfo",
            "processor : 0\nmodel name : Test CPU\nprocessor : 1\n",
        ),
        ("/etc/ssh/sshd_config", "# Port 22\nPort 2200\n"),
        ("/etc/my.cnf", "[client]\nport=9999\n[mysqld]\nport=8111\n"),
    ] {
        tree.file(p, s)
    }
    let got = tree.run("/", false);
    for (label, val) in [
        ("操作系统", "Linux Test"),
        ("主机名", "sample-server"),
        ("系统时区", "Asia/Shanghai"),
        ("内核版本", "6.1.0-demo"),
        ("运行时间", "1 天 1 小时 10 分钟"),
        ("最近开机", "2024-01-01 08:00:00"),
        ("内存容量", "4.00 GiB"),
        ("处理器型号", "Test CPU"),
        ("SSH 配置端口", "2200"),
        ("MySQL 配置端口", "8111"),
    ] {
        check(&got, label, val);
    }
    assert!(!got.iter().any(|v| v.value.contains("9999")));
}
#[test]
fn site_evidence_and_scope() {
    let mut tree = Tree::default();
    tree.file("/etc/nginx/conf.d/site.conf","server { listen 8090; server_name local.test; root /var/www/shop/public; index index.php; location /x { root /fake; } } server { listen 8091; server_name other.test; root /srv/other; }");
    tree.file(
        "/var/www/shop/package.json",
        r#"{"dependencies":{"vue":"^3.5.0"}}"#,
    );
    tree.file(
        "/var/www/shop/composer.json",
        r#"{"require":{"laravel/framework":"^11.0"}}"#,
    );
    tree.file(
        "/var/www/shop/thinkphp/base.php",
        "<?php define('THINK_VERSION', '5.0.24');",
    );
    tree.file(
        "/var/www/shop/helpers.php",
        "<?php\nhash_hmac('sha256',$a,$b);echo md5('PRIVATE_TEXT');",
    );
    tree.file(
        "/var/www/shop/workflow.json",
        r#"{"nodes":[{"type":"Reader"},{"type":"Reader"}]}"#,
    );
    tree.file("/var/www/shop/.env", "UNSAFE");
    tree.file("/var/www/shop/.ssh/id_rsa", "UNSAFE");
    tree.file("/var/www/shop/config.php", "UNSAFE");
    let mut sqlite = [0u8; 101];
    sqlite[..16].copy_from_slice(b"SQLite format 3\0");
    sqlite[16] = 16;
    tree.file("/var/www/shop/data.sqlite", sqlite);
    tree.file("/var/www/shop2/backup.sql", "CREATE TABLE orders (id int);");
    let got = tree.run("/", true);
    for (label, val) in [
        ("Nginx 站点配置", "local.test"),
        ("Nginx 站点配置", "other.test"),
        ("Nginx 配置端口", "8090"),
        ("Vue", "3.5.0"),
        ("Laravel", "11.0"),
        ("ThinkPHP", "5.0.24"),
        ("HMAC", "第 2 行"),
        ("MD5", "摘要"),
        ("节点类型", "Reader × 2"),
        ("SQLite", "4096"),
        ("同目录数据文件", "data.sqlite"),
        ("SQL 备份", "1 处"),
    ] {
        check(&got, label, val)
    }
    assert!(!got.iter().any(|f| f.value.contains("/fake")
        || f.value.contains("PRIVATE_TEXT")
        || f.label == "同目录数据文件" && f.path.ends_with(".sql")));
    assert!(
        tree.read
            .borrow()
            .iter()
            .all(|p| !p.contains("config.php") && !p.contains("/."))
    );
    tree.read.borrow_mut().clear();
    let got = tree.run("/var/www/shop", false);
    assert!(
        tree.read
            .borrow()
            .iter()
            .all(|p| p.starts_with("/var/www/shop/"))
    );
    assert!(!got.iter().any(|x| x.category == "算法"));
    assert!(tree.run("/../", true)[0].label.contains("无效"));
}
#[test]
fn pve_and_docker() {
    let mut tree = Tree::default();
    tree.file("/etc/pve/nodes/node1/qemu-server/101.conf","name: shop\ncores: 4\nmemory: 2048\nnet0: virtio=00:00,bridge=vmbr0\ncipassword: PRIVATE_TEXT\n");
    tree.file(
        "/etc/pve/.members",
        r#"{"cluster":{"name":"demo"},"nodelist":{"node1":{"ip":"192.0.2.1"}}}"#,
    );
    tree.file("/etc/pve/storage.cfg", "lvmthin: lvm0\n");
    tree.file(
        "/var/lib/vz/dump/vzdump-lxc-303-2025_01_01-01_02_03.tar.gz",
        "fake",
    );
    tree.file(
        "/var/log/pve/tasks/index",
        "UPID:node1:00000001:00000002:67748580:qmstart:101:demo@pam: 67748600 OK",
    );
    tree.file("/var/lib/docker/containers/abc/config.v2.json",r#"{"Name":"/shop","Config":{"Image":"demo/web:1.0","Env":["PRIVATE_TEXT"]},"MountPoints":{"/data":{"Source":"/srv/demo"}}}"#);
    tree.file(
        "/var/lib/docker/containers/abc/hostconfig.json",
        r#"{"PortBindings":{"80/tcp":[{"HostPort":"8090"}]}}"#,
    );
    let got = tree.run("/", true);
    for (l, v) in [
        ("来宾配置", "QEMU 101"),
        ("节点记录", "node1"),
        ("集群名称", "demo"),
        ("存储配置", "lvm0"),
        ("备份文件", "303"),
        ("任务时间线", "qmstart 101"),
        ("Docker 容器配置", "demo/web:1.0"),
        ("挂载目录", "/srv/demo"),
        ("主机 → 容器端口", "8090"),
    ] {
        check(&got, l, v)
    }
    assert!(got.iter().all(|f| !f.value.contains("PRIVATE_TEXT")));
    assert!(tree.read.borrow().iter().all(|p| !p.ends_with(".tar.gz")));
}
#[test]
fn audit_activity() {
    let mut tree = Tree::default();
    let mut events = String::new();
    for (i, result) in ["Failed", "Failed", "Failed", "Accepted"]
        .iter()
        .enumerate()
    {
        events.push_str(&format!("2026-02-05T12:0{i}:00+08:00 host sshd[101]: {result} publickey for demo from 192.0.2.41 port 2581 ssh2\n"));
    }
    tree.file("/var/log/secure", events);
    tree.file("/srv/login.jsonl",r#"{"action":"login","status":200,"username":"unknown","time":"2026-02-05T12:03:00Z"}
{"action":"login","result":"success","username":"shop","time":"2026-02-05T12:03:01Z","remote_ip":"2001:db8::1"}"#);
    let got = tree.run("/", true);
    check(&got, "五分钟内重复失败", "demo");
    check(&got, "连续失败后登录成功", "192.0.2.41");
    check(&got, "登录成功", "2001:db8::1");
    assert!(!got.iter().any(|f| f.value.contains("unknown")));
}
#[test]
fn release_source_precedence_and_deduplication() {
    let mut tree = Tree::default();
    tree.file(
        "/etc/centos-release",
        "CentOS Linux release 7.9.2009 (Core)",
    );
    tree.file(
        "/etc/redhat-release",
        "CentOS Linux release 7.9.2009 (Core)",
    );
    tree.file("/etc/lsb-release", "DISTRIB_DESCRIPTION='Old label'");
    tree.file("/usr/lib/os-release", "PRETTY_NAME='Vendor label'");
    tree.file(
        "/etc/os-release",
        "PRETTY_NAME=\"\"\nNAME = 'Local Linux'\nVERSION_ID=7",
    );
    for deep in [true, false] {
        let got = tree.run("/", deep);
        let mut primary = got.iter().filter(|r| r.label == "操作系统");
        let row = primary.next().unwrap();
        assert_eq!(row.path, "/etc/os-release");
        assert_eq!(row.value, "Local Linux 7");
        assert!(primary.next().is_none());
        assert_eq!(
            got.iter().filter(|r| r.value.contains("7.9.2009")).count(),
            1
        );
        check(&got, "发行版补充版本", "7.9.2009");
    }
    tree.files.remove("/etc/os-release");
    check(&tree.run("/", false), "操作系统", "Vendor label");
}

#[test]
fn valid_ssh_dates_addresses_and_consistent_json() {
    let mut tree = Tree::default();
    tree.file("/var/log/secure",concat!(
        "Feb  9 02:03:04 demo sshd[2]: Accepted publickey for sample+test from 192.0.2.1 port 8000\n",
        "Feb 29 02:03:04 demo sshd-session[2]: Failed password for invalid user demo from 2001:db8::\n",
        "Feb 30 02:03:04 demo sshd[2]: Accepted publickey for sample from 192.0.2.1\n",
        "2026-13-01T12:00:00Z host sshd: Accepted publickey for demo from 192.0.2.1\n",
        "Dec 12 10:00:00 host sshd: Accepted publickey for invalid user demo from 192.0.2.1\n",
        "Dec 12 10:00:00 host sshd: Failed password for demo from 192.0.2.1/24\n",
    ));
    tree.file("/srv/login.jsonl",r#"{"action":"login","result":"success","status":"failed","username":"conflict","time":"2026-06-01T12:00:00Z"}
{"action":"login","result":"success","userName":"example","loginTime":"2026-06-01T12:02:00Z","clientIp":"192.0.2.33"}"#);
    let got = tree.run("/", false);
    check(&got, "认证日志汇总", "成功 1 条 · 失败 1 条");
    check(&got, "登录成功", "example · 192.0.2.33");
    assert_eq!(got.iter().filter(|r| r.category == "登录记录").count(), 3);
    assert!(got.iter().all(|r| !r.value.contains("conflict")));
}

#[test]
fn concatenated_gzip_preserves_valid_local_times_without_assuming_a_zone() {
    use std::io::Write;
    let mut bytes = Vec::new();
    for time in [
        "2026-06-01T12:00:09",
        "2026-06-01T12:00:11.34",
        "2026-06-01T12:00:19",
        "2026-06-01T12:60:00",
    ] {
        let mut gzip = flate2::write::GzEncoder::new(&mut bytes, flate2::Compression::fast());
        writeln!(
            gzip,
            "{time} demo sshd: Failed publickey for sample from 192.0.2.1"
        )
        .unwrap();
        gzip.finish().unwrap();
    }
    let mut tree = Tree::default();
    tree.file("/var/log/auth.log.1.gz", bytes);
    let got = tree.run("/", true);
    check(&got, "认证日志汇总", "成功 0 条 · 失败 3 条");
    check(&got, "登录失败", "12:00:11.34");
    assert!(got.iter().all(|r| r.label != "五分钟内重复失败"));
}

#[test]
fn sparse_and_rotated_logs_preserve_lines_without_merging_events() {
    use std::io::Write;
    let mut tree = Tree::default();
    let event = "Oct  8 02:03:04 host sshd[2]: Accepted publickey for sample from 192.0.2.1\n";
    let broken = event.replace("Accepted", "Acc\0epted");
    tree.file(
        "/var/log/secure",
        format!("{event}{}{event}{broken}", "\0".repeat(120)),
    );
    tree.file("/var/log/secure-20251017", event);
    let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
    gzip.write_all(event.repeat(3).as_bytes()).unwrap();
    tree.file("/var/log/secure.1.gz", gzip.finish().unwrap());
    let got = tree.run("/", true);
    check(&got, "认证日志汇总", "3 份日志 · 成功 6 条 · 失败 0 条");
    check(&got, "认证日志汇总", "跨文件相同行 3 条");
    check(&got, "认证日志汇总", "成功账号去重 1 项");
    check(&got, "日志空字节", "2 行");
    assert_eq!(got.iter().filter(|r| r.label == "登录成功").count(), 6);
    assert!(
        got.iter()
            .any(|r| r.path == "/var/log/secure" && r.value.contains("第 2 行"))
    );
}

#[test]
fn wtmp_same_second_sessions_keep_record_numbers() {
    let mut tree = Tree::default();
    let mut b = [0u8; 384];
    b[0] = 7;
    b[44..48].copy_from_slice(b"demo");
    b[340..344].copy_from_slice(&1704067200u32.to_le_bytes());
    tree.file("/var/log/wtmp", b.repeat(2));
    let got = tree.run("/", true);
    check(&got, "wtmp 历史统计", "登录 2 条");
    check(&got, "wtmp 登录记录", "第 2 条");
    assert_eq!(got.iter().filter(|r| r.label == "wtmp 登录记录").count(), 2);
    assert!(got.iter().all(|r| r.label != "认证日志汇总"));
}

#[test]
fn cancellation_does_not_issue_reads() {
    let tree = Tree::default();
    assert!(analyze(&tree, "/", true, &AtomicBool::new(true)).is_empty());
    assert!(tree.read.borrow().is_empty());
}

#[test]
fn searches_only_selected_business_files() {
    use xyz_analysis::search::search;
    let mut tree = Tree::default();
    for (p, s) in [
        (
            "/srv/demo/Report.txt",
            "alpha\nCase.1\ncase21\ncase.1\npassword = Case.1",
        ),
        ("/srv/demo/子文件夹/报告.md", "Case.1"),
        ("/srv/demo/Report.jpg", "Case.1"),
        ("/srv/demo/.ssh/key.txt", "Case.1"),
        ("/srv/demo/settings.json", "Case.1"),
        ("/srv/demo/proc/Report.txt", "Case.1"),
        ("/srv/demo/credentials.txt", "Case.1"),
        ("/srv/demo/../Report.txt", "Case.1"),
        ("/srv/other/Report2.txt", "Case.1"),
    ] {
        tree.file(p, s)
    }
    let stop = AtomicBool::new(false);
    let (names, _) = search(&tree, "/srv/demo", "report", false, &stop);
    assert_eq!(names.len(), 2);
    assert!(tree.read.borrow().is_empty());
    let (found, status) = search(&tree, "/srv/demo", "case.1", true, &stop);
    assert_eq!(found.len(), 2, "{found:?} {status}");
    check(&found, "Report.txt", "第 2、4 行");
    assert!(status.contains("UTF-8"));
    assert_eq!(tree.read.borrow().len(), 2);
    assert!(found.iter().all(|v| !v.value.contains("Case.1")));
    for rejected in [
        "/",
        "",
        "/srv/demo/..",
        "/srv/demo/.ssh",
        "/srv/demo/proc",
        "/not-present",
    ] {
        assert!(search(&tree, rejected, "case", true, &stop).0.is_empty());
    }
    assert!(
        search(&tree, "/srv/demo", "case", true, &AtomicBool::new(true))
            .0
            .is_empty()
    );
    assert_eq!(tree.read.borrow().len(), 2);
}
#[test]
fn local_preview_is_inert_and_disposable() {
    use std::io::{Read, Write};
    use std::net::{SocketAddr, TcpStream};
    use std::time::Duration;
    use xyz_analysis::preview::{Preview, open};
    fn assert_send<T: Send>() {}
    assert_send::<Preview>();
    let mut tree = Tree::default();
    let html = r#"<!doctype html><head><title>private</title><base href="//t.invalid/base"><link rel="stylesheet" href="//t.invalid/a">
<meta http-equiv="refresh" content="1;url=https://t.invalid"><style>@import url(//t.invalid/style);</style></head>
<body onload="bad()"><h1 data-x="1">中文一</h1><script>bad()</script><img src="//t.invalid/x" onerror="bad()">
<a href="javascript:bad()">文本</a><table style="background:url(//t.invalid/a)"><tr><td>123</td></tr></table>
<iframe src="//t.invalid/f">omit</iframe><form action="//t.invalid"><input value="private"></form>
<svg><script>bad()</script></svg>&lt;script&gt;not code&lt;/script&gt; &amp; OK
</body>"#;
    tree.file("/srv/shop/index.HTML", html);
    tree.file("/srv/shop/page.php", html);
    tree.file("/srv/shop/.private/doc.html", html);
    tree.file("/srv/shop/huge.html", vec![b' '; (1 << 20) + 1]);
    let preview = open(&tree, "/srv/shop/index.HTML").unwrap();
    let url = preview.url();
    let (host, p) = url
        .strip_prefix("http://")
        .unwrap()
        .split_once('/')
        .unwrap();
    let addr = host.parse::<SocketAddr>().unwrap();
    assert!(addr.ip().is_loopback());
    let request = |host: &str, p: &str| {
        let mut conn = TcpStream::connect_timeout(&addr, Duration::from_secs(2)).unwrap();
        conn.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
        write!(conn, "GET /{p} HTTP/1.1\r\nHost: {host}\r\n\r\n").unwrap();
        let mut s = String::new();
        conn.read_to_string(&mut s).unwrap();
        s
    };
    let body = request(host, p);
    assert!(body.starts_with("HTTP/1.1 200 OK"));
    for must in [
        "Content-Security-Policy: sandbox",
        "default-src 'none'",
        "Cache-Control: no-store",
        "<h1>中文一</h1>",
        "<td>123</td>",
        "&lt;script&gt;not code&lt;/script&gt;",
        "文本",
    ] {
        assert!(body.contains(must), "missing {must} in {body}");
    }
    for blocked in [
        "<script",
        "t.invalid",
        "bad()",
        "onload",
        "private",
        "<form",
        "<iframe",
        "<svg",
        "javascript:",
        "src=",
        "<meta http-equiv",
        "data-x",
    ] {
        assert!(!body.contains(blocked), "unwanted {blocked}");
    }
    assert!(request("external.invalid", p).starts_with("HTTP/1.1 404"));
    assert!(request(host, "").starts_with("HTTP/1.1 404"));
    assert_eq!(tree.read.borrow().len(), 1);
    drop(preview);
    assert!(TcpStream::connect_timeout(&addr, Duration::from_millis(100)).is_err());
    assert!(open(&tree, "/srv/shop/page.php").is_err());
    assert!(open(&tree, "/srv/shop/.private/doc.html").is_err());
    assert!(open(&tree, "/srv/shop/../index.HTML").is_err());
    assert!(open(&tree, "/srv/shop/huge.html").is_err());
}

#[test]
fn physical_catalog_paths_stay_pointable() {
    let mut tree = Tree::default();
    for (p, data) in [
        ("/var/opt/gitlab/postgresql/data/PG_VERSION", "14\n"),
        (
            "/var/opt/gitlab/postgresql/data/base/16501/PG_VERSION",
            "14\n",
        ),
        ("/var/opt/gitlab/postgresql/data/base/16501/1259", "dummy"),
        ("/var/lib/mysql/demo/orders.MYI", "dummy"),
        ("/var/lib/mysql/demo/orders.MYD", "dummy"),
        ("/var/lib/mysql/demo/items.ibd", "dummy"),
    ] {
        tree.file(p, data);
    }
    let got = tree.run("/", true);
    for (label, path) in [
        (
            "PostgreSQL 表目录",
            "/var/opt/gitlab/postgresql/data/base/16501/1259",
        ),
        ("MyISAM 索引文件", "/var/lib/mysql/demo/orders.MYI"),
        ("MyISAM 数据文件", "/var/lib/mysql/demo/orders.MYD"),
        ("InnoDB 表空间", "/var/lib/mysql/demo/items.ibd"),
    ] {
        assert!(
            got.iter()
                .any(|f| f.category == "数据库" && f.label == label && f.path == path),
            "{got:?}"
        )
    }
    assert_eq!(
        *tree.read.borrow(),
        ["/var/opt/gitlab/postgresql/data/PG_VERSION"]
    );
}

#[test]
fn java_python_and_malformed_files() {
    use std::io::Cursor;
    use zip::{ZipWriter, write::SimpleFileOptions};
    let mut zip = ZipWriter::new(Cursor::new(Vec::new()));
    zip.start_file(
        "BOOT-INF/lib/mybatis-3.5.7.jar",
        SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored),
    )
    .unwrap();
    let mut tree = Tree::default();
    tree.file("/app/demo.jar", zip.finish().unwrap().into_inner());
    tree.file("/app/pom.xml",r#"<project>
<parent><artifactId>spring-boot-starter-parent</artifactId><version>3.1.2</version></parent>
<dependencies><dependency><artifactId>hibernate-core</artifactId><version>6.4.2.Final</version></dependency></dependencies>
</project>"#);
    tree.file("/app/bad.jar", b"PK");
    tree.file(
        "/app/main.py",
        "from fastapi import FastAPI\nimport django.urls",
    );
    tree.file("/app/requirements.txt", "uvicorn==0.42.0\nSQLModel\n");
    tree.file("/app/damaged.db", b"SQLite format 3\0");
    tree.file("/app/broken/package.json", "{");
    tree.file("/app/test/pom.xml", "<dependency>".repeat(1000));
    let got = tree.run("/", true);
    for (label, value) in [
        ("MyBatis", "3.5.7"),
        ("Spring Boot", "3.1.2"),
        ("Hibernate", "6.4.2"),
        ("Java 程序包", "无法读取"),
        ("FastAPI", "导入"),
        ("Django", "导入"),
        ("Uvicorn", "0.42.0"),
        ("SQLModel", "清单"),
        ("数据文件候选", "未确认"),
    ] {
        check(&got, label, value);
    }
}

#[test]
fn historical_ssh_ports_distinguish_client_connections() {
    let mut tree = Tree::default();
    tree.file(
        "/etc/ssh/sshd_config",
        "\nPort 2200\nMatch User guest\n Port 9999\n",
    );
    tree.file("/var/log/auth.log", "Oct 18 01:02:03 test sshd[3]: Server listening on :: port 2222.\nOct 18 01:05:05 test sshd[9]: Accepted publickey for test from 192.0.2.2 port 39047 ssh2\n");
    let got = tree.run("/", false);
    check(&got, "SSH 配置端口", "2200 · 第 2 行");
    check(&got, "SSH 历史监听端口", "2222");
    assert!(
        !got.iter()
            .any(|f| f.value.contains("9999") || f.value.contains("39047"))
    );
}

#[test]
fn static_pages_are_not_opened_automatically() {
    let mut tree = Tree::default();
    tree.file("/var/www/shop/index.html", "<p>demo</p>");
    tree.file("/var/www/shop/.ssh/index.html", "<p>not selected</p>");
    for root in ["/", "/var/www/shop", "/var/www/shop/index.html"] {
        let found = tree.run(root, false);
        check(&found, "静态首页文件", "11 字节");
        assert!(!found.iter().any(|v| v.path.contains(".ssh")));
    }
    for root in [
        "/sys",
        "/proc/self",
        "/var/www/shop/.ssh",
        "/var/www/shop/.ssh/index.html",
    ] {
        assert_eq!(tree.run(root, true)[0].label, "分析范围无效");
    }
    assert!(tree.read.borrow().is_empty());
}

fn rrd(total: u64) -> Vec<u8> {
    let live = 128 + 120 * (2 + 4);
    let mut data = vec![0; live + 16 + 2 * 112];
    data[0..9].copy_from_slice(b"RRD\x000003\0");
    data[16..24].copy_from_slice(&8.642135e130_f64.to_le_bytes());
    data[24..32].copy_from_slice(&2u64.to_le_bytes());
    data[32..40].copy_from_slice(&4u64.to_le_bytes());
    data[128..132].copy_from_slice(b"used");
    data[148..153].copy_from_slice(b"GAUGE");
    data[248..253].copy_from_slice(b"total");
    data[268..273].copy_from_slice(b"GAUGE");
    data[live..live + 8].copy_from_slice(&1704067200u64.to_le_bytes());
    data[live + 16..live + 20].copy_from_slice(b"4000");
    let value = total.to_string();
    let off = live + 16 + 112;
    data[off..off + value.len()].copy_from_slice(value.as_bytes());
    data
}
#[test]
fn pve_inventory_network_and_lifecycles() {
    let mut tree = Tree::default();
    for (file, text) in [
        (
            "/etc/issue",
            "Welcome to the Proxmox Virtual Environment.\n https://pve-demo.example:8123/\n",
        ),
        (
            "/etc/network/interfaces",
            "iface vmbr2 inet static\n bridge-ports eno5 enp4s0 # current\n",
        ),
        (
            "/etc/network/interfaces.orig",
            "iface vmbr2 inet static\n bridge_ports enp99s0\n",
        ),
        (
            "/etc/resolv.conf",
            "#nameserver 192.0.2.35\nnameserver 192.0.2.15\nnameserver 192.0.2.16\n",
        ),
        ("/etc/timezone", "Europe/Lisbon"),
        (
            "/etc/pve/.vmlist",
            r#"{"ids":{"300":{"type":"qemu","node":"demo"},"303":{"type":"qemu","node":"node2"},"360":{"type":"lxc","node":"demo"}}}"#,
        ),
        (
            "/etc/pve/nodes/demo/qemu-server/300.conf",
            "name: shop\nsmbios1: serial=private,uuid=aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n[snapshot]\nname: old\n",
        ),
        ("/etc/pve/qemu-server/300.conf", "name: shop\n"),
        ("/etc/pve/qemu-server/350.conf", "name: service\n"),
        (
            "/etc/pve/storage.cfg",
            "dir: local\n path /var/lib/vz\nlvmthin: local-lvm\n",
        ),
        ("/var/lib/vz/images/300/disk.qcow2", "Not the capacity"),
        (
            "/usr/share/perl5/PVE/pvecfg.pm",
            "sub version { return '9.1.1'; }\n",
        ),
        (
            "/var/lib/dpkg/status",
            "Package: pve-manager\nStatus: install ok installed\nVersion: 9.1.1-3\n\n",
        ),
        (
            "/var/log/pve/tasks/index.1",
            "UPID:demo:00000001:00000002:65920070:qmcreate:300:example@pam: 65920075 ERR\nUPID:demo:00000001:00000002:65920080:qmcreate:300:example@pam: 65920081 OK\n",
        ),
        (
            "/var/log/pve/tasks/index",
            "UPID:demo:00000001:00000002:65920080:qmcreate:300:example@pam: 65920081 OK\nUPID:demo:00000001:00000002:65920098:qmdestroy:300:example@pam: 65920099 OK\nUPID:demo:00000002:00000002:659200A0:qmcreate:300:example@pam: 659200A1 OK\nUPID:demo:00000002:00000002:659200C0:qmcreate:300:example@pam: 659200C1 WARNINGS: 1\n",
        ),
    ] {
        tree.file(file, text);
    }
    tree.file(
        "/var/lib/rrdcached/db/pve2-storage/demo/local",
        rrd(64000000000),
    );
    let got = tree.run("/", true);
    for (label, value) in [
        ("PVE 管理端口", "8123"),
        ("pve-manager 版本", "9.1.1-3"),
        ("系统时区", "Europe/Lisbon"),
        ("首选 DNS", "192.0.2.15"),
        ("当前网桥 vmbr2 · bridge-ports", "eno5 enp4s0"),
        ("原始网桥候选 vmbr2 · 备份 bridge-ports", "enp99s0"),
        ("现存 QEMU 虚拟机", "3 个 · VMID 300、303、350"),
        ("VMID 300 · 名称", "shop"),
        ("VMID 300 · SMBIOS UUID", "aaaaaaa"),
        ("VMID 300 · 最早成功创建", "2024-01-01 08:00:00"),
        ("VMID 300 · 最近成功创建", "2024-01-01 08:00:32"),
        ("VMID 300 · 删除后重建", "共 2 次"),
        (
            "local 存储总容量（历史采样）",
            "64000000000 字节 · 59.60 GiB · 64.00 GB",
        ),
    ] {
        check(&got, label, value);
    }
    assert!(
        got.iter()
            .all(|f| !f.value.contains("private") && !f.value.contains("192.0.2.16"))
    );
    assert_eq!(got.iter().filter(|f| f.label == "首选 DNS").count(), 2);
    assert_eq!(got.iter().filter(|f| f.label == "系统时区").count(), 2);
}
#[test]
fn filesystem_capacity_and_invalid_rrd_never_use_image_lengths() {
    struct Stat(Tree);
    impl Source for Stat {
        fn list(&self, p: &str) -> Result<Vec<Entry>, String> {
            self.0.list(p)
        }
        fn read(&self, p: &str, max: usize) -> Result<Vec<u8>, String> {
            self.0.read(p, max)
        }
        fn capacity(&self, p: &str) -> Result<u64, String> {
            assert_eq!(p, "/var/lib/vz");
            Ok(1_073_741_824)
        }
    }
    let mut tree = Tree::default();
    tree.file("/etc/pve/storage.cfg", "dir: local\n path /var/lib/vz\n");
    tree.file("/var/lib/vz/images/300/disk.qcow2", "Not the capacity");
    tree.file("/var/lib/rrdcached/db/pve2-storage/node/local", b"RRD");
    let result = tree.run("/", true);
    assert!(!result.iter().any(|f| f.label.contains("存储总容量")));
    let result = analyze(&Stat(tree), "/", false, &AtomicBool::new(false));
    check(&result, "local 存储总容量", "1.00 GiB");
}

#[test]
fn docker_log_versions_and_quoted_vhost() {
    let mut tree = Tree::default();
    tree.file(
        "/var/lib/docker/containers/demo/demo-json.log",
        r#"{"log":"Version: '11.2.9-MariaDB-1:11.2.9+maria~test' private"}"#,
    );
    tree.file(
        "/var/lib/docker/containers/second/second-json.log",
        r#"{"log":"Starting MariaDB 11.1.5-MariaDB-2:11.1.5+maria~bookworm private"}"#,
    );
    tree.file(
        "/usr/local/nginx/conf/vhost/shop.conf",
        r#"server { server_name "demo.example"; root "/srv/shop site/public"; }"#,
    );
    tree.file(
        "/usr/share/perl5/PVE/pvecfg.pm",
        "sub version { return '9.1.0'; }",
    );
    let got = tree.run("/", false);
    check(&got, "Nginx 站点配置", "demo.example");
    check(&got, "Nginx 站点配置", "/srv/shop site/public");
    check(&got, "MariaDB", "11.2.9");
    check(&got, "MariaDB", "11.1.5-MariaDB-2:11.1.5+maria~bookworm");
    check(&got, "pve-manager 版本", "9.1.0");
    assert!(
        !got.iter()
            .any(|f| f.value.contains("private") || f.value.contains("maria~test"))
    );
}
