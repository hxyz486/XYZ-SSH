use super::*;
use serde_json::Value;
use std::{collections::BTreeSet, net::IpAddr};

fn safe(v: &str) -> bool {
    re!(r"^[\w./:@+,~-]{1,200}$").is_match(v) && !sensitive(&v.to_ascii_lowercase())
}
fn path(v: &str) -> Option<String> {
    let value = v.trim().trim_matches(['"', '\'']);
    if !value.starts_with('/')
        || value.contains(['$', '?', '#', '@', ';', '{', '}'])
        || value.split('/').any(|v| sensitive(&v.to_ascii_lowercase()))
    {
        return None;
    }
    norm_root(value)
}
pub fn is_deploy(p: &str, n: &str) -> bool {
    matches!(
        n,
        "config.v2.json"
            | "hostconfig.json"
            | "docker-compose.yaml"
            | "docker-compose.yml"
            | "compose.yml"
            | "compose.yaml"
    ) || matches!(
        p,
        "/etc/pve/.members"
            | "/etc/pve/.vmlist"
            | "/etc/pve/corosync.conf"
            | "/etc/corosync/corosync.conf"
    ) || re!(r"^/etc/pve/(?:nodes/[A-Za-z0-9_.-]+/)?(?:lxc|qemu-server)/[1-9]\d{2,8}\.conf$")
        .is_match(p)
}
#[derive(Default)]
struct Site {
    names: BTreeSet<String>,
    ports: BTreeSet<u16>,
    roots: BTreeSet<String>,
    indexes: BTreeSet<String>,
}
impl Site {
    fn emit(&mut self, p: &str, service: &str, r: &mut Report) {
        if self.names.is_empty() && self.roots.is_empty() && self.ports.is_empty() {
            return;
        }
        let mut parts = Vec::new();
        if !self.names.is_empty() {
            parts.push(
                self.names
                    .iter()
                    .take(12)
                    .cloned()
                    .collect::<Vec<_>>()
                    .join(", "),
            )
        }
        if !self.ports.is_empty() {
            let ports = self
                .ports
                .iter()
                .map(u16::to_string)
                .collect::<Vec<_>>()
                .join(", ");
            r.add("基础信息", &format!("{service} 配置端口"), &ports, p);
            parts.push(format!("配置端口 {ports}"))
        }
        for root in self.roots.iter().take(6) {
            parts.push(format!("目录 {root}"));
            let mut project = root.as_str();
            if matches!(leaf(root), "public" | "dist" | "web" | "html")
                && root.matches('/').count() >= 4
            {
                project = root.rsplit_once('/').unwrap().0
            }
            if project.matches('/').count() >= 2
                && r.apps.len() < 512
                && !r.apps.iter().any(|x| x == project)
            {
                r.apps.push(project.into())
            }
        }
        if !self.indexes.is_empty() {
            parts.push(format!(
                "默认文件 {}",
                self.indexes
                    .iter()
                    .take(6)
                    .cloned()
                    .collect::<Vec<_>>()
                    .join(", ")
            ))
        }
        r.add("网站", &format!("{service} 站点配置"), parts.join(" · "), p);
        *self = Self::default();
    }
    fn port(&mut self, word: &str) {
        if let Some(last) = word.rsplit(':').next()
            && let Ok(n) = last.trim_end_matches('>').parse::<u16>()
            && n > 0
        {
            self.ports.insert(n);
        }
    }
}
pub fn site(p: &str, s: &str, r: &mut Report) {
    let apache = p.contains("/apache")
        || p.contains("/httpd")
        || re!(r"(?im)^\s*<VirtualHost\s").is_match(s);
    let caddy = leaf(p).eq_ignore_ascii_case("Caddyfile");
    let service = if apache {
        "Apache"
    } else if caddy {
        "Caddy"
    } else {
        "Nginx"
    };
    let mut site = Site::default();
    let mut depth = 0usize;
    let mut start = None;
    let mut hit = false;
    for line in s.lines().filter(|l| l.len() < 16384) {
        let line = line.split('#').next().unwrap_or("");
        for part in line.split_inclusive([';', '{', '}']) {
            let cmd = part.trim().trim_end_matches([';', '{', '}']).trim();
            let mut words = cmd.split_whitespace();
            let key = words.next().unwrap_or("");
            let directive = key.to_ascii_lowercase();
            let one = words.next().unwrap_or("");
            let more = std::iter::once(one).chain(words);
            if part.ends_with('{') {
                if (caddy && depth == 0) || directive == "server" {
                    site.emit(p, service, r);
                    start = Some(depth);
                    if caddy && safe(key) {
                        site.names.insert(key.into());
                        if key.contains(':') {
                            site.port(key)
                        }
                    }
                }
                depth += 1;
            }
            if directive == "<virtualhost" {
                site.emit(p, service, r);
                for entry in more {
                    site.port(entry)
                }
            } else if directive == "</virtualhost>" {
                site.emit(p, service, r)
            } else if directive == "listen" {
                site.port(one)
            } else if matches!(
                directive.as_str(),
                "server_name" | "servername" | "serveralias"
            ) {
                for word in more.take(16) {
                    let word = word.trim_matches(['"', '\'']);
                    if re!(r"^[A-Za-z0-9.*_:\[\]-]{1,253}$").is_match(word) && word != "_" {
                        site.names.insert(word.into());
                    }
                }
            } else if matches!(directive.as_str(), "root" | "documentroot")
                && (caddy || start.is_none_or(|n| depth == n + 1))
            {
                let root = if caddy && one == "*" {
                    cmd.split_whitespace().nth(2).unwrap_or("")
                } else {
                    cmd[key.len()..].trim()
                };
                if let Some(path) = path(root) {
                    site.roots.insert(path);
                }
            } else if matches!(directive.as_str(), "index" | "directoryindex") {
                for index in more.take(8) {
                    if safe(index) && !index.contains('/') {
                        site.indexes.insert(index.into());
                    }
                }
            } else if matches!(
                directive.as_str(),
                "proxy_pass" | "proxypass" | "reverse_proxy"
            ) {
                r.add("网站", "反向代理配置", format!("{service} · {key}"), p);
                hit = true;
            }
            if !site.names.is_empty() || !site.roots.is_empty() || !site.ports.is_empty() {
                hit = true
            }
            if part.ends_with('}') {
                depth = depth.saturating_sub(1);
                if Some(depth) == start {
                    site.emit(p, service, r);
                    start = None;
                }
            }
        }
    }
    site.emit(p, service, r);
    if hit {
        r.add("应用栈", service, "服务配置文件", p)
    }
}

