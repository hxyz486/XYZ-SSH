//! Proxmox VE files and the derivation of VM lifecycles from successful tasks.
//! No command, guest connection, or discovery of unlisted nodes is involved.
use super::*;
use std::{
    collections::{BTreeMap, BTreeSet},
    net::IpAddr,
};

#[derive(Default)]
pub(super) struct State {
    issue: Option<u16>,
    issue_proxmox: bool,
    package: Option<String>,
    module: Option<String>,
    storage: Option<String>,
    samples: Vec<(String, u64, i64)>,
    events: BTreeMap<u32, History>,
    recent: Vec<(i64, String, String)>,
    ids: BTreeSet<u32>,
    inventory: Option<String>,
}

#[derive(Default)]
struct History {
    created: BTreeMap<i64, String>,
    deleted: BTreeMap<i64, String>,
}

const ISSUE: &str = "/etc/issue";
const STATUS: &str = "/var/lib/dpkg/status";
const MODULE: &str = "/usr/share/perl5/PVE/pvecfg.pm";
const STORAGE: &str = "/etc/pve/storage.cfg";

pub(super) fn is_rrd(p: &str) -> bool {
    re!(r"^/var/lib/rrdcached/db/(?:pve2-storage|pve-storage-9\.0)/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,126}/local$").is_match(p)
}

pub(super) fn supports(p: &str) -> bool {
    matches!(p,ISSUE | STATUS | MODULE | STORAGE | "/etc/resolv.conf")
        || is_rrd(p)
        || re!(r"^/etc/network/interfaces(?:[.](?:bak|orig|backup|old|save)(?:[._-][0-9-]{1,20})?|~|[.]d/[A-Za-z0-9._-]+)?$").is_match(p)
        || re!(r"^/var/log/pve/tasks/index(?:[.][0-9]{1,2})?(?:[.]gz)?$").is_match(p)
}

fn port(text: &str) -> Option<u16> {
    re!(r"(?i)\bhttps?://(?:[a-z0-9.-]{1,253}|\[[0-9a-f:]{2,48}\]):([0-9]{1,5})(?:[/\s]|$)")
        .captures_iter(text)
        .filter_map(|c| c[1].parse().ok())
        .find(|n| *n != 0)
}

fn interfaces(p: &str, s: &str, r: &mut Report) {
    let mut name = "";
    let current = p == "/etc/network/interfaces" || p.starts_with("/etc/network/interfaces.d/");
    for raw in s.lines() {
        let mut words = raw.split('#').next().unwrap_or("").split_whitespace();
        match words.next() {
            Some("iface") => {
                name = words.next().unwrap_or("");
                if !re!(r"^vmbr[0-9]{1,5}$").is_match(name) {
                    name = "";
                }
                if !name.is_empty() && current {
                    let mode = words.nth(1).unwrap_or("");
                    if re!(r"^[a-zA-Z0-9_-]{1,32}$").is_match(mode) {
                        r.add("PVE", "网桥配置", format!("{name} · {mode}"), p);
                    }
                }
            }
            Some("bridge-ports" | "bridge_ports") if !name.is_empty() => {
                let ports = words
                    .take(16)
                    .filter(|v| re!(r"^[A-Za-z0-9_.:-]{1,48}$").is_match(v))
                    .collect::<Vec<_>>();
                if !ports.is_empty() {
                    let label = if current {
                        format!("当前网桥 {name} · bridge-ports")
                    } else {
                        format!("原始网桥候选 {name} · 备份 bridge-ports")
                    };
                    r.add("PVE", &label, ports.join(" "), p);
                }
            }
            Some("auto" | "allow-hotplug" | "source") => name = "",
            _ => {}
        }
    }
}

