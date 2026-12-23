//! Literal search over selected user data. No command execution, source snippets,
//! file modification, or server-side temporary files.
use super::*;

const MAX_DIRS: usize = 400;
const MAX_NAMES: usize = 60_000;
const MAX_HITS: usize = 300;
const MAX_READS: usize = 800;
const MAX_DEPTH: usize = 12;
const MAX_FILE: usize = 512 * 1024;
const MAX_TOTAL: usize = 24 * MIB;
const MAX_TIME: Duration = Duration::from_secs(60);

fn protected(s: &str) -> bool {
    let name = s.to_ascii_lowercase();
    name.starts_with('.')
        || sensitive(&name)
        || matches!(
            name.as_str(),
            "proc"
                | "sys"
                | "dev"
                | "run"
                | "tmp"
                | "boot"
                | "lost+found"
                | "security"
                | "ssl"
                | "ssh"
                | "keys"
                | "key"
                | "pki"
                | "certs"
                | "keychain"
                | "auth"
                | "auth.log"
                | "secure"
                | "login"
                | "logins.json"
                | "gshadow"
                | "opasswd"
                | "master.passwd"
                | "passwd-"
                | "shadow-"
                | "access.log"
                | "environ"
                | "keytab"
                | "id_ecdsa"
        )
        || name.starts_with("id_rsa")
        || name.starts_with("ssh_host_")
        || name.starts_with("auth.")
        || name.starts_with("config.")
        || name.starts_with("settings.")
        || name.starts_with("application.")
        || name.starts_with("appsettings.")
        || name.contains("apikey")
        || name.contains("private_key")
        || name.contains("private-key")
        || name.contains("keystore")
        || name.contains("passwd")
        || matches!(
            name.rsplit('.').next(),
            Some("pfx" | "jks" | "p12" | "ppk" | "kdbx" | "kdb" | "keytab" | "crt" | "der")
        )
}

pub(super) fn restricted_path(path: &str) -> bool {
    path.split('/').skip(1).any(protected) || path.matches('/').count() > 48
}

fn business_text(name: &str) -> bool {
    matches!(
        name.to_ascii_lowercase().rsplit('.').next(),
        Some(
            "txt"
                | "md"
                | "markdown"
                | "rst"
                | "adoc"
                | "csv"
                | "tsv"
                | "html"
                | "htm"
                | "css"
                | "scss"
                | "vue"
                | "jsx"
                | "tsx"
                | "js"
                | "ts"
                | "php"
                | "java"
                | "py"
                | "rs"
                | "rb"
                | "go"
                | "json"
                | "jsonl"
                | "xml"
                | "log"
        )
    )
}

fn hits(data: &[u8], pattern: &Regex) -> Option<String> {
    if data.contains(&0) {
        return None;
    }
    let text = std::str::from_utf8(data).ok()?;
    if re!(r"(?i)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----").is_match(text) {
        return None;
    }
    let mut lines = Vec::new();
    let mut count = 0;
    for (i, line) in text.lines().enumerate() {
        if line.len() > 16_384 || !pattern.is_match(line)
            || re!(r"(?i)(?:pass(?:word|wd|phrase)|\bpwd\b|authorization|bearer |cookie|secret|token|api[_-]?key|private[_ -]?key|credential|session[_-]?id|密码|口令|令牌|密钥)").is_match(line)
        {
            continue;
        }
        count += 1;
        if lines.len() < 8 {
            lines.push((i + 1).to_string());
        }
    }
    (count > 0).then(|| {
        format!(
            "第 {} 行{} · 共 {count} 行",
            lines.join("、"),
            if count > lines.len() { " 等" } else { "" }
        )
    })
}