fn docker(p: &str, v: &Value, r: &mut Report) {
    if leaf(p) == "config.v2.json" {
        let name = v["Name"].as_str().unwrap_or("").trim_start_matches('/');
        if let Some(image) = v["Config"]["Image"]
            .as_str()
            .filter(|x| safe(x) && !x.contains('@'))
        {
            let name = if safe(name) { name } else { "未命名容器" };
            r.add(
                "容器",
                "Docker 容器配置",
                format!("{name} · 镜像 {image}"),
                p,
            )
        }
        if let Some(running) = v["State"]["Running"].as_bool() {
            r.add(
                "容器",
                "状态快照",
                if running { "运行中" } else { "已停止" },
                p,
            )
        }
        for (key, name) in [
            ("StartedAt", "记录的启动时间"),
            ("FinishedAt", "记录的结束时间"),
        ] {
            if let Some(t) = v["State"][key].as_str()
                && !t.starts_with("0001-")
                && chrono::DateTime::parse_from_rfc3339(t).is_ok()
            {
                r.add("容器", name, t, p)
            }
        }
        if let Some(mounts) = v["MountPoints"].as_object() {
            for (dest, info) in mounts.iter().take(64) {
                if let (Some(a), Some(b)) = (info["Source"].as_str().and_then(path), path(dest)) {
                    r.add("容器", "挂载目录", format!("{a} → {b}"), p)
                }
            }
        }
    } else {
        if let Some(ports) = v["PortBindings"].as_object() {
            for (dest, items) in ports.iter().take(128) {
                if !re!(r"^\d{1,5}/(tcp|udp|sctp)$").is_match(dest) {
                    continue;
                }
                for item in items.as_array().into_iter().flatten().take(10) {
                    if let Some(port) = item["HostPort"]
                        .as_str()
                        .and_then(|v| v.parse::<u16>().ok())
                        .filter(|p| *p > 0)
                    {
                        r.add("容器", "主机 → 容器端口", format!("{port} → {dest}"), p)
                    }
                }
            }
        }
        for raw in v["Binds"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .take(64)
        {
            let mut parts = raw.split(':');
            if let (Some(a), Some(b)) = (parts.next().and_then(path), parts.next().and_then(path)) {
                r.add("容器", "目录绑定", format!("{a} → {b}"), p)
            }
        }
        if let Some(mode) = v["NetworkMode"].as_str().filter(|x| safe(x)) {
            r.add("容器", "网络模式", mode, p)
        }
    }
}
fn guest(p: &str, s: &str, r: &mut Report) {
    let kind = if p.contains("/lxc/") { "LXC" } else { "QEMU" };
    let id = leaf(p).trim_end_matches(".conf");
    if kind == "QEMU" {
        r.pve.guest(id, p);
    }
    let node = p
        .strip_prefix("/etc/pve/nodes/")
        .and_then(|v| v.split('/').next())
        .unwrap_or("当前节点");
    let mut fields = vec![format!("{kind} {id}"), node.to_owned()];
    for l in s.lines() {
        if l.starts_with('[') {
            break;
        }
        let Some((k, v)) = l.split_once(':') else {
            continue;
        };
        let v = v.trim();
        if kind == "QEMU" && k == "smbios1" {
            if let Some(c) =
                re!(r"(?i)(?:^|,)\s*uuid=([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:,|$)")
                    .captures(v)
            {
                r.add("PVE", &format!("VMID {id} · SMBIOS UUID"), &c[1], p)
            }
        } else if kind == "QEMU" && k == "name" && safe(v) {
            r.add("PVE", &format!("VMID {id} · 名称"), v, p)
        }
        if matches!(
            k,
            "name" | "hostname" | "cores" | "sockets" | "memory" | "ostype" | "onboot"
        ) && safe(v)
        {
            fields.push(format!("{k}={v}"))
        }
        if re!(r"^(?:net|ipconfig)\d{1,3}$").is_match(k) {
            for pair in v.split(',') {
                if let Some((field, value)) = pair.split_once('=')
                    && matches!(field, "bridge" | "ip" | "ip6" | "tag")
                    && safe(value)
                {
                    fields.push(format!("{k}.{field}={value}"))
                }
            }
        }
        if re!(r"^(?:(?:scsi|virtio|sata|ide|mp)\d+|rootfs)$").is_match(k)
            && let Some(disk) = v.split(',').next().filter(|x| safe(x))
        {
            fields.push(format!("{k}={disk}"))
        }
    }
    r.add("PVE", "来宾配置", fields.join(" · "), p);
}
pub fn backup(p: &str, size: u64, r: &mut Report) {
    if let Some(c)=re!(r"^vzdump-(qemu|lxc)-(\d{3,9})-(\d{4}_\d\d_\d\d-\d\d_\d\d_\d\d)\.(?:vma|tar)(?:\.(?:gz|zst|lzo))?$").captures(leaf(p)){
        r.add("PVE","备份文件",format!("{} {} · {} · {size} 字节",&c[1],&c[2],&c[3]),p);
    }
}
pub fn inspect(p: &str, s: &str, r: &mut Report) {
    match leaf(p) {
        "config.v2.json" | "hostconfig.json" => {
            if let Ok(v) = serde_json::from_str(s) {
                docker(p, &v, r)
            }
        }
        "docker-compose.yaml" | "docker-compose.yml" | "compose.yml" | "compose.yaml" => {
            for c in re!(r#"(?m)^\s*image\s*:\s*["']?([\w./:-]{1,200})["']?\s*(?:#.*)?$"#)
                .captures_iter(s)
                .take(64)
            {
                r.add("容器", "Compose 镜像", &c[1], p)
            }
        }
        ".members" => {
            if let Ok(v) = serde_json::from_str::<Value>(s) {
                if let Some(cluster) = v["cluster"]["name"].as_str().filter(|k| safe(k)) {
                    r.add("PVE", "集群名称", cluster, p)
                }
                if let Some(nodes) = v["nodelist"].as_object() {
                    for (name, node) in nodes.iter().take(96) {
                        let addr = node["ip"]
                            .as_str()
                            .filter(|a| a.parse::<IpAddr>().is_ok())
                            .unwrap_or("未记录地址");
                        if safe(name) {
                            r.add("PVE", "节点记录", format!("{name} · {addr}"), p)
                        }
                    }
                }
            }
        }
        ".vmlist" => {
            if let Ok(v) = serde_json::from_str::<Value>(s)
                && let Some(items) = v["ids"].as_object()
            {
                r.pve.inventory(p);
                for (position, (id, item)) in items.iter().enumerate() {
                    let n = item["node"].as_str().unwrap_or("");
                    let kind = item["type"].as_str().unwrap_or("");
                    if kind == "qemu" {
                        r.pve.guest(id, p);
                    }
                    if position < 128
                        && safe(n)
                        && matches!(kind, "qemu" | "lxc")
                        && id.parse::<u32>().is_ok()
                    {
                        r.add("PVE", "来宾索引", format!("{kind} {id} · {n}"), p)
                    }
                }
            }
        }
        "corosync.conf" => {
            for cap in re!(r"(?m)^\s*cluster_name:\s*([\w.-]+)").captures_iter(s) {
                r.add("PVE", "集群名称", &cap[1], p)
            }
        }
        _ if p.starts_with("/etc/pve/") => guest(p, s, r),
        _ => {}
    }
}
