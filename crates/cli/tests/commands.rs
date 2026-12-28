//! Public process contract. Only synthetic reports in private temp directories.
use serde_json::{Value, json};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};
use xyz_analysis::{
    Finding,
    archive::{self, Snapshot},
};

fn cli() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_XYZ-SSH-CLI"));
    // Prove that archive operations need no Python installation.
    for name in ["USERPROFILE", "LOCALAPPDATA", "ProgramFiles"] {
        cmd.env_remove(name);
    }
    cmd
}

fn run(args: &[&str], stdin: &[u8], code: i32) -> Vec<Value> {
    let mut child = cli()
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(stdin).unwrap();
    let o = child.wait_with_output().unwrap();
    assert_eq!(o.status.code(), Some(code), "{o:?}");
    assert!(o.stderr.is_empty(), "{o:?}");
    let rows: Vec<Value> = std::str::from_utf8(&o.stdout)
        .unwrap()
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
        .collect();
    assert_eq!(rows[0]["schema_version"], 1);
    assert_eq!(
        rows[0]["status"],
        match code {
            0 => "ok",
            4 => "partial",
            _ => "error",
        }
    );
    assert_eq!(rows[0]["errors"].as_array().unwrap().is_empty(), code == 0);
    rows
}
fn call(args: &[&str], code: i32) -> Value {
    let mut rows = run(args, &[], code);
    assert_eq!(rows.len(), 1);
    rows.pop().unwrap()
}
fn sample(base: &Path, name: &str, time: &str) -> PathBuf {
    let snap = Snapshot {
        name: name.into(),
        host: format!("file:{name}.E01"),
        port: 0,
        timestamp: time.into(),
        root: "/".into(),
        deep: true,
        findings: vec![
            Finding {
                category: "基础信息".into(),
                label: "操作系统".into(),
                value: "Example Linux".into(),
                path: "/etc/os-release".into(),
            },
            Finding {
                category: "登录记录".into(),
                label: "登录失败".into(),
                value: "Feb  7 12:30:45 · guest · 192.0.2.7 · 第 37 行".into(),
                path: "/var/log/secure.1".into(),
            },
            Finding {
                category: "测试".into(),
                label: "原样".into(),
                value: "line1\nline2 \"quoted\"".into(),
                path: "/example".into(),
            },
        ],
    };
    archive::save(base, &snap).unwrap()
}
const A: &str = "2026-02-07T12:00:00Z";
const B: &str = "2026-02-07T13:00:00Z";

#[test]
fn self_description_and_dependency_status() {
    let schema = call(&["schema"], 0);
    assert_eq!(schema["input_schema"]["oneOf"].as_array().unwrap().len(), 6);
    assert_eq!(schema["version"], env!("CARGO_PKG_VERSION"));
    let d = call(&["doctor"], 5);
    assert_eq!(d["e01_ready"], false);
    assert_eq!(d["archives_ready"], true);
    assert_eq!(d["errors"][0]["code"], "reader_unavailable");
}

#[test]
fn invalid_requests_never_fall_back_to_scanning() {
    for args in [
        vec![],
        vec!["no-such-command"],
        vec!["query"],
        vec!["scan"],
        vec!["list", "a", "b"],
        vec!["summary", "input", "--save", "output"],
        vec!["scan", "a", "--save", "x", "--save", "y"],
        vec!["query", "input", "--event", "invalid"],
        vec!["query", "input", "--limit", "501"],
        vec!["query", "input", "--offset", "-1"],
        vec!["query", "input", "--format", "csv"],
        vec!["--stdin", "scan"],
        vec!["scan", "1", "2", "3", "4", "5", "6", "7", "8", "9"],
    ] {
        assert_eq!(call(&args, 2)["errors"][0]["code"], "invalid_request")
    }
    for body in [
        r#"{"command":"query","input":"x","save":"y"}"#,
        r#"{"command":"schema","command":"doctor"}"#,
        r#"{"command":"scan","images":[]}"#,
        r#"{"command":"scan","images":[""]}"#,
        r#"{"command":"schema"}{}"#,
        r#"{"command":"query","input":"x","limit":null}"#,
        r#"{"command":"query","input":"x","extra":true}"#,
    ] {
        run(&["--stdin"], body.as_bytes(), 2);
    }
    run(&["--stdin"], &vec![b' '; 65537], 2);
}

#[test]
fn stdin_json_and_argv_agree_on_utf8_queries() {
    let d = tempfile::tempdir().unwrap();
    let p = sample(d.path(), "样例 VM102", A);
    let input = p.to_str().unwrap();
    let first = call(
        &[
            "query",
            input,
            "--event",
            "failure",
            "--system",
            "样例 VM102",
            "--contains",
            "GUEST",
            "--source",
            "SECURE",
        ],
        0,
    );
    assert_eq!(first["page"]["total"], 1);
    assert_eq!(first["page"]["limit"], 25);
    assert_eq!(first["items"][0]["event"]["line"], 37);
    assert_eq!(first["items"][0]["row"], 2);
    let req = json!({"command":"query","input":input,"event":"failure","system":"样例 VM102","contains":"GUEST","source":"SECURE"});
    let mut body = b"\xef\xbb\xbf".to_vec();
    body.extend(serde_json::to_vec(&req).unwrap());
    assert_eq!(run(&["--stdin"], &body, 0), [first]);
    let zero = call(&["query", input, "--event", "wtmp"], 0);
    assert_eq!(zero["page"]["total"], 0);
    assert_eq!(zero["items"], json!([]));
}