fn storage(s: &str, r: &mut Report) {
    let mut local = false;
    for line in s.lines() {
        let line = line.split('#').next().unwrap_or("");
        if let Some(c) =
            re!(r"^([A-Za-z0-9_-]{1,32}):[ \t]+([A-Za-z0-9_.-]{1,64})\s*$").captures(line)
        {
            local = &c[1] == "dir" && &c[2] == "local";
            r.add("PVE", "存储配置", format!("{} · {}", &c[2], &c[1]), STORAGE);
        } else if local
            && let Some(value) = line.trim().strip_prefix("path")
            && value.starts_with(char::is_whitespace)
            && value.trim().starts_with('/')
            && let Some(p) = norm_root(value.trim())
            && !search::restricted_path(&p)
        {
            r.pve.storage = Some(p.clone());
            r.add("PVE", "存储 local", format!("dir · path {p}"), STORAGE);
        }
    }
}

fn tasks(p: &str, s: &str, r: &mut Report) {
    // UPID node : pid : process-start : start-time : action : target : actor :
    // followed by the end timestamp and result. Both timestamps are hex.
    let pattern = re!(
        r"^UPID:([a-zA-Z0-9_.-]{1,128}):[0-9A-Fa-f]+:[0-9A-Fa-f]+:([0-9A-Fa-f]{8}):([a-z0-9_-]{1,48}):([0-9]{0,9}):[^:\s]+:(?:[ \t]+([0-9A-Fa-f]{8})(?:[ \t]+(.+))?)?$"
    );
    let state = &mut r.pve;
    let mut recent = Vec::new();
    for line in s.lines().filter(|l| l.len() <= 4096) {
        let Some(c) = pattern.captures(line.trim()) else {
            continue;
        };
        let Ok(start) = i64::from_str_radix(&c[2], 16) else {
            continue;
        };
        let end = c
            .get(5)
            .and_then(|v| i64::from_str_radix(v.as_str(), 16).ok());
        let ok = end.is_some_and(|t| t >= start) && c.get(6).is_some_and(|v| v.as_str() == "OK");
        if ok
            && matches!(&c[3], "qmcreate" | "qmdestroy")
            && let Ok(id) = c[4].parse::<u32>()
            && id >= 100
        {
            if state.events.len() < 2048 || state.events.contains_key(&id) {
                let history = state.events.entry(id).or_default();
                let records = if &c[3] == "qmcreate" {
                    &mut history.created
                } else {
                    &mut history.deleted
                };
                records.entry(start).or_insert_with(|| p.to_owned());
            } else {
                r.dropped += 1;
            }
        }
        let status = if ok {
            "完成"
        } else if end.is_some() {
            "未确认完成"
        } else {
            "无结束状态"
        };
        recent.push((start, format!("{} · {} {} · {status}", &c[1], &c[3], &c[4])));
    }
    recent.sort_unstable_by_key(|(t, _)| std::cmp::Reverse(*t));
    state.recent.extend(
        recent
            .into_iter()
            .take(32)
            .map(|(t, v)| (t, v, p.to_owned())),
    );
}

pub(super) fn inspect(p: &str, s: &str, r: &mut Report) {
    match p {
        ISSUE => {
            r.pve.issue = port(s);
            r.pve.issue_proxmox = re!(r"(?i)\bproxmox\b").is_match(s);
        }
        STATUS => {
            for record in s.replace('\r', "").split("\n\n") {
                if record.lines().any(|l| l == "Package: pve-manager")
                    && record.lines().any(|l| l == "Status: install ok installed")
                    && let Some(c) =
                        re!(r"(?m)^Version:[ \t]+([0-9][0-9a-zA-Z.:+~-]{0,47})$").captures(record)
                {
                    r.pve.package = Some(c[1].to_owned());
                    break;
                }
            }
        }
        MODULE => {
            if let Some(c) = re!(
                r#"(?m)^[ \t]*sub version\s*\{\s*return\s+['"](\d+\.\d+[0-9a-zA-Z.+~-]{0,32})['"]"#
            )
            .captures(s)
            {
                r.pve.module = Some(c[1].to_owned());
            }
        }
        STORAGE => storage(s, r),
        "/etc/resolv.conf" => {
            for line in s.lines() {
                let mut words = line
                    .split([';', '#'])
                    .next()
                    .unwrap_or("")
                    .split_whitespace();
                if words.next() == Some("nameserver")
                    && let Some(first) = words.next()
                    && first.parse::<IpAddr>().is_ok()
                {
                    r.add("基础信息", "首选 DNS", first, p);
                    break;
                }
            }
        }
        _ if p.starts_with("/etc/network/") => interfaces(p, s, r),
        _ if p.starts_with("/var/log/pve/tasks/") => tasks(p, s, r),
        _ => {}
    }
}

