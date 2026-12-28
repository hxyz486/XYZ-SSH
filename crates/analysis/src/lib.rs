//! Bounded read-only analysis. Sources provide only regular files and directories.
#![forbid(unsafe_code)]
use serde::{Deserialize, Serialize};
use std::sync::atomic::AtomicBool;
pub trait Source {
    /// Exclude symbolic links, devices, and special files. Return immediate child names.
    fn list(&self, path: &str) -> Result<Vec<Entry>, String>;
    /// Return at most limit bytes. Procfs files may report a size of zero.
    fn read(&self, path: &str, limit: usize) -> Result<Vec<u8>, String>;

    /// Total bytes in the filesystem containing this directory, from statvfs.
    /// Unsupported sources return an error. Never substitute a file length.
    fn capacity(&self, _path: &str) -> Result<u64, String> {
        Err("未提供文件系统容量".into())
    }

    /// For user-specified paths check each component against link-free listings.
    /// A transport providing lstat may implement this more efficiently.
    fn validate_path(&self, path: &str, dir: bool) -> Result<(), String> {
        let mut parent = "/".to_string();
        for component in path.split('/').skip(1).filter(|s| !s.is_empty()) {
            let next = join(&parent, component);
            if !normal(component)
                || !self
                    .list(&parent)?
                    .into_iter()
                    .any(|e| e.name == component && e.dir == (dir || next != path))
            {
                return Err("指定路径不存在，或包含链接及特殊文件".into());
            }
            parent = next;
        }
        Ok(())
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Entry {
    pub name: String,
    pub dir: bool,
    pub size: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct Finding {
    pub category: String,
    pub label: String,
    pub value: String,
    pub path: String,
}

use regex::Regex;
use std::{
    collections::{HashMap, HashSet, VecDeque},
    sync::{LazyLock, atomic::Ordering},
    time::{Duration, Instant},
};

macro_rules! re {
    ($pattern:literal) => {{
        static RE: LazyLock<Regex> =
            LazyLock::new(|| Regex::new($pattern).expect("static expression"));
        &*RE
    }};
}

mod app;
mod audit;
mod auth;
mod deploy;
mod host;
mod pve;
pub use pve::enrich;

const MIB: usize = 1024 * 1024;
// Preserve space for other categories when login detail is more extensive.
const LIMIT: usize = 4_200;
fn normal(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 255
        && !matches!(name, "." | "..")
        && !name.contains(['/', '\\'])
        && !name.chars().any(bad_char)
}
fn bad_char(c: char) -> bool {
    c.is_control() || matches!(c, '\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}')
}
fn norm_root(root: &str) -> Option<String> {
    if root.is_empty() {
        return Some("/".into());
    }
    if root.len() > 1024 || !root.starts_with('/') {
        return None;
    }
    let words: Vec<_> = root.split('/').filter(|s| !s.is_empty()).collect();
    if words.iter().all(|s| normal(s)) {
        Some(format!("/{}", words.join("/")))
    } else {
        None
    }
}
fn clean(value: &str, n: usize) -> String {
    value
        .trim()
        .chars()
        .filter(|c| !bad_char(*c))
        .take(n)
        .collect()
}
fn leaf(p: &str) -> &str {
    p.rsplit('/').next().unwrap_or("")
}
fn within(p: &str, root: &str) -> bool {
    root == "/" || p == root || p.strip_prefix(root).is_some_and(|s| s.starts_with('/'))
}
fn join(dir: &str, name: &str) -> String {
    format!("{}/{}", dir.trim_end_matches('/'), name)
}
fn timestamp(seconds: i64) -> Option<String> {
    let china = chrono::FixedOffset::east_opt(8 * 3600)?;
    Some(
        chrono::DateTime::from_timestamp(seconds, 0)?
            .with_timezone(&china)
            .format("%Y-%m-%d %H:%M:%S +08:00")
            .to_string(),
    )
}

#[derive(Default)]
struct Report {
    out: Vec<Finding>,
    seen: HashSet<Finding>,
    counts: HashMap<&'static str, usize>,
    dropped: usize,
    apps: Vec<String>,
    db: Vec<String>,
    releases: Vec<(String, String)>,
    logins: audit::Totals,
    pve: pve::State,
}
impl Report {
    fn add(&mut self, category: &'static str, label: &str, value: impl AsRef<str>, p: &str) {
        let cap = match category {
            "登录记录" => 1_800,
            "算法" => 240,
            "数据库" => 480,
            _ => 400,
        };
        let count = self.counts.entry(category).or_default();
        if self.out.len() >= LIMIT || *count >= cap {
            self.dropped += 1;
            return;
        }
        let value = clean(value.as_ref(), 1024);
        if value.is_empty() {
            return;
        }
        let row = Finding {
            category: category.into(),
            label: clean(label, 120),
            value,
            path: p.into(),
        };
        if self.seen.insert(row.clone()) {
            self.out.push(row);
            *count += 1;
        }
    }
    fn trace(&mut self, label: &str, value: impl Into<String>, path: &str) {
        self.out.push(Finding {
            category: "基础信息".into(),
            label: label.into(),
            value: value.into(),
            path: path.into(),
        });
    }
    fn finish(&mut self) {
        host::release_summary(self);
        std::mem::take(&mut self.logins).finish(self);
        auth::policy_summary(self);
        for db in std::mem::take(&mut self.db) {
            let Some(app) = self
                .apps
                .iter()
                .filter(|a| within(&db, a))
                .max_by_key(|a| a.len())
            else {
                continue;
            };
            let text = format!("{} · 位于项目目录 {} 下，仅为路径关联", leaf(&db), app);
            self.add("网站", "同目录数据文件", text, &db);
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Kind {
    Host,
    Pve,
    Site,
    Html,
    Deploy,
    DatabaseLog,
    Manifest,
    Source,
    Db,
    Logs,
    Jar,
    Workflow,
}

fn sensitive(n: &str) -> bool {
    matches!(
        n,
        "id_rsa"
            | "id_dsa"
            | "id_ed25519"
            | "passwd"
            | "shadow"
            | "authorized_keys"
            | "config.db"
            | "wp-config.php"
            | "database.php"
            | "settings.py"
            | "config.php"
            | "config.py"
            | "config.js"
            | "secrets.py"
            | "private"
            | "priv"
            | "keyrings"
            | "login data"
            | "known_hosts"
    ) || n.starts_with(".env")
        || n.ends_with(".pem")
        || n.ends_with(".key")
        || [
            "credential",
            "password",
            "token",
            "keyring",
            "cookie",
            "secret",
            "session",
        ]
        .iter()
        .any(|s| n.contains(s))
}
fn classify(p: &str, deep: bool) -> Option<Kind> {
    let n = leaf(p).to_ascii_lowercase();
    let ext = n.rsplit('.').next().unwrap_or("");
    if sensitive(&n) || within(p, "/proc") && !host::proc_allowed(p) {
        return None;
    }
    if pve::supports(p) {
        return Some(Kind::Pve);
    }
    if host::is_host(p) {
        return Some(Kind::Host);
    }
    if audit::is_audit(p) {
        return Some(Kind::Logs);
    }
    if n.ends_with("-json.log") && p.contains("/docker/containers/") {
        return Some(Kind::DatabaseLog);
    }
    if deploy::is_deploy(p, &n) {
        return Some(Kind::Deploy);
    }
    if matches!(
        n.as_str(),
        "index.html" | "index.htm" | "default.html" | "default.htm" | "home.html"
    ) {
        return Some(Kind::Html);
    }
    if matches!(
        n.as_str(),
        "nginx.conf" | "apache2.conf" | "httpd.conf" | "caddyfile"
    ) || ((p.contains("/nginx/")
        || p.contains("/apache2/")
        || p.contains("/httpd/")
        || p.contains("/conf.d/"))
        && (ext == "conf" || p.contains("/sites-available/") || p.contains("/sites-enabled/")))
    {
        return Some(Kind::Site);
    }
    if matches!(
        ext,
        "sqlite" | "sqlite3" | "db" | "db3" | "sql" | "ibd" | "myd" | "myi" | "rdb" | "mdb"
    ) || n.ends_with(".sql.gz")
        || n == "pg_version" && !re!(r"(?i)/base/[0-9]{1,10}/pg_version$").is_match(p)
        || re!(r"/base/[0-9]{1,10}/1259$").is_match(p)
    {
        return Some(Kind::Db);
    }
    if matches!(ext, "jar" | "war") {
        return Some(Kind::Jar);
    }
    if matches!(
        n.as_str(),
        "package.json"
            | "package-lock.json"
            | "composer.json"
            | "composer.lock"
            | "requirements.txt"
            | "pyproject.toml"
            | "pipfile"
            | "gemfile"
            | "gemfile.lock"
            | "pom.xml"
            | "build.gradle"
            | "build.gradle.kts"
            | "go.mod"
            | "cargo.toml"
            | "yarn.lock"
            | "pnpm-lock.yaml"
    ) || p.ends_with("/gitlab-rails/VERSION")
        || p.ends_with("/wp-includes/version.php")
        || p.ends_with("/thinkphp/base.php")
    {
        return Some(Kind::Manifest);
    }
    if ext == "json" && (n.contains("workflow") || p.contains("/workflows/") || n == "flows.json") {
        return Some(Kind::Workflow);
    }
    if matches!(
        ext,
        "php"
            | "js"
            | "ts"
            | "java"
            | "go"
            | "cs"
            | "py"
            | "rb"
            | "rs"
            | "kt"
            | "jsx"
            | "tsx"
            | "vue"
    ) && (deep
        || matches!(
            n.split('.').next(),
            Some(
                "app"
                    | "main"
                    | "index"
                    | "common"
                    | "hash"
                    | "utils"
                    | "helper"
                    | "crypto"
                    | "worker"
            )
        ))
    {
        return Some(Kind::Source);
    }
    None
}
fn skip(n: &str) -> bool {
    matches!(
        n,
        "node_modules"
            | "vendor"
            | "target"
            | "__pycache__"
            | "cache"
            | "venv"
            | "site-packages"
            | "dist-packages"
            | "tmp"
            | "proc"
            | "dev"
            | "sys"
            | "run"
            | "lost+found"
            | "overlay2"
            | "pg_wal"
            | "pg_xact"
            | "bin"
            | "sbin"
            | "lib64"
            | "lib32"
            | "ssl"
            | "certs"
            | "performance_schema"
            | "information_schema"
    ) || n.starts_with('.')
        || sensitive(n)
}
const SELECTED: &[&str] = &[
    "/etc/ssh/sshd_config.d",
    "/etc/nginx",
    "/etc/apache2",
    "/etc/httpd",
    "/etc/caddy",
    "/etc/my.cnf.d",
    "/etc/mysql",
    "/etc/pve",
    "/etc/network/interfaces.d",
    "/etc/postgresql",
    "/etc/redis",
    "/etc/gitlab",
    "/etc/corosync",
    "/usr/lib",
    "/usr/share/perl5/PVE",
    "/usr/local/nginx/conf",
    "/usr/local/apache/conf",
    "/usr/local/etc/nginx",
    "/usr/share/nginx/html",
    "/usr/local/tomcat/webapps",
    "/docker/containers",
    "/var/lib/mysql",
    "/var/lib/dpkg",
    "/var/lib/rrdcached/db/pve2-storage",
    "/var/lib/rrdcached/db/pve-storage-9.0",
    "/var/lib/postgresql",
    "/var/lib/pgsql",
    "/var/lib/docker/containers",
    "/var/lib/redis",
    "/var/lib/vz/dump",
    "/var/lib/vz/images",
    "/var/lib/mongodb",
    "/var/lib/containers",
    "/var/opt/gitlab/postgresql/data",
    "/var/opt/gitlab/nginx/conf",
    "/var/log/gitlab/gitlab-rails",
    "/var/log/pve/tasks",
    "/var/www",
    "/var/backups",
    "/www/server/panel/vhost",
    "/www/server/nginx/conf",
    "/www/server/apache/conf",
    "/www/server/data",
    "/www/wwwroot",
    "/www/sites",
    "/www/backup/database",
    "/opt/gitlab/embedded/service/gitlab-rails",
    "/srv",
    "/app",
    "/apps",
    "/data",
    "/home",
    "/web",
    "/backup",
    "/projects",
    "/project",
    "/engine",
    "/workspace",
    "/sql",
    "/htdocs",
];
fn descend(p: &str, ctx: &str, depth: usize, deep: bool) -> bool {
    if depth > if deep { 14 } else { 8 } || skip(&leaf(p).to_ascii_lowercase()) {
        return false;
    }
    if within(p, "/proc") || within(p, "/sys") || within(p, "/dev") {
        return false;
    }
    if ctx != "/" {
        return true;
    }
    if matches!(p, "/opt" | "/var/log" | "/etc/ssh" | "/etc/network") {
        return true;
    }
    if p.starts_with("/opt/") && !within(p, "/opt/gitlab") {
        return true;
    }
    SELECTED.iter().any(|t| {
        within(t, p)
            || (within(p, t)
                && !matches!(
                    *t,
                    "/usr/lib"
                        | "/usr/share/perl5/PVE"
                        | "/var/lib/dpkg"
                        | "/var/log/pve/tasks"
                        | "/var/log/gitlab/gitlab-rails"
                        | "/var/lib/vz/dump"
                        | "/var/lib/vz/images"
                        | "/opt/gitlab/embedded/service/gitlab-rails"
                ))
    })
}
fn proc_set(p: &str) -> bool {
    matches!(p, "/proc" | "/proc/sys" | "/proc/sys/kernel")
}
struct Scan<'a> {
    progress: &'a mut dyn FnMut(usize, usize, usize),
    src: &'a dyn Source,
    stop: &'a AtomicBool,
    deep: bool,
    deadline: Instant,
    budget: usize,
    read: usize,
    dirs: usize,
    requests: usize,
    errors: usize,
    partial: usize,
    cap: bool,
    report: Report,
}
impl Scan<'_> {
    fn halted(&self) -> bool {
        self.stop.load(Ordering::Relaxed)
            || Instant::now() >= self.deadline
            || self.requests >= if self.deep { 4500 } else { 620 }
            || self.read >= self.budget
    }
    fn file(&mut self, path: &str, size: u64, kind: Kind) {
        let r = &mut self.report;
        let n = leaf(path).to_ascii_lowercase();
        let size_str = format!("{size} 字节");
        let max = match kind {
            Kind::Pve if pve::is_rrd(path) => 16 * 1024,
            Kind::Pve if path == "/var/lib/dpkg/status" => 4 * MIB,
            Kind::Pve if path.contains("/pve/tasks/index") => {
                if self.deep {
                    4 * MIB
                } else {
                    2 * MIB
                }
            }
            Kind::Html => {
                // Filename evidence only. HTML is fetched only for an explicit preview.
                r.add(
                    "网站",
                    "静态首页文件",
                    format!("{} · {size_str} · 文件名候选，未验证发布状态", leaf(path)),
                    path,
                );
                return;
            }
            Kind::Db
                if n.ends_with(".ibd")
                    || n.ends_with(".myd")
                    || n.ends_with(".myi")
                    || n.ends_with(".mdb")
                    || n == "1259" =>
            {
                let engine = if n.ends_with(".ibd") {
                    "InnoDB 表空间"
                } else if n == "1259" {
                    "PostgreSQL 表目录"
                } else if n.ends_with(".myi") {
                    "MyISAM 索引文件"
                } else if n.ends_with(".myd") {
                    "MyISAM 数据文件"
                } else {
                    "MDB 文件"
                };
                let value = if n == "1259" {
                    format!("pg_class · {size_str}")
                } else {
                    format!("{} · {size_str}", leaf(path))
                };
                r.add("数据库", engine, &value, path);
                return;
            }
            Kind::Db if n.ends_with(".sql") || n.ends_with(".sql.gz") => {
                if self.deep {
                    4 * MIB
                } else {
                    256 * 1024
                }
            }
            Kind::Db => 128,
            Kind::Logs | Kind::DatabaseLog => {
                if self.deep {
                    4 * MIB
                } else {
                    512 * 1024
                }
            }
            Kind::Host => {
                if path.contains("/var/log/") {
                    MIB
                } else {
                    128 * 1024
                }
            }
            Kind::Source => {
                if self.deep {
                    512 * 1024
                } else {
                    96 * 1024
                }
            }
            Kind::Manifest | Kind::Workflow => {
                if self.deep {
                    4 * MIB
                } else {
                    512 * 1024
                }
            }
            Kind::Jar => {
                let limit = if self.deep { 48 * MIB } else { 2 * MIB };
                if size > limit.min(self.budget - self.read) as u64 {
                    r.add(
                        "应用栈",
                        "Java 程序包",
                        format!("{size_str} · 超出归档读取范围"),
                        path,
                    );
                    self.partial += 1;
                    return;
                }
                limit
            }
            _ => 512 * 1024,
        };
        let limit = max.min(self.budget - self.read);
        if limit == 0 {
            return;
        }
        self.requests += 1;
        let mut data = match self.src.read(path, limit) {
            Ok(d) => d,
            Err(_) => {
                self.errors += 1;
                if kind == Kind::Db {
                    r.add(
                        "数据库",
                        "数据文件候选",
                        format!("{size_str} · 无法读取文件头"),
                        path,
                    )
                }
                return;
            }
        };
        data.truncate(limit);
        self.read += data.len();
        if kind == Kind::Pve && pve::is_rrd(path) {
            pve::storage_sample(path, &data, r);
            return;
        }
        let incomplete = size > data.len() as u64;
        if incomplete && !(kind == Kind::Db && max == 128) {
            self.partial += 1
        }
        if matches!(kind, Kind::Db | Kind::Jar) {
            if kind == Kind::Db {
                app::database(path, size, &data, incomplete, r)
            } else {
                app::jar(path, &data, r)
            }
            return;
        }
        if path == "/var/log/wtmp" {
            host::wtmp(path, &data, r);
            return;
        }
        if path.ends_with(".gz") {
            use std::io::Read;
            let mut unpacked = Vec::new();
            let read = if kind == Kind::Logs {
                flate2::read::MultiGzDecoder::new(&data[..])
                    .take(max as u64 + 1)
                    .read_to_end(&mut unpacked)
            } else {
                flate2::read::GzDecoder::new(&data[..])
                    .take(max as u64 + 1)
                    .read_to_end(&mut unpacked)
            };
            if read.is_err() && unpacked.is_empty() {
                self.errors += 1;
                return;
            }
            if unpacked.len() > max || read.is_err() {
                self.partial += 1;
                unpacked.truncate(max);
            }
            data = unpacked;
        }
        // Sparse and rotated authentication logs can contain isolated NUL
        // runs. Only the line-oriented audit parser handles this exception.
        if kind != Kind::Logs && data.iter().take(1024).any(|b| *b == 0) {
            return;
        }
        let text = String::from_utf8_lossy(&data);
        let text = text.trim_start_matches('\u{feff}');
        match kind {
            Kind::Pve => pve::inspect(path, text, r),
            Kind::Host => host::inspect(path, text, r),
            Kind::Site => deploy::site(path, text, r),
            Kind::Logs => audit::inspect(path, text, r),
            Kind::DatabaseLog => app::database_version(path, text, r),
            Kind::Deploy => deploy::inspect(path, text, r),
            Kind::Manifest => app::manifest(path, text, r),
            Kind::Source => app::source(path, text, r),
            Kind::Workflow => app::workflow(path, text, r),
            _ => (),
        }
    }
    fn walk(&mut self, root: &str) {
        let mut q = VecDeque::from([(root.to_owned(), 0usize)]);
        let mut late = VecDeque::new();
        let mut queued = HashSet::new();
        let max_dirs = if self.deep { 900 } else { 125 };
        while let Some((p, depth)) = q.pop_front().or_else(|| late.pop_front()) {
            if self.halted() || self.dirs >= max_dirs {
                self.cap = true;
                break;
            }
            self.requests += 1;
            let mut entries = match self.src.list(&p) {
                Ok(entries) => entries,
                Err(_) => {
                    self.errors += 1;
                    continue;
                }
            };
            self.dirs += 1;
            (self.progress)(self.dirs, self.requests, self.report.out.len());
            if entries.len() > 8000 {
                entries.truncate(8000);
                self.partial += 1
            }
            entries.sort_unstable_by(|a, b| a.name.cmp(&b.name));
            let mut files = Vec::new();
            for e in entries {
                if !normal(&e.name)
                    || (e.name.starts_with('.')
                        && !matches!(e.name.as_str(), ".members" | ".vmlist"))
                {
                    continue;
                }
                let full = join(&p, &e.name);
                if full.len() > 1024 {
                    continue;
                }
                if e.dir {
                    if self.deep && depth >= 14 || !self.deep && depth >= 8 {
                        continue;
                    }
                    if !proc_set(&full) && !descend(&full, root, depth + 1, self.deep) {
                        continue;
                    }
                    if queued.len() >= max_dirs * 3 {
                        self.cap = true;
                        continue;
                    }
                    if !queued.insert(full.clone()) {
                        continue;
                    }
                    let priority = proc_set(&full)
                        || SELECTED.iter().any(|t| within(t, &full))
                        || within(&full, "/etc")
                        || within(&full, "/var/log");
                    let next = if priority { &mut q } else { &mut late };
                    next.push_back((full, depth + 1));
                } else {
                    if full.starts_with("/var/lib/vz/dump/") {
                        deploy::backup(&full, e.size, &mut self.report);
                        continue;
                    }
                    if let Some(kind) = classify(&full, self.deep) {
                        files.push((full, e.size, kind))
                    }
                }
            }
            files.sort_by_key(|(_, _, kind)| match kind {
                Kind::Jar => 4,
                Kind::Source => 3,
                Kind::Logs | Kind::DatabaseLog => 2,
                Kind::Db => 1,
                _ => 0,
            });
            for (file, size, kind) in files {
                if self.halted() {
                    self.cap = true;
                    break;
                }
                self.file(&file, size, kind);
            }
        }
    }
}

/// Read only the requested absolute directory (or a supported file). No shell,
/// network probes, or file mutations are performed by the analysis engine.
pub fn analyze(src: &dyn Source, root: &str, deep: bool, stop: &AtomicBool) -> Vec<Finding> {
    analyze_with_progress(src, root, deep, stop, |_, _, _| {})
}
/// Progress contains only directory, request and finding counts.
pub fn analyze_with_progress(
    src: &dyn Source,
    root: &str,
    deep: bool,
    stop: &AtomicBool,
    mut progress: impl FnMut(usize, usize, usize),
) -> Vec<Finding> {
    let Some(root) = norm_root(root) else {
        return vec![Finding {
            category: "基础信息".into(),
            label: "分析范围无效".into(),
            value: "请使用不含上级跳转的绝对路径".into(),
            path: "".into(),
        }];
    };
    let mut s = Scan {
        progress: &mut progress,
        src,
        stop,
        deep,
        deadline: Instant::now() + Duration::from_secs(if deep { 240 } else { 55 }),
        budget: if deep { 192 * MIB } else { 10 * MIB },
        read: 0,
        dirs: 0,
        requests: 0,
        errors: 0,
        partial: 0,
        cap: false,
        report: Report::default(),
    };
    if stop.load(Ordering::Relaxed) {
        return vec![];
    }
    if root != "/" {
        let restricted = within(&root, "/dev")
            || within(&root, "/sys")
            || within(&root, "/run")
            || (within(&root, "/proc") && !proc_set(&root) && !host::proc_allowed(&root))
            || root.matches('/').count() > 48
            || root.split('/').skip(1).any(|v| {
                sensitive(&v.to_ascii_lowercase())
                    || (v.starts_with('.') && !matches!(v, ".members" | ".vmlist"))
            });
        let parent = root
            .rsplit_once('/')
            .map(|(p, _)| p)
            .filter(|p| !p.is_empty())
            .unwrap_or("/");
        let entry = (!restricted && src.validate_path(parent, true).is_ok() && !s.halted())
            .then(|| {
                s.requests += 1;
                src.list(parent)
                    .ok()?
                    .into_iter()
                    .find(|e| e.name == leaf(&root))
            })
            .flatten();
        if let Some(e) = entry {
            if e.dir {
                s.walk(&root);
            } else if let Some(kind) = classify(&root, deep) {
                if !s.halted() {
                    s.file(&root, e.size, kind)
                }
            } else {
                s.report
                    .trace("不支持的文件类型", "请指定项目目录或可分析的文件", &root);
                return s.report.out;
            }
        } else {
            s.report.trace(
                "分析范围无效",
                "请确认读权限、文件类型及路径中是否包含链接或受限目录",
                &root,
            );
            return s.report.out;
        }
    } else {
        s.walk(&root);
    }
    s.report.finish();
    let pve = std::mem::take(&mut s.report.pve);
    let query = if !s.halted() {
        Some((src, root.as_str()))
    } else {
        None
    };
    pve.complete(&mut s.report, query);
    let label = if stop.load(Ordering::Relaxed) {
        "分析已停止"
    } else if s.cap || s.halted() || s.report.dropped > 0 {
        "已达到分析上限"
    } else {
        "采集记录"
    };
    s.report.trace(
        label,
        format!(
            "{}分析 · {} 个目录 · {} 次请求 · {} 字节 · {} 次读取失败 · {} 项截断 · {} 条未显示",
            if deep { "深入" } else { "快速" },
            s.dirs,
            s.requests,
            s.read,
            s.errors,
            s.partial,
            s.report.dropped
        ),
        &root,
    );
    s.report.out
}
/// Stable display order shared by the desktop and offline image reports.
pub fn rank(label: &str) -> u8 {
    match label {
        "分析范围无效" | "已达到分析上限" => 0,
        "操作系统" | "发行版补充版本" | "主机名" | "内核版本" => 1,
        "镜像来源" | "系统卷" => 2,
        "认证日志汇总" | "已解析 QCOW2 来宾" => 3,
        "可辨认登录事件" | "登录账号统计" | "wtmp 历史统计" => 7,
        "PVE 管理端口" => 2,
        "pve-manager 版本" => 3,
        "现存 QEMU 虚拟机" => 4,
        x if x.starts_with("local ") && x.contains("存储总容量") => 5,
        x if x.contains("bridge-ports") => 6,
        "首选 DNS" | "系统时区" => 7,
        "业务核对" | "MariaDB" | "Nginx 站点配置" => 8,
        x if x.starts_with("VMID ") && (x.ends_with("名称") || x.ends_with("UUID")) => 9,
        x if x.starts_with("VMID ") && (x.ends_with("最早成功创建") || x.contains("删除")) => {
            10
        }
        x if x.starts_with("VMID ") => 11,
        "业务核对范围" | "采集记录" => 12,
        _ => 20,
    }
}

pub fn shorten(v: &str, n: usize) -> String {
    if let Some((off, _)) = v.char_indices().nth(n) {
        format!("{}…", &v[..off])
    } else {
        v.to_owned()
    }
}
pub mod archive;
#[cfg(windows)]
pub mod image;
pub mod preview;
pub mod search;
