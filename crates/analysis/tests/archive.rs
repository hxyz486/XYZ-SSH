use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{fs, path::Path};
use xyz_analysis::{
    Finding,
    archive::{Snapshot, list, load, markdown, save},
};

fn sample() -> Snapshot {
    Snapshot {
        name: "示例商城".into(),
        host: "192.0.2.20".into(),
        port: 2022,
        root: "/srv".into(),
        timestamp: "2026-02-05T03:00:00Z".into(),
        deep: true,
        findings: vec![Finding {
            category: "基础信息".into(),
            label: "分析结果".into(),
            value: "a|b\n# tag <i>![example](x)".into(),
            path: "/srv/site.conf".into(),
        }],
    }
}
#[test]
fn roundtrip_order_and_escape() {
    let temp = tempfile::tempdir().unwrap();
    let base = temp.path().join("分析数据");
    assert!(list(&base).is_empty());
    let a = sample();
    let first = save(&base, &a).unwrap();
    let mut b = a.clone();
    b.timestamp = "2026-02-05T11:00:02+08:00".into();
    b.deep = false;
    let second = save(&base, &b).unwrap();
    assert_ne!(first, second);
    let third = save(&base, &a).unwrap();
    assert_ne!(first, third);
    assert_eq!(list(&base).len(), 3);
    assert_eq!(list(&base)[0].1, second);
    assert_eq!(load(&first).unwrap(), a);
    assert_eq!(load(&second).unwrap(), b);
    let md = markdown(&a);
    assert_eq!(fs::read_to_string(first.join("report.md")).unwrap(), md);
    assert!(!md.contains("<i>"));
    assert!(!md.contains("\n# tag"));
    assert!(md.contains(r"a\|b"));
}
#[test]
fn reject_file_changes_and_damaged_index() {
    let temp = tempfile::tempdir().unwrap();
    let base = temp.path();
    let mut a = sample();
    for fname in ["report.md", "collection.json", "analysis.json"] {
        let dir = save(base, &a).unwrap();
        fs::write(dir.join(fname), "changed").unwrap();
        assert!(load(&dir).unwrap_err().contains("SHA-256"));
    }
    let damaged = save(base, &a).unwrap();
    fs::write(damaged.join("index.json"), "{").unwrap();
    assert!(load(&damaged).is_err());
    assert_eq!(list(base).len(), 3);
    a.port = 0;
    assert!(save(base, &a).is_err());
    let blocked = base.join("blocked");
    fs::write(&blocked, "original").unwrap();
    assert!(save(&blocked, &sample()).is_err());
    assert_eq!(fs::read_to_string(&blocked).unwrap(), "original");
}
#[test]
fn names_do_not_escape_directory() {
    let temp = tempfile::tempdir().unwrap();
    let mut a = sample();
    a.host = "::1".into();
    for name in [
        "../..\\sub/😀:stream",
        "CON.test",
        "...",
        "COM1",
        "长连接名".repeat(150).as_str(),
    ] {
        a.name = name.into();
        let dir = save(temp.path(), &a).unwrap();
        assert_eq!(dir.parent().and_then(Path::parent), Some(temp.path()));
        assert_eq!(load(&dir).unwrap(), a);
    }
}
fn digest(s: &[u8]) -> String {
    Sha256::digest(s)
        .iter()
        .map(|b| format!("{b:02X}"))
        .collect()
}
#[test]
fn legacy_snapshot_read_only() {
    let temp = tempfile::tempdir().unwrap();
    let key = "商城_192.0.2.21_22/20261220_002233_123456";
    let dir = temp.path().join(key);
    fs::create_dir_all(&dir).unwrap();
    let collection = json!({"stages":[]});
    let audit = serde_json::to_vec(&collection).unwrap();
    let content = json!({
        "format":"XYZ-SSH/3","mode":"quick","name":"商城","root":"/","timestamp":"2026-12-20T00:22:33Z",
        "server":{"host":"192.0.2.21","port":22},"collection":collection,
        "basicInfo":[{"path":"/etc/hostname","title":"主机名","value":"shop"}],
        "items":[{"kind":"框架","title":"Django","value":"5.1","path":"/srv/requirements.txt"}],
        "databases":[{"name":"orders.db","engine":"SQLite","tables":[{},{}],"path":"/srv/orders.db"}],
        "sites":[{"name":"shop.example","server":"Nginx","root":"/srv/shop","path":"/etc/nginx/site.conf"}],
        "containers":[{"name":"shop","image":"demo","state":"运行中","path":"/docker/config.v2.json"}]
    });
    let data = serde_json::to_vec(&content).unwrap();
    let md = "# 旧版报告".as_bytes();
    let ix: Value = json!({"key":key,"mode":"quick","name":"商城","root":"/","timestamp":"2026-12-20T00:22:33Z",
        "host":"192.0.2.21","port":22,"analysisSha256":digest(&data),"markdownSha256":digest(md),"collectionSha256":digest(&audit)});
    fs::write(dir.join("analysis.json"), &data).unwrap();
    fs::write(dir.join("report.md"), md).unwrap();
    fs::write(dir.join("collection.json"), audit).unwrap();
    fs::write(dir.join("index.json"), serde_json::to_vec(&ix).unwrap()).unwrap();
    let got = load(&dir).unwrap();
    assert!(!got.deep);
    assert_eq!(got.findings.len(), 5);
    assert!(
        got.findings
            .iter()
            .any(|f| f.category == "数据库" && f.value.contains("2 张表"))
    );
    assert_eq!(list(temp.path())[0].1, dir);
    assert_eq!(fs::read(dir.join("analysis.json")).unwrap(), data);
}