// RRDTool v3-v5, little-endian LP64 layout used on x86-64. Only the current
// GAUGE input named "total" is read from PDP prep. Never use a row average,
// guest file size, quota, or free-space value as the storage capacity.
fn sample(data: &[u8]) -> Option<(u64, i64)> {
    let u64_at = |offset: usize| -> Option<u64> {
        Some(u64::from_le_bytes(
            data.get(offset..offset + 8)?.try_into().ok()?,
        ))
    };
    let fixed = |offset: usize, len: usize| -> Option<&str> {
        let raw = data.get(offset..offset + len)?;
        std::str::from_utf8(raw.split(|b| *b == 0).next()?).ok()
    };
    if data.get(..4)? != b"RRD\0"
        || !matches!(fixed(4, 5)?, "0003" | "0004" | "0005")
        || f64::from_bits(u64_at(16)?) != 8.642135e130
    {
        return None;
    }
    let ds = u64_at(24)? as usize;
    let rra = u64_at(32)? as usize;
    if !(1..=16).contains(&ds) || !(1..=64).contains(&rra) {
        return None;
    }
    let live = 128 + 120 * (ds + rra);
    let time = i64::try_from(u64_at(live)?).ok()?;
    if !(946684800..=4_102_444_800).contains(&time) {
        return None;
    }
    for index in 0..ds {
        let off = 128 + index * 120;
        if fixed(off, 20)? == "total" && fixed(off + 20, 20)? == "GAUGE" {
            let raw = fixed(live + 16 + index * 112, 30)?.trim();
            let integer = if let Some((whole, fraction)) = raw.split_once('.') {
                if !fraction.bytes().all(|b| b == b'0') {
                    return None;
                }
                whole
            } else {
                raw
            };
            let value = integer.parse::<u64>().ok()?;
            return (value > 0).then_some((value, time));
        }
    }
    None
}
pub(super) fn storage_sample(p: &str, data: &[u8], r: &mut Report) {
    if let Some((total, t)) = sample(data) {
        r.pve.samples.push((p.to_owned(), total, t));
    }
}

fn size(bytes: u64) -> String {
    format!(
        "{bytes} 字节 · {:.2} GiB · {:.2} GB",
        bytes as f64 / (1024.0 * 1024.0 * 1024.0),
        bytes as f64 / 1e9
    )
}
fn display(seconds: i64) -> String {
    timestamp(seconds).unwrap_or_else(|| seconds.to_string())
}
fn legacy_timestamp(s: &str) -> Option<i64> {
    let c = re!(r"开始 (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC\+8(?:\s|$)").captures(s)?;
    Some(
        chrono::NaiveDateTime::parse_from_str(&c[1], "%Y-%m-%d %H:%M:%S")
            .ok()?
            .and_utc()
            .timestamp()
            - 8 * 3600,
    )
}
fn both(r: &mut Report, label: &str, value: impl AsRef<str>, path: &str) {
    for category in ["PVE", "基础信息"] {
        r.add(category, label, value.as_ref(), path)
    }
}

impl State {
    pub(super) fn inventory(&mut self, source: &str) {
        self.inventory.get_or_insert_with(|| source.into());
    }
    pub(super) fn guest(&mut self, id: &str, source: &str) {
        if let Ok(id) = id.parse::<u32>()
            && id >= 100
        {
            self.ids.insert(id);
            self.inventory(source);
        }
    }

