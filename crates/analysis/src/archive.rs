//! Local snapshots. Digests detect accidental changes. They are not signatures.
use super::*;
use chrono::Local;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
};

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct Snapshot {
    pub name: String,
    pub host: String,
    pub port: u16,
    pub timestamp: String,
    pub root: String,
    pub deep: bool,
    pub findings: Vec<Finding>,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Index {
    key: String,
    name: String,
    host: String,
    port: u16,
    timestamp: String,
    mode: String,
    root: String,
    analysis_sha256: String,
    markdown_sha256: String,
    collection_sha256: String,
}
const MAX_REPORT: u64 = 256 * 1024 * 1024;

fn err(e: impl std::fmt::Display) -> String {
    format!("归档操作失败，{e}")
}
fn sha(data: &[u8]) -> String {
    Sha256::digest(data)
        .iter()
        .map(|b| format!("{b:02X}"))
        .collect()
}
fn reserved(v: &str) -> bool {
    re!(r"(?i)^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]) *(?:\.|$)").is_match(v)
}
fn safe(v: &str) -> String {
    let text = re!(r"[^\p{L}\p{N}\p{M} @()_.-]").replace_all(v, "_");
    let mut name = text
        .trim_matches([' ', '.'])
        .chars()
        .take(44)
        .collect::<String>()
        .trim_end_matches([' ', '.'])
        .to_owned();
    if name.is_empty() || reserved(&name) {
        name.insert(0, '_')
    }
    if name != v {
        name.push('-');
        name.push_str(&sha(v.as_bytes())[..8]);
    }
    name
}
fn valid_metadata(m: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if m.file_attributes() & 0x400 != 0 {
            return false;
        }
    }
    !m.file_type().is_symlink()
}
fn directory(dir: &Path) -> Result<(), String> {
    let m = dir.symlink_metadata().map_err(err)?;
    if valid_metadata(&m) && m.is_dir() {
        Ok(())
    } else {
        Err("归档目录无效或为链接".into())
    }
}
fn read(dir: &Path, file: &str, max: u64) -> Result<Vec<u8>, String> {
    let path = dir.join(file);
    let m = path.symlink_metadata().map_err(err)?;
    if !valid_metadata(&m) || !m.is_file() || m.len() > max {
        return Err(format!("归档文件 {file} 无效、过大或为链接"));
    }
    let mut data = Vec::with_capacity(m.len().min(4 * MIB as u64) as usize);
    fs::File::open(path)
        .map_err(err)?
        .take(max + 1)
        .read_to_end(&mut data)
        .map_err(err)?;
    if data.len() as u64 != m.len() {
        return Err(format!("归档文件 {file} 长度变化"));
    }
    Ok(data)
}
fn write(dir: &Path, name: &str, buf: &[u8]) -> Result<String, String> {
    if buf.len() as u64 > MAX_REPORT {
        return Err("归档大小超限".into());
    }
    let mut f = fs::File::create_new(dir.join(name)).map_err(err)?;
    f.write_all(buf).map_err(err)?;
    f.sync_all().map_err(err)?;
    Ok(sha(buf))
}
fn json_buf(value: &impl Serialize) -> Result<Vec<u8>, String> {
    serde_json::to_vec_pretty(value).map_err(err)
}
fn mode(s: &Snapshot) -> &'static str {
    if s.deep { "deep" } else { "quick" }
}
fn valid(s: &Snapshot) -> bool {
    !s.host.trim().is_empty()
        && s.host.len() <= 512
        && (s.port != 0 || offline(&s.host, s.port))
        && s.name.len() <= 8192
        && !s.timestamp.is_empty()
        && s.timestamp.len() <= 128
        && !s.root.is_empty()
        && s.root.len() <= 4096
}
fn cell(v: &str) -> String {
    let mut s = String::new();
    for c in v.chars() {
        if bad_char(c) {
            s.push(' ');
            continue;
        }
        match c {
            '<' => s.push_str("&lt;"),
            '>' => s.push_str("&gt;"),
            '&' => s.push_str("&amp;"),
            '\\' | '|' | '*' | '_' | '[' | ']' | '!' | '~' => {
                s.push('\\');
                s.push(c)
            }
            _ if c as u32 == 96 => {
                s.push('\\');
                s.push(c)
            }
            _ => s.push(c),
        }
    }
    s
}
fn offline(host: &str, port: u16) -> bool {
    port == 0
        && host
            .strip_prefix("file:")
            .is_some_and(|path| !path.trim().is_empty())
}
pub fn origin(host: &str, port: u16) -> String {
    if offline(host, port) {
        format!("离线文件 · {}", &host[5..])
    } else {
        format!("{host}:{port}")
    }
}
pub fn markdown(s: &Snapshot) -> String {
    use std::fmt::Write as _;
    let mut out = format!(
        "# XYZ-SSH 分析报告\n\n**{}** · {}\n\n采集时间 {}  \n分析范围 {} · {}分析  \n共 {} 条记录\n\n| 分类 | 项目 | 结果 | 来源 |\n| --- | --- | --- | --- |\n",
        cell(&s.name),
        cell(&origin(&s.host, s.port)),
        cell(&s.timestamp),
        cell(&s.root),
        if s.deep { "深入" } else { "快速" },
        s.findings.len()
    );
    for f in &s.findings {
        let _ = writeln!(
            out,
            "| {} | {} | {} | {} |",
            cell(&f.category),
            cell(&f.label),
            cell(&f.value),
            cell(&f.path)
        );
    }
    out.push_str(
        "\n配置和代码标记仅反映已读取的文件内容。请结合原始资料复核事件时间及实际运行状态。\n",
    );
    out
}
/// Publish the complete directory in one rename. Never reuse or overwrite a snapshot.
pub fn save(base: &Path, s: &Snapshot) -> Result<PathBuf, String> {
    if !valid(s) {
        return Err("归档缺少主机、端口、时间或范围".into());
    }
    let folder = format!("{}_{}_{}", safe(&s.name), safe(&s.host), s.port);
    fs::create_dir_all(base).map_err(err)?;
    directory(base)?;
    let parent = base.join(&folder);
    if !parent.try_exists().map_err(err)? {
        match fs::create_dir(&parent) {
            Err(e) if e.kind() != std::io::ErrorKind::AlreadyExists => return Err(err(e)),
            _ => (),
        }
    }
    directory(&parent)?;
    let temp = tempfile::Builder::new()
        .prefix(".pending-")
        .tempdir_in(&parent)
        .map_err(err)?;
    let analysis = write(temp.path(), "analysis.json", &json_buf(s)?)?;
    let md = write(temp.path(), "report.md", markdown(s).as_bytes())?;
    let notes: Vec<_> = s
        .findings
        .iter()
        .filter(|f| {
            matches!(
                f.label.as_str(),
                "采集记录" | "已达到分析上限" | "分析已停止"
            )
        })
        .collect();
    let collection = json!({"timestamp":s.timestamp,"root":s.root,"mode":mode(s),"findings":s.findings.len(),"stages":notes});
    let audit = write(temp.path(), "collection.json", &json_buf(&collection)?)?;
    let stamp = Local::now().format("%Y%m%d_%H%M%S_%6f").to_string();
    let suffix = sha(temp.path().to_string_lossy().as_bytes())[..8].to_ascii_lowercase();
    let unique = format!("{stamp}_{suffix}");
    let index = Index {
        key: format!("{folder}/{unique}"),
        name: s.name.clone(),
        host: s.host.clone(),
        port: s.port,
        timestamp: s.timestamp.clone(),
        mode: mode(s).into(),
        root: s.root.clone(),
        analysis_sha256: analysis,
        markdown_sha256: md,
        collection_sha256: audit,
    };
    write(temp.path(), "index.json", &json_buf(&index)?)?;
    let final_dir = parent.join(unique);
    if final_dir.try_exists().map_err(err)? {
        return Err("归档目录冲突，请重试".into());
    }
    fs::rename(temp.path(), &final_dir).map_err(err)?;
    let _ = temp.keep();
    Ok(final_dir)
}
fn index(dir: &Path) -> Result<Index, String> {
    let parent = dir.parent().ok_or("无效归档路径")?;
    let base = parent.parent().ok_or("归档路径缺少上级目录")?;
    for path in [base, parent, dir] {
        directory(path)?;
    }
    let folder = parent
        .file_name()
        .and_then(|s| s.to_str())
        .ok_or("无效归档名称")?;
    let stamp = dir
        .file_name()
        .and_then(|s| s.to_str())
        .ok_or("无效归档时间")?;
    if !re!(r"^[\p{L}\p{N}\p{M} @()_.-]{1,120}$").is_match(folder)
        || reserved(folder)
        || folder.trim_matches([' ', '.']) != folder
        || !re!(r"^[0-9]{8}_[0-9]{6}_[0-9]{6}(?:_[a-f0-9]{8})?$").is_match(stamp)
    {
        return Err("无效归档标识".into());
    }
    let item: Index = serde_json::from_slice(&read(dir, "index.json", MIB as u64)?).map_err(err)?;
    if item.key != format!("{folder}/{stamp}")
        || item.host.is_empty()
        || item.timestamp.is_empty()
        || (item.port == 0 && !offline(&item.host, item.port))
        || !matches!(item.mode.as_str(), "deep" | "quick")
        || [
            &item.analysis_sha256,
            &item.markdown_sha256,
            &item.collection_sha256,
        ]
        .iter()
        .any(|h| h.len() != 64 || !h.bytes().all(|v| v.is_ascii_hexdigit()))
    {
        return Err("归档索引与目录或校验信息不符".into());
    }
    Ok(item)
}
fn verified(dir: &Path, name: &str, expected: &str) -> Result<Vec<u8>, String> {
    let data = read(dir, name, MAX_REPORT)?;
    if !sha(&data).eq_ignore_ascii_case(expected) {
        return Err(format!("归档文件 {name} 与保存时的 SHA-256 不一致"));
    }
    Ok(data)
}
/// Verify all three files before exposing records. Older archive rows are
/// projected in memory only. Never modify or execute an archived report.
pub fn load(dir: &Path) -> Result<Snapshot, String> {
    let ix = index(dir)?;
    verified(dir, "report.md", &ix.markdown_sha256)?;
    verified(dir, "collection.json", &ix.collection_sha256)?;
    let bytes = verified(dir, "analysis.json", &ix.analysis_sha256)?;
    let s = match serde_json::from_slice::<Snapshot>(&bytes) {
        Ok(snapshot) => snapshot,
        Err(_) => legacy(serde_json::from_slice(&bytes).map_err(err)?, &ix)?,
    };
    if !valid(&s)
        || s.host != ix.host
        || s.name != ix.name
        || s.timestamp != ix.timestamp
        || s.port != ix.port
        || s.root != ix.root
        || mode(&s) != ix.mode
    {
        return Err("归档的主机、名称、时间或分析范围与索引不符".into());
    }
    Ok(s)
}
fn string(v: &Value, key: &str) -> String {
    match &v[key] {
        Value::String(s) => s.to_owned(),
        Value::Number(n) => n.to_string(),
        Value::Bool(b) => b.to_string(),
        _ => String::new(),
    }
}
fn legacy(v: Value, ix: &Index) -> Result<Snapshot, String> {
    let server = &v["server"];
    let host = string(server, "host");
    let mut name = string(&v, "name");
    if name.trim().is_empty() {
        name = host.clone()
    }
    if v.get("findings").is_some() || v["mode"] != ix.mode || !v["collection"].is_object() {
        return Err("旧版归档格式无效".into());
    }
    let mut findings = Vec::new();
    for group in ["basicInfo", "items", "sites", "databases", "containers"] {
        for item in v[group].as_array().into_iter().flatten() {
            let mut label = string(item, "title");
            let mut value = string(item, "value");
            let path = string(item, "path");
            let category = match group {
                "sites" | "containers" | "databases" => {
                    label = string(item, "name");
                    let (cat, keys): (&str, &[&str]) = match group {
                        "sites" => ("网站", &["server", "root", "entry", "ports", "status"]),
                        "databases" => ("数据库", &["engine", "note"]),
                        _ => (
                            "容器",
                            &["image", "state", "network", "started", "finished"],
                        ),
                    };
                    value = keys
                        .iter()
                        .map(|key| string(item, key))
                        .filter(|s| !s.is_empty())
                        .collect::<Vec<_>>()
                        .join(" · ");
                    if let Some(t) = item["tables"].as_array() {
                        value.push_str(&format!(" · {} 张表", t.len()))
                    }
                    cat
                }
                "items" => match string(item, "kind").as_str() {
                    "算法" => "算法",
                    "工作流" => "工作流",
                    "容器" => "容器",
                    "数据文件" | "数据库" => "数据库",
                    "网站" => "网站",
                    "登录事件" | "登录记录" => "登录记录",
                    "系统" => "基础信息",
                    "PVE" => "PVE",
                    _ => "应用栈",
                },
                _ if string(item, "group").starts_with("PVE") => "PVE",
                _ => "基础信息",
            };
            if !label.is_empty() && !value.is_empty() {
                findings.push(Finding {
                    category: category.into(),
                    label,
                    value,
                    path,
                });
            }
        }
    }
    let mut snapshot = Snapshot {
        name,
        host,
        port: string(server, "port").parse().map_err(err)?,
        timestamp: string(&v, "timestamp"),
        root: string(&v, "root"),
        deep: ix.mode == "deep",
        findings,
    };
    crate::enrich(&mut snapshot);
    Ok(snapshot)
}
/// An index is only a locator. Call load() before returning any findings.
#[derive(Serialize)]
pub struct ArchiveInfo {
    pub archive: PathBuf,
    pub name: String,
    pub host: String,
    pub port: u16,
    pub timestamp: String,
}