#[test]
fn pve_enrichment_is_additive_and_idempotent() {
    let mut s = sample();
    for (label, v, p) in [
        ("管理地址", "https://example.test:8071", "/etc/issue"),
        ("PVE 版本", "9.0.1", "/usr/share/perl5/PVE/pvecfg.pm"),
        (
            "QEMU 320",
            "node · frontend · l26 · SMBIOS UUID aaaaaaaa-bbbb-cccc-dddd-ffffffffffff",
            "/etc/pve/nodes/node/qemu-server/320.conf",
        ),
        ("QEMU 虚拟机", "1 个 · VMID 320", "/etc/pve/.vmlist"),
        (
            "网桥 vmbr2",
            "static · 桥接 eno3",
            "/etc/network/interfaces",
        ),
        (
            "创建虚拟机 320",
            "demo · 开始 2024-02-10 01:02:03 UTC+8 · 结束 2024-02-10 01:02:04 UTC+8 · 成功",
            "/var/log/pve/tasks/index",
        ),
        (
            "删除虚拟机 320",
            "demo · 开始 2024-02-15 01:02:03 UTC+8 · 结束 2024-02-15 01:02:04 UTC+8 · 成功",
            "/var/log/pve/tasks/index",
        ),
        (
            "创建虚拟机 320",
            "demo · 开始 2024-02-16 01:02:03 UTC+8 · 结束 2024-02-16 01:02:04 UTC+8 · 成功",
            "/var/log/pve/tasks/index",
        ),
    ] {
        s.findings.push(Finding {
            category: "PVE".into(),
            label: label.into(),
            value: v.into(),
            path: p.into(),
        });
    }
    let original = s.clone();
    xyz_analysis::enrich(&mut s);
    assert!(s.findings.starts_with(&original.findings));
    for (l, v) in [
        ("PVE 管理端口", "8071"),
        ("VMID 320 · 最早成功创建", "2024-02-10"),
        ("VMID 320 · 最近成功创建", "2024-02-16"),
        ("VMID 320 · 删除后重建", "2024-02-15"),
        ("VMID 320 · 名称", "frontend"),
        ("VMID 320 · SMBIOS UUID", "aaaaaaaa"),
        ("当前网桥 vmbr2 · bridge-ports", "eno3"),
    ] {
        assert!(
            s.findings
                .iter()
                .any(|f| f.label == l && f.value.contains(v)),
            "missing {l} in {:?}",
            s.findings
        );
    }
    let once = s.clone();
    xyz_analysis::enrich(&mut s);
    assert_eq!(s, once);
}

#[test]
fn batch_opens_latest_per_source_and_preserves_offline_origin() {
    use xyz_analysis::archive::{group, origin};
    let d = tempfile::tempdir().unwrap();
    let mut a = sample();
    save(d.path(), &a).unwrap();
    a.timestamp = "2026-03-05T03:00:00Z".into();
    save(d.path(), &a).unwrap();
    let mut b = sample();
    b.host = "file:offline".into();
    b.name = "B".into();
    b.port = 0;
    let just_one = save(d.path(), &b).unwrap();
    assert_eq!(group(&just_one).unwrap().0.len(), 1);
    assert_eq!(origin("file:offline", 0), "离线文件 · offline");
    let (batch, skip) = group(d.path()).unwrap();
    assert_eq!(skip, 0);
    assert_eq!(batch.len(), 2);
    assert_eq!(batch[0].1, b);
    assert_eq!(batch[1].1, a);
    fs::write(just_one.join("report.md"), "modified").unwrap();
    assert_eq!(group(d.path()).unwrap().1, 1);
}