    fn legacy(&mut self, row: &Finding, r: &mut Report) {
        let (l, v, p) = (row.label.as_str(), row.value.as_str(), row.path.as_str());
        match l {
            "管理地址" if p == ISSUE => {
                self.issue = port(v);
                self.issue_proxmox = true;
            }
            "PVE 版本" if p == MODULE => self.module = Some(v.to_owned()),
            "PVE 版本" if p == STATUS => self.package = Some(v.to_owned()),
            "QEMU 虚拟机" => {
                if let Some((_, list)) = v.split_once("VMID ") {
                    for id in list.split(['、', ',', ' ']) {
                        self.guest(id, p)
                    }
                }
            }
            _ if l.starts_with("QEMU ") && p.contains("/qemu-server/") => {
                let Some(id) = l.strip_prefix("QEMU ").filter(|s| s.parse::<u32>().is_ok()) else {
                    return;
                };
                self.guest(id, p);
                if let Some(name) = v.split(" · ").nth(1).filter(|s| {
                    re!(r"^[a-zA-Z0-9_.-]{1,128}$").is_match(s)
                        && !matches!(
                            *s,
                            "l26" | "l24" | "other" | "win11" | "win10" | "win8" | "win7" | "winxp"
                        )
                }) {
                    r.add("PVE", &format!("VMID {id} · 名称"), name, p);
                }
                if let Some(c) =
                    re!(r"(?i)\bSMBIOS UUID ([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b")
                        .captures(v)
                {
                    r.add("PVE", &format!("VMID {id} · SMBIOS UUID"), &c[1], p)
                }
            }
            _ if l.starts_with("网桥 ") && p == "/etc/network/interfaces" => {
                if let Some(bridge) = v.split(" · ").find_map(|s| s.strip_prefix("桥接 ")) {
                    r.add("PVE", &format!("当前{l} · bridge-ports"), bridge, p);
                }
            }
            _ if p.starts_with("/var/log/pve/tasks/index") && v.ends_with(" · 成功") => {
                if let Some(c) = re!(r"^(创建|删除)虚拟机 ([1-9][0-9]{2,8})$").captures(l)
                    && let Some(t) = legacy_timestamp(v)
                    && let Ok(id) = c[2].parse::<u32>()
                {
                    let history = self.events.entry(id).or_default();
                    if &c[1] == "创建" {
                        history.created.insert(t, p.into());
                    } else {
                        history.deleted.insert(t, p.into());
                    }
                }
            }
            _ => {}
        }
    }