#[derive(Default)]
pub struct Catalog {
    pub entries: Vec<ArchiveInfo>,
    pub skipped: usize,
}

/// Report bad indexes separately from an empty result. Never follow links or
/// count a still-unpublished .pending- directory as a damaged snapshot.
pub fn catalog(base: &Path) -> Result<Catalog, String> {
    directory(base)?;
    let mut items = Vec::new();
    let mut skipped = 0;
    for parent in fs::read_dir(base).map_err(err)? {
        let Ok(parent) = parent else {
            skipped += 1;
            continue;
        };
        if directory(&parent.path()).is_err() {
            continue;
        }
        let Ok(dirs) = fs::read_dir(parent.path()) else {
            skipped += 1;
            continue;
        };
        for entry in dirs {
            let Ok(entry) = entry else {
                skipped += 1;
                continue;
            };
            let path = entry.path();
            let Ok(ix) = index(&path) else {
                let name = entry.file_name();
                let name = name.to_string_lossy();
                if !name.starts_with(".pending-")
                    && directory(&path).is_ok()
                    && (re!(r"^[0-9]{8}_[0-9]{6}_").is_match(&name)
                        || path.join("index.json").symlink_metadata().is_ok())
                {
                    skipped += 1;
                }
                continue;
            };
            let order = chrono::DateTime::parse_from_rfc3339(&ix.timestamp)
                .map(|t| t.timestamp_micros())
                .unwrap_or(0);
            items.push((
                order,
                entry.file_name(),
                ArchiveInfo {
                    archive: path,
                    name: ix.name,
                    host: ix.host,
                    port: ix.port,
                    timestamp: ix.timestamp,
                },
            ));
        }
    }
    items.sort_unstable_by(|a, b| {
        b.0.cmp(&a.0)
            .then_with(|| b.1.cmp(&a.1))
            .then_with(|| a.2.archive.cmp(&b.2.archive))
    });
    Ok(Catalog {
        entries: items.into_iter().map(|(_, _, item)| item).collect(),
        skipped,
    })
}