/// Return at most one result per file. Content results identify line numbers
/// without copying remote text into the UI, archives or application logs.
pub fn search(
    src: &dyn Source,
    root: &str,
    query: &str,
    content: bool,
    stop: &AtomicBool,
) -> (Vec<Finding>, String) {
    let canceled = || stop.load(Ordering::Relaxed);
    if canceled() {
        return (vec![], "搜索已取消".into());
    }
    let Some(root) = norm_root(root).filter(|p| p != "/" && !restricted_path(p)) else {
        return (
            vec![],
            "请指定具体的项目目录，例如 /var/www，已排除系统虚拟路径及认证目录".into(),
        );
    };
    if query.trim().is_empty() || query.len() > 512 || query.chars().any(bad_char) {
        return (vec![], "请输入单行关键词，最多 512 字节".into());
    }
    let Ok(pattern) = regex::RegexBuilder::new(&regex::escape(query))
        .case_insensitive(true)
        .build()
    else {
        return (vec![], "关键词无效".into());
    };
    let start = Instant::now();
    if src.validate_path(&root, true).is_err() {
        return (
            vec![],
            "无法确认目录，请检查权限并使用无链接的绝对路径".into(),
        );
    }
    let mut q = VecDeque::from([(root, 0)]);
    let (mut dirs, mut names, mut reads, mut bytes, mut skipped, mut errors) = (0, 0, 0, 0, 0, 0);
    let mut limited = false;
    let mut results = Vec::new();
    'walk: while let Some((dir, depth)) = q.pop_front() {
        if canceled() || start.elapsed() >= MAX_TIME || dirs >= MAX_DIRS {
            limited = true;
            break;
        }
        dirs += 1;
        let Ok(mut entries) = src.list(&dir) else {
            errors += 1;
            continue;
        };
        if entries.len() > MAX_NAMES - names {
            entries.truncate(MAX_NAMES - names);
            limited = true;
        }
        entries.sort_unstable_by(|a, b| a.name.cmp(&b.name));
        entries.dedup_by(|a, b| a.name == b.name);
        for e in entries {
            if canceled() || start.elapsed() >= MAX_TIME || results.len() >= MAX_HITS {
                limited = true;
                break 'walk;
            }
            names += 1;
            if !normal(&e.name) || protected(&e.name) || dir.len() + e.name.len() + 1 > 1024 {
                skipped += 1;
                continue;
            }
            let path = join(&dir, &e.name);
            if e.dir {
                if matches!(
                    e.name.as_str(),
                    "node_modules" | "target" | "vendor" | "__pycache__" | "overlay2" | "venv"
                ) {
                    skipped += 1;
                } else if depth == MAX_DEPTH || dirs + q.len() >= MAX_DIRS {
                    limited = true;
                } else {
                    q.push_back((path, depth + 1));
                }
                continue;
            }
            let (category, value) = if content {
                if !business_text(&e.name) || e.size > MAX_FILE as u64 {
                    skipped += 1;
                    continue;
                }
                if reads >= MAX_READS || bytes + MAX_FILE > MAX_TOTAL {
                    limited = true;
                    break 'walk;
                }
                reads += 1;
                let Ok(data) = src.read(&path, MAX_FILE) else {
                    errors += 1;
                    continue;
                };
                bytes += data.len().min(MAX_FILE);
                if data.len() > MAX_FILE || data.len() as u64 != e.size {
                    skipped += 1;
                    continue;
                }
                let Some(value) = hits(&data, &pattern) else {
                    continue;
                };
                ("文件内容", value)
            } else if pattern.is_match(&e.name) {
                ("文件名", format!("{} 字节", e.size))
            } else {
                continue;
            };
            results.push(Finding {
                category: category.into(),
                label: e.name,
                value,
                path,
            });
        }
        if names == MAX_NAMES && !q.is_empty() {
            limited = true;
            break;
        }
    }
    let status = if canceled() {
        "已取消"
    } else if limited {
        "达到搜索上限"
    } else {
        "搜索完成"
    };
    let bounds = if content {
        "仅 UTF-8 业务文本 ≤512 KiB，单行 ≤16 KiB，总计 ≤24 MiB"
    } else {
        "仅普通文件名"
    };
    let note = format!(
        "{status} · {} 个匹配文件 · {dirs} 目录 · 跳过 {skipped} 项，{errors} 次读取失败 · {bounds} · 排除链接、隐藏项、认证及系统目录 · 最多 300 个结果，递归 12 层，60 秒",
        results.len()
    );
    (results, note)
}