    pub(super) fn complete(mut self, r: &mut Report, live: Option<(&dyn Source, &str)>) {
        let has_pve = self.issue_proxmox
            || self.inventory.is_some()
            || self.package.is_some()
            || self.module.is_some()
            || !self.events.is_empty()
            || !self.samples.is_empty()
            || !self.recent.is_empty()
            || r.out.iter().any(|f| {
                f.category == "PVE"
                    && (f.path.starts_with("/etc/pve/")
                        || f.path.starts_with("/var/log/pve/")
                        || f.path.starts_with("/var/lib/vz/"))
            });
        if !has_pve {
            return;
        }
        if let Some(port) = self.issue {
            both(
                r,
                "PVE 管理端口",
                format!("{port} · 登录横幅记录，未验证服务状态"),
                ISSUE,
            );
        }
        if let Some(pkg) = self.package {
            both(r, "pve-manager 版本", &pkg, STATUS);
            r.add("应用栈", "Proxmox VE", pkg, STATUS)
        } else if let Some(version) = self.module {
            both(r, "pve-manager 版本", &version, MODULE);
            r.add("应用栈", "Proxmox VE", version, MODULE)
        }
        if let Some(path) = self.inventory {
            let ids = self
                .ids
                .iter()
                .take(120)
                .map(u32::to_string)
                .collect::<Vec<_>>()
                .join("、");
            let ids = if ids.is_empty() {
                String::new()
            } else {
                format!(" · VMID {ids}")
            };
            both(
                r,
                "现存 QEMU 虚拟机",
                format!("{} 个{ids} · 可见配置与来宾索引去重", self.ids.len()),
                &path,
            );
        }
        let duplicate = r
            .out
            .iter()
            .filter(|f| {
                matches!(f.label.as_str(), "系统时区" | "首选 DNS")
                    || (f.category == "PVE" && f.label.contains("bridge-ports"))
            })
            .cloned()
            .collect::<Vec<_>>();
        for row in duplicate {
            both(r, &row.label, &row.value, &row.path);
        }
        let mut current = false;
        if let (Some(storage), Some((src, root))) = (self.storage, live)
            && within(&storage, root)
            && src.validate_path(&storage, true).is_ok()
            && let Ok(bytes) = src.capacity(&storage)
            && bytes != 0
        {
            both(
                r,
                "local 存储总容量",
                format!("{} · SFTP statvfs · {storage}", size(bytes)),
                &storage,
            );
            current = true;
        }
        for (path, bytes, at) in self.samples {
            let node = path.rsplit('/').nth(1).unwrap_or("");
            let label = if current {
                "local 历史存储总容量"
            } else {
                "local 存储总容量（历史采样）"
            };
            both(
                r,
                label,
                format!("{} · {node} · RRD total · {}", size(bytes), display(at)),
                &path,
            );
        }
        for (id, h) in self.events {
            let Some((&earliest, p)) = h.created.first_key_value() else {
                continue;
            };
            let Some((&latest, last)) = h.created.last_key_value() else {
                continue;
            };
            r.add(
                "PVE",
                &format!("VMID {id} · 最早成功创建"),
                format!("{} · 已读范围内 qmcreate 开始时间", display(earliest)),
                p,
            );
            r.add(
                "PVE",
                &format!("VMID {id} · 最近成功创建"),
                format!("{} · 已读范围内 qmcreate 开始时间", display(latest)),
                last,
            );
            if let Some((&deleted, dp)) = h.deleted.range(earliest..latest).next_back()
                && let Some((&rebuilt, _)) = h.created.range((deleted + 1)..).next()
            {
                r.add(
                    "PVE",
                    &format!("VMID {id} · 删除后重建"),
                    format!(
                        "{} 删除 → {} 重建 · 共 {} 次成功创建，VMID 可能复用",
                        display(deleted),
                        display(rebuilt),
                        h.created.len()
                    ),
                    dp,
                );
            }
            if let Some((&deleted, dp)) = h.deleted.last_key_value()
                && deleted > latest
            {
                r.add(
                    "PVE",
                    &format!("VMID {id} · 最近创建后有删除记录"),
                    format!("{} · 以当前配置核对", display(deleted)),
                    dp,
                );
            }
        }
        self.recent
            .sort_unstable_by_key(|(t, _, _)| std::cmp::Reverse(*t));
        for (at, value, path) in self.recent.into_iter().take(64) {
            r.add(
                "PVE",
                "任务时间线",
                format!("{} · {value}", display(at)),
                &path,
            )
        }
    }
}

/// Append derived PVE facts to a legacy snapshot in memory. Preserve the order
/// and exact values of all original rows. Repeated calls do not add duplicates.
pub fn enrich(s: &mut archive::Snapshot) {
    let mut state = State::default();
    let mut report = Report::default();
    for row in &s.findings {
        if row.category == "PVE" {
            state.legacy(row, &mut report)
        }
    }
    // Keep only the source facts needed for derived rows. Preserve the complete
    // snapshot separately so archive contents never count against live scan caps.
    report.out.extend(
        s.findings
            .iter()
            .filter(|f| matches!(f.label.as_str(), "系统时区" | "首选 DNS"))
            .cloned(),
    );
    state.complete(&mut report, None);
    let mut seen = s.findings.iter().cloned().collect::<HashSet<_>>();
    s.findings
        .extend(report.out.into_iter().filter(|v| seen.insert(v.clone())));
}
