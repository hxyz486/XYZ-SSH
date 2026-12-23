use super::*;

pub fn proc_allowed(p: &str) -> bool {
    matches!(
        p,
        "/proc/sys/kernel/osrelease"
            | "/proc/cpuinfo"
            | "/proc/meminfo"
            | "/proc/uptime"
            | "/proc/stat"
    )
}
pub fn is_host(p: &str) -> bool {
    proc_allowed(p)
        || matches!(
            p,
            "/etc/hostname"
                | "/etc/timezone"
                | "/etc/os-release"
                | "/usr/lib/os-release"
                | "/etc/centos-release"
                | "/etc/redhat-release"
                | "/etc/debian_version"
                | "/etc/ssh/sshd_config"
                | "/etc/my.cnf"
                | "/etc/redis.conf"
                | "/var/log/dmesg"
                | "/var/log/messages"
                | "/var/log/syslog"
                | "/var/log/wtmp"
                | "/etc/lsb-release"
        )
        || (p.starts_with("/etc/ssh/sshd_config.d/") && p.ends_with(".conf"))
        || ((p.contains("/mysql/") || p.contains("/my.cnf.d/")) && p.ends_with(".cnf"))
        || matches!(leaf(p), "postgresql.conf" | "redis.conf")
}
fn setting<'a>(s: &'a str, k: &str) -> Option<&'a str> {
    s.lines()
        .filter_map(|l| l.trim().split_once('='))
        .find_map(|(name, val)| (name == k).then(|| val.trim().trim_matches(['\'', '"'])))
}
pub fn inspect(p: &str, s: &str, r: &mut Report) {
    let x = s.trim();
    let plain = re!(r"^[a-zA-Z0-9_.+~-]{1,253}$");
    match p {
        "/etc/os-release" | "/usr/lib/os-release" | "/etc/lsb-release" => {
            if let Some(os) =
                setting(x, "PRETTY_NAME").or_else(|| setting(x, "DISTRIB_DESCRIPTION"))
            {
                r.once("操作系统", os, p);
            } else if let Some(os) = setting(x, "NAME") {
                r.once(
                    "操作系统",
                    &format!("{} {}", os, setting(x, "VERSION_ID").unwrap_or("")),
                    p,
                );
            }
        }
        "/etc/redhat-release" | "/etc/centos-release" => {
            if let Some(l) = x.lines().next()
                && l.contains("release")
            {
                r.once("操作系统", l, p)
            }
        }
        "/etc/debian_version" if plain.is_match(x) => r.add("基础信息", "Debian 基础版本", x, p),
        "/etc/hostname" if plain.is_match(x) => r.add("基础信息", "主机名", x, p),
        "/etc/timezone" if re!(r"^[A-Za-z][A-Za-z0-9_/+-]{0,96}$").is_match(x) => {
            r.add("基础信息", "系统时区", x, p)
        }
        "/proc/sys/kernel/osrelease" if plain.is_match(x) => r.add("基础信息", "内核版本", x, p),
        "/proc/stat" => {
            if let Some(c) = re!(r"(?m)^btime\s+(\d{9,11})\s*$").captures(x)
                && let Some(t) = c[1].parse().ok().and_then(timestamp)
            {
                r.add("基础信息", "最近开机", t, p)
            }
        }
        "/proc/uptime" => {
            if let Some(t) = x
                .split_whitespace()
                .next()
                .and_then(|n| n.split('.').next()?.parse::<u64>().ok())
            {
                r.add(
                    "基础信息",
                    "运行时间",
                    format!(
                        "{} 天 {} 小时 {} 分钟",
                        t / 86400,
                        t / 3600 % 24,
                        t / 60 % 60
                    ),
                    p,
                )
            }
        }
        "/proc/cpuinfo" => {
            if let Some(c) =
                re!(r"(?m)^(?:model name|Hardware|Processor)\s*:\s*([^\n]{1,160})").captures(x)
            {
                r.add("基础信息", "处理器型号", &c[1], p)
            }
            let count = re!(r"(?m)^processor\s*:\s*[0-9]+").find_iter(x).count();
            if count > 0 {
                r.add("基础信息", "可见逻辑处理器", count.to_string(), p)
            }
        }
        "/proc/meminfo" => {
            for cap in re!(r"(?m)^(MemTotal|MemAvailable):\s+([0-9]{1,16}) kB").captures_iter(x) {
                if let Ok(kib) = cap[2].parse::<u64>() {
                    r.add(
                        "基础信息",
                        if &cap[1] == "MemTotal" {
                            "内存容量"
                        } else {
                            "可用内存"
                        },
                        format!("{:.2} GiB", kib as f64 / MIB as f64),
                        p,
                    )
                }
            }
        }
        "/var/log/messages" | "/var/log/dmesg" | "/var/log/syslog" => {
            if let Some(c) = re!(r"\bLinux version ([0-9][\w.+~-]{1,128})")
                .captures_iter(x)
                .last()
            {
                r.add("基础信息", "历史内核记录", &c[1], p);
            }
        }
        _ => {
            let service = if p.contains("/ssh/") {
                "SSH"
            } else if p.ends_with(".cnf") {
                "MySQL"
            } else if p.ends_with("/redis.conf") {
                "Redis"
            } else if p.ends_with("/postgresql.conf") {
                "PostgreSQL"
            } else {
                return;
            };
            let mut server = true;
            let mut mysql_section = false;
            for (i, line) in s.lines().enumerate() {
                let line = line.split('#').next().unwrap_or("").trim();
                if service == "SSH" && re!(r"(?i)^match\b").is_match(line) {
                    break;
                }
                if line.starts_with('[') && service == "MySQL" {
                    server = matches!(
                        line.to_ascii_lowercase().as_str(),
                        "[server]" | "[mysqld]" | "[mariadb]"
                    );
                    mysql_section = server;
                    continue;
                }
                if service == "PostgreSQL" || mysql_section {
                    auth::server_setting(service, line, r);
                }
                if server
                    && let Some(m) =
                        re!(r"(?i)^port(?:\s*=\s*|\s+)([0-9]{1,5})(?:\s|$)").captures(line)
                    && let Ok(port) = m[1].parse::<u16>()
                    && port > 0
                {
                    r.add(
                        "基础信息",
                        &format!("{service} 配置端口"),
                        format!("{port} · 第 {} 行", i + 1),
                        p,
                    )
                }
            }
        }
    }
}
pub fn wtmp(p: &str, data: &[u8], r: &mut Report) {
    // glibc Linux utmp layout only. Ignore partial records and invalid time values.
    let mut boots = 0;
    for b in data.as_chunks::<384>().0.iter().rev() {
        let kind = u16::from_le_bytes([b[0], b[1]]);
        let ts = u32::from_le_bytes([b[340], b[341], b[342], b[343]]) as i64;
        if !(946684800..=2147483647).contains(&ts) {
            continue;
        }
        let Some(t) = timestamp(ts) else { continue };
        if kind == 2 && &b[44..51] == b"reboot\0" {
            boots += 1;
            if boots == 1 {
                r.add("基础信息", "历史开机记录", t, p)
            }
        } else if kind == 7 {
            let field = |s: &[u8]| {
                String::from_utf8_lossy(s.split(|v| *v == 0).next().unwrap_or(&[])).into_owned()
            };
            let name = field(&b[44..76]);
            let host = field(&b[76..332]);
            if !re!(r"^[\w.-]{1,32}$").is_match(&name) {
                continue;
            }
            let h = if host.parse::<std::net::IpAddr>().is_ok() {
                host
            } else {
                "未记录来源 IP".into()
            };
            r.add(
                "登录记录",
                "wtmp 登录记录",
                format!("{t} · {name} · {h}"),
                p,
            );
        }
    }
}