pub fn list(base: &Path) -> Vec<(String, PathBuf)> {
    catalog(base)
        .unwrap_or_default()
        .entries
        .into_iter()
        .map(|entry| {
            let label = format!(
                "{} · {} · {}",
                clean(&entry.timestamp, 64),
                clean(&entry.name, 120),
                clean(&origin(&entry.host, entry.port), 280)
            );
            (label, entry.archive)
        })
        .collect()
}

/// Most recent snapshot per source folder. Cap batch memory and require
/// all three checksums on each snapshot before exposing any of its rows.
pub fn group(base: &Path) -> Result<(Vec<(PathBuf, Snapshot)>, usize), String> {
    if base.join("index.json").is_file() {
        return Ok((vec![(base.to_owned(), load(base)?)], 0));
    }
    let catalog = catalog(base)?;
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    let mut budget = 64 * 1024 * 1024u64;
    let mut skipped = catalog.skipped;
    for entry in catalog.entries {
        let path = entry.archive;
        if !seen.insert(path.parent().map(Path::to_owned)) {
            continue;
        }
        let Ok(metadata) = path.join("analysis.json").symlink_metadata() else {
            skipped += 1;
            continue;
        };
        if out.len() >= 8 || metadata.len() > budget {
            skipped += 1;
            continue;
        }
        match load(&path) {
            Ok(data) => {
                budget -= metadata.len();
                out.push((path, data))
            }
            Err(_) => {
                skipped += 1;
            }
        }
    }
    if out.is_empty() {
        return Err("未找到可校验的归档。请选择归档根目录或含 index.json 的单次归档目录。".into());
    }
    out.sort_by(|a, b| a.1.name.cmp(&b.1.name));
    Ok((out, skipped))
}
