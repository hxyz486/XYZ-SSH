use super::*;
use serde_json::Value;
use std::{
    collections::BTreeMap,
    io::{Cursor, Read},
};

fn number(s: &str) -> Option<&str> {
    re!(r"\b\d+(?:\.\d+){1,4}(?:\.(?:RELEASE|Final))?\b")
        .find(s)
        .map(|m| m.as_str())
}

fn framework(key: &str) -> Option<&'static str> {
    Some(match key.to_ascii_lowercase().as_str() {
        "laravel/framework" => "Laravel",
        "topthink/framework" | "topthink/think" => "ThinkPHP",
        "symfony/framework-bundle" | "symfony/symfony" => "Symfony",
        "yiisoft/yii2" => "Yii 2",
        "codeigniter4/framework" => "CodeIgniter",
        "drupal/core" => "Drupal",
        "slim/slim" => "Slim",
        "hyperf/hyperf" | "hyperf/framework" => "Hyperf",
        "react" => "React",
        "vue" => "Vue",
        "express" => "Express",
        "next" => "Next.js",
        "nuxt" => "Nuxt",
        "koa" => "Koa",
        "fastify" => "Fastify",
        "@angular/core" => "Angular",
        "@nestjs/core" => "NestJS",
        "svelte" => "Svelte",
        "vite" => "Vite",
        "element-plus" => "Element Plus",
        "axios" => "Axios",
        "webpack" => "Webpack",
        "django" => "Django",
        "fastapi" => "FastAPI",
        "flask" => "Flask",
        "sqlalchemy" => "SQLAlchemy",
        "sqlmodel" => "SQLModel",
        "tornado" => "Tornado",
        "uvicorn" => "Uvicorn",
        "rails" => "Ruby on Rails",
        "sinatra" => "Sinatra",
        "sidekiq" => "Sidekiq",
        "puma" => "Puma",
        "rack" => "Rack",
        "spring-boot" | "spring-boot-starter-parent" | "spring-boot-starter-web" => "Spring Boot",
        "spring-core" => "Spring",
        "spring-security-core" => "Spring Security",
        "mybatis" | "mybatis-spring-boot-starter" => "MyBatis",
        "shiro-core" => "Apache Shiro",
        "hibernate-core" => "Hibernate",
        "netty-all" => "Netty",
        "redis" | "ioredis" | "predis/predis" => "Redis 客户端",
        "pg" | "psycopg2" | "psycopg2-binary" | "psycopg" | "postgresql" => "PostgreSQL 客户端",
        "mysql" | "mysql2" | "pymysql" | "mysql-connector-java" | "mysql-connector-j" => {
            "MySQL 客户端"
        }
        "mongoose" | "pymongo" => "MongoDB 客户端",
        "github.com/gin-gonic/gin" => "Gin",
        "github.com/gofiber/fiber/v2" => "Fiber",
        "gorm.io/gorm" => "GORM",
        "axum" => "Axum",
        "actix-web" => "Actix Web",
        _ => return None,
    })
}
fn dep(p: &str, key: &str, value: &str, r: &mut Report) {
    if let Some(name) = framework(key) {
        let detail = if re!(r"^[~^<>=v0-9.*+ |~-]{1,72}$").is_match(value) {
            format!("清单声明 {}", value.trim())
        } else if let Some(ver) = number(value.trim_start_matches('v')) {
            format!("清单版本标记 {ver}")
        } else {
            "依赖清单".to_owned()
        };
        r.add("应用栈", name, detail, p);
    }
}
pub fn manifest(p: &str, s: &str, r: &mut Report) {
    let n = leaf(p).to_ascii_lowercase();
    if p.ends_with("/gitlab-rails/VERSION") {
        if let Some(ver) = number(s) {
            r.add("应用栈", "GitLab", ver, p)
        }
    } else if p.ends_with("/thinkphp/base.php") || p.ends_with("/wp-includes/version.php") {
        if let Some(c) =
            re!(r#"(?i)(?:THINK_VERSION|wp_version)["'\s,=]+v?(\d+(?:\.\d+){1,4})"#).captures(s)
        {
            r.add(
                "应用栈",
                if p.ends_with("base.php") {
                    "ThinkPHP"
                } else {
                    "WordPress"
                },
                &c[1],
                p,
            )
        }
    } else if n.ends_with(".json") || n == "composer.lock" {
        let Ok(v) = serde_json::from_str::<Value>(s) else {
            return;
        };
        for group in [
            "dependencies",
            "devDependencies",
            "peerDependencies",
            "require",
            "require-dev",
        ] {
            if let Some(map) = v[group].as_object() {
                for (key, ver) in map.iter().take(4000) {
                    dep(
                        p,
                        key,
                        ver.as_str()
                            .or_else(|| ver["version"].as_str())
                            .unwrap_or(""),
                        r,
                    )
                }
            }
        }
        if let Some(items) = v["packages"].as_array() {
            for obj in items.iter().take(4000) {
                if let Some(name) = obj["name"].as_str() {
                    dep(p, name, obj["version"].as_str().unwrap_or(""), r)
                }
            }
        }
        if let Some(items) = v["packages"].as_object() {
            for (key, val) in items.iter().take(4000) {
                if let Some(key) = key.strip_prefix("node_modules/") {
                    dep(p, key, val["version"].as_str().unwrap_or(""), r)
                }
            }
        }
    } else if n == "pom.xml" {
        for tag in ["dependency", "parent"] {
            let open = format!("<{tag}>");
            let end = format!("</{tag}>");
            for chunk in s.split(&open).skip(1).take(512) {
                let Some((item, _)) = chunk.split_once(&end) else {
                    continue;
                };
                if item.len() <= 8192
                    && let Some(k) = re!(r"<artifactId>\s*([\w.-]+)").captures(item)
                {
                    let ver = re!(r"<version>\s*([\w.-]+)").captures(item);
                    dep(p, &k[1], ver.as_ref().map(|m| &m[1]).unwrap_or(""), r)
                }
            }
        }
    } else {
        for line in s.lines().filter(|l| l.len() < 768).take(16000) {
            if let Some(m)=re!(r#"^\s*(?:gem\s+)?["']?([A-Za-z][\w./-]{1,96})["']?\s*[=~^>:(,"' \t]+v?([0-9][\w.-]{0,32})"#).captures(line){
                dep(p,&m[1],&m[2],r);
            }else if let Some(k)=re!(r"^\s*([A-Za-z][\w./-]{1,96})\s*$").captures(line){dep(p,&k[1],"",r)}
            else if let Some(k)=re!(r#"([\w-]+):(\d+\.[\w.-]{1,32})["']"#).captures(line){dep(p,&k[1],&k[2],r)}
        }
    }
}
pub fn jar(p: &str, data: &[u8], r: &mut Report) {
    let Ok(archive) = zip::ZipArchive::new(Cursor::new(data)) else {
        r.add("应用栈", "Java 程序包", "无法读取完整中央目录", p);
        return;
    };
    r.add(
        "应用栈",
        "Java 归档",
        format!("中央目录 {} 项", archive.len()),
        p,
    );
    for f in archive.file_names().take(50000) {
        if let Some(m) = re!(r"^([\w.-]+?)-([0-9][\w.-]{1,36})\.jar$").captures(leaf(f))
            && let Some(name) = framework(&m[1])
        {
            r.add("应用栈", name, format!("包内依赖 {}", &m[2]), p);
        }
    }
}
pub fn source(p: &str, s: &str, r: &mut Report) {
    // Report fixed algorithm names and line numbers only. Never reproduce source lines.
    if p.ends_with(".py") {
        for item in re!(r"(?m)^[ \t]*(?:from|import)\s+([a-zA-Z][a-zA-Z0-9_]*)\b")
            .captures_iter(s)
            .take(512)
        {
            if let Some(name) = framework(&item[1]) {
                r.add("应用栈", name, "Python 导入标记", p)
            }
        }
    }
    let rules = [
        ("MD5", "摘要", re!(r"(?i)\b(?:md5|md5_file|md5digest)\s*\(")),
        ("SHA-1", "摘要", re!(r"(?i)\bsha1(?:_file)?\s*\(")),
        (
            "SHA-256",
            "摘要",
            re!(r#"(?i)\bsha256\s*\(|\b(?:hash|createHash|getInstance)\s*\(\s*["']sha-?256"#),
        ),
        (
            "SHA-512",
            "摘要",
            re!(r#"(?i)\bsha512\s*\(|\b(?:hash|createHash|getInstance)\s*\(\s*["']sha-?512"#),
        ),
        (
            "HMAC",
            "消息认证",
            re!(r"(?i)\b(?:hash_hmac|hmac\.new|createHmac)\s*\("),
        ),
        (
            "AES",
            "对称加密",
            re!(
                r#"(?i)\bAES\.(?:new|encrypt|decrypt)|\bAES(?:-\d+)?-(?:gcm|cbc|ecb|ctr)\b|Cipher\.getInstance\(\s*["']AES"#
            ),
        ),
        (
            "RSA",
            "非对称算法",
            re!(
                r#"(?i)\b(?:RSA\.(?:new|encrypt|decrypt|generate)|openssl_(?:private|public)_(?:decrypt|encrypt))\s*\(|getInstance\(\s*["']RSA"#
            ),
        ),
        (
            "bcrypt",
            "口令散列",
            re!(
                r"(?i)\b(?:BCryptPasswordEncoder|bcrypt\.(?:hashpw|gensalt|hash)|PASSWORD_BCRYPT)\b"
            ),
        ),
        (
            "Argon2",
            "口令散列",
            re!(r"(?i)\b(?:Argon2PasswordEncoder|PASSWORD_ARGON2ID?|argon2\.hash)\b"),
        ),
        (
            "PBKDF2",
            "密钥派生",
            re!(r"(?i)\b(?:pbkdf2_hmac|PBKDF2WithHmac\w+|pbkdf2Sync)\b"),
        ),
        (
            "PHP password_hash",
            "口令散列接口",
            re!(r"(?i)\bpassword_hash\s*\("),
        ),
        (
            "OpenSSL",
            "加解密接口",
            re!(r"(?i)\bopenssl_(?:encrypt|decrypt)\s*\("),
        ),
    ];
    for (name, kind, pat) in rules {
        if let Some(m) = pat.find(s) {
            let line = s.as_bytes()[..m.start()]
                .iter()
                .filter(|c| **c == b'\n')
                .count()
                + 1;
            r.add(
                "算法",
                name,
                format!("{kind} · 第 {line} 行静态标记，未验证实际用途"),
                p,
            )
        }
    }
}
pub fn database(p: &str, size: u64, data: &[u8], incomplete: bool, r: &mut Report) {
    let n = leaf(p).to_ascii_lowercase();
    let label;
    let detail;
    if n == "pg_version" {
        let x = String::from_utf8_lossy(data);
        if !re!(r"^[0-9]{1,2}(?:\.[0-9]{1,2})?$").is_match(x.trim()) {
            return;
        }
        label = "PostgreSQL";
        detail = format!("版本 {} · 数据目录版本标记", x.trim());
        r.add("应用栈", "PostgreSQL", x.trim(), p);
    } else if data.starts_with(b"SQLite format 3\0") && data.len() >= 100 {
        let mut page = u16::from_be_bytes([data[16], data[17]]) as u32;
        if page == 1 {
            page = 65536;
        }
        if !(512..=65536).contains(&page) || !page.is_power_of_two() {
            return;
        }
        label = "SQLite";
        detail = format!("{size} 字节 · 每页 {page} 字节 · SQLite 文件头");
    } else if n.ends_with(".rdb")
        && data.starts_with(b"REDIS")
        && data.len() >= 9
        && data[5..9].iter().all(u8::is_ascii_digit)
    {
        label = "Redis RDB";
        detail = format!(
            "格式 {} · {size} 字节",
            String::from_utf8_lossy(&data[5..9])
        )
    } else if n.ends_with(".sql") || n.ends_with(".sql.gz") {
        let mut part = Vec::new();
        let mut partial = incomplete;
        let sample = if n.ends_with(".gz") {
            let status = flate2::read::GzDecoder::new(data)
                .take(4 * MIB as u64 + 1)
                .read_to_end(&mut part);
            partial |= status.is_err() || part.len() > 4 * MIB;
            &part[..]
        } else {
            data
        };
        let text = String::from_utf8_lossy(sample);
        let matches = re!(r"(?im)^[ \t]*CREATE[ \t]+TABLE\b")
            .find_iter(&text)
            .count();
        label = if matches > 0 {
            "SQL 备份"
        } else {
            "SQL 文件候选"
        };
        detail = format!(
            "{size} 字节 · {}范围含 {matches} 处建表语句标记",
            if partial { "已读前缀" } else { "文件" }
        );
    } else {
        label = "数据文件候选";
        detail = format!("{size} 字节 · 未确认文件格式")
    }
    r.add("数据库", label, detail, p);
    if r.db.len() < 480 {
        r.db.push(p.into());
    }
}

pub fn workflow(p: &str, s: &str, r: &mut Report) {
    let Ok(v) = serde_json::from_str::<Value>(s) else {
        return;
    };
    let mut counts = BTreeMap::<&str, usize>::new();
    let nodes: Vec<&Value> = if let Some(nodes) = v["nodes"].as_array().or_else(|| v.as_array()) {
        nodes.iter().take(5000).collect()
    } else if let Some(map) = v.as_object() {
        map.values()
            .filter(|e| e.get("class_type").is_some())
            .take(5000)
            .collect()
    } else {
        return;
    };
    for node in nodes {
        if let Some(kind) = node
            .get("type")
            .or_else(|| node.get("class_type"))
            .and_then(Value::as_str)
            && re!(r"^[\w./ -]{1,64}$").is_match(kind)
            && !sensitive(&kind.to_ascii_lowercase())
        {
            *counts.entry(kind).or_default() += 1;
        }
    }
    if counts.is_empty() {
        return;
    }
    let total: usize = counts.values().sum();
    let names = counts
        .iter()
        .take(15)
        .map(|(k, n)| format!("{k} × {n}"))
        .collect::<Vec<_>>()
        .join("、");
    r.add(
        "工作流",
        "节点类型",
        format!("已识别 {total} 个节点 · {names}"),
        p,
    );
}

/// Only report explicit software-version strings, never Docker log messages.
pub fn database_version(p: &str, s: &str, r: &mut Report) {
    let versions = [
        (
            "MariaDB",
            re!(
                r"(?i)\b([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,4}-MariaDB(?:-[0-9]{1,4}:[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,4}\+maria~(?:buster|bullseye|bookworm|trixie|forky|xenial|bionic|focal|jammy|noble|resolute))?)\b"
            ),
        ),
        (
            "PostgreSQL",
            re!(r"(?i)\bstarting PostgreSQL ([0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,4})?)\b"),
        ),
        (
            "MySQL",
            re!(r"(?i)\bmysqld \(mysqld ([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,4})\) starting\b"),
        ),
    ];
    for (label, version) in versions {
        for c in version.captures_iter(s).take(64) {
            r.add("应用栈", label, format!("{} · 容器日志版本标记", &c[1]), p);
        }
    }
}