#[test]
fn jsonl_paging_has_a_header_and_preserves_literal_data() {
    let d = tempfile::tempdir().unwrap();
    let p = sample(d.path(), "样例", A);
    let input = p.to_str().unwrap();
    let count = call(&["query", input, "--limit", "0"], 0);
    assert_eq!(count["page"]["total"], 3);
    assert_eq!(count["items"], json!([]));
    assert!(count["page"]["next_offset"].is_null());
    let pages = run(
        &["query", input, "--format", "jsonl", "--limit", "2"],
        &[],
        0,
    );
    assert_eq!(pages.len(), 3);
    assert_eq!(pages[0]["type"], "meta");
    assert_eq!(pages[0]["page"]["next_offset"], 2);
    let last = run(
        &["query", input, "--format", "jsonl", "--offset", "2"],
        &[],
        0,
    );
    assert_eq!(last.len(), 2);
    assert_eq!(last[1]["type"], "item");
    assert_eq!(last[1]["item"]["value"], "line1\nline2 \"quoted\"");
    assert!(last[0]["page"]["next_offset"].is_null());
    let outside = call(&["query", input, "--offset", "99"], 0);
    assert_eq!(outside["page"]["returned"], 0);
}

#[test]
fn list_includes_history_summary_uses_latest_and_preserves_unknown_counts() {
    let d = tempfile::tempdir().unwrap();
    let root = d.path().to_str().unwrap();
    assert_eq!(call(&["list", root], 0)["page"]["total"], 0);
    let old = sample(d.path(), "样例", A);
    let latest = sample(d.path(), "样例", B);
    let list = call(&["list", root], 0);
    assert_eq!(list["verified"], false);
    assert_eq!(list["items"][0]["archive"], json!(latest));
    assert_eq!(list["items"][1]["archive"], json!(old));
    let summary = call(&["summary", root], 0);
    assert_eq!(summary["systems_read"], 1);
    let s = &summary["systems"][0];
    assert_eq!(s["archive"], json!(latest));
    assert_eq!(s["os"], "Example Linux");
    assert!(s["auth"].is_null() && s["wtmp"].is_null());
    assert_eq!(
        call(&["summary", old.to_str().unwrap()], 0)["systems"][0]["timestamp"],
        A
    );
}

#[test]
fn bad_reports_do_not_leak_rows_and_bad_indexes_are_counted() {
    let d = tempfile::tempdir().unwrap();
    let root = d.path().to_str().unwrap();
    let p = sample(d.path(), "bad", A);
    let good = sample(d.path(), "good", B);
    fs::write(p.join("report.md"), "changed").unwrap();
    let direct = call(&["query", p.to_str().unwrap()], 3);
    assert!(direct.get("items").is_none());
    assert!(
        direct["errors"][0]["message"]
            .as_str()
            .unwrap()
            .contains("SHA-256")
    );
    let partial = call(&["query", root], 4);
    assert_eq!(partial["skipped"], 1);
    assert_eq!(partial["page"]["total"], 3);
    assert!(
        partial["items"]
            .as_array()
            .unwrap()
            .iter()
            .all(|v| v["archive"] == json!(good))
    );
    fs::write(p.join("index.json"), "{}").unwrap();
    assert_eq!(call(&["list", root], 4)["skipped"], 1);
    assert_eq!(call(&["summary", root], 4)["systems_read"], 1);
    fs::remove_file(good.join("index.json")).unwrap();
    call(&["list", root], 3);
    call(&["summary", root], 3);
}

#[test]
fn batch_limit_is_not_silent() {
    let d = tempfile::tempdir().unwrap();
    for i in 0..9 {
        sample(d.path(), &format!("host{i}"), A);
    }
    let root = d.path().to_str().unwrap();
    let s = call(&["summary", root], 4);
    assert_eq!(s["systems_read"], 8);
    assert_eq!(s["skipped"], 1);
    assert_eq!(call(&["list", root], 0)["page"]["total"], 9);
}

#[test]
fn missing_images_and_dependency_failures_do_not_create_archives() {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().join("样例.E01");
    let out = d.path().join("output");
    let args = ["scan", p.to_str().unwrap(), "--save", out.to_str().unwrap()];
    call(&args, 3);
    fs::write(&p, b"fixture").unwrap();
    call(&args, 5);
    assert_eq!(fs::read(p).unwrap(), b"fixture");
    assert!(!out.exists());
}
