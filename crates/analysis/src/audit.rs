use super::*;
use chrono::DateTime;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::net::IpAddr;

// Keep the maximum multiplicity per line across files. Repeated identical
// records in one file still count separately. Never merge original findings.
#[derive(Default)]
struct Repetitions {
    file: usize,
    current: usize,
    maximum: usize,
}
#[derive(Default)]
pub(super) struct Totals {
    files: usize,
    raw: [usize; 2],
    distinct: [usize; 2],
    overflow: bool,
    seen: HashMap<[u8; 32], Repetitions>,
    accounts: HashSet<String>,
}
impl Totals {
    fn record(&mut self, line: &str, e: &Event) {
        let key = usize::from(e.success);
        self.raw[key] += 1;
        if self.overflow {
            return;
        }
        if self.seen.len() >= 65_536 {
            self.overflow = true;
            return;
        }
        if e.success && !self.accounts.contains(&e.account) {
            self.accounts.insert(e.account.clone());
        }
        let item = self
            .seen
            .entry(Sha256::digest(line.as_bytes()).into())
            .or_default();
        if item.file != self.files {
            item.file = self.files;
            item.current = 0;
        }
        item.current += 1;
        if item.current > item.maximum {
            item.maximum = item.current;
            self.distinct[key] += 1;
        }
    }
    pub(super) fn finish(self, r: &mut Report) {
        let total = self.raw[0] + self.raw[1];
        if total == 0 {
            return;
        }
        let mut value = format!(
            "{} 份日志 · 成功 {} 条 · 失败 {} 条",
            self.files, self.raw[1], self.raw[0]
        );
        if self.overflow {
            value.push_str(" · 超过跨文件核对上限，未计算重叠和账号去重数");
        } else {
            let overlap = total - self.distinct[0] - self.distinct[1];
            value.push_str(&format!(
                " · 成功账号去重 {} 项 · 跨文件相同行 {overlap} 条 · 同文件重复保留",
                self.accounts.len()
            ));
            if overlap > 0 {
                value.push_str(&format!(
                    " · 扣除重叠后成功 {} 条、失败 {} 条，仍需核实无年份日志",
                    self.distinct[1], self.distinct[0]
                ));
            }
        }
        r.trace("认证日志汇总", value, "/var/log");
    }
}
pub fn is_audit(p: &str) -> bool {
    re!(r"^/var/log/(?:auth\.log|secure)(?:[.-][0-9]{1,8})?(?:\.gz)?$").is_match(p)
        || matches!(
            leaf(p),
            "audit_json.log"
                | "audit.jsonl"
                | "auth.jsonl"
                | "login.jsonl"
                | "login.log"
                | "audit.log"
        )
}
struct Event {
    time: String,
    account: String,
    addr: String,
    success: bool,
    unix: Option<i64>,
}
fn unix(t: &str) -> Option<i64> {
    DateTime::parse_from_rfc3339(t).ok().map(|v| v.timestamp())
}
fn ssh(line: &str) -> Option<Event> {
    let c = re!(r"^(?:<\d{1,3}>)?(\d{4}-\d\d-\d\dT[0-9:Z.+-]{8,30}|[A-Z][a-z]{2}\s+\d{1,2} \d\d:\d\d:\d\d)\s+(?:[\w.-]+\s+)?sshd(?:-session)?(?:\[\d+\])?:\s+(Accepted|Failed) [\w/-]+ for (invalid user )?([\w@.+-]{1,96}) from (\S{2,45})(?:\s|$)").captures(line)?;
    let addr = c[5].parse::<IpAddr>().ok()?.to_string();
    let success = &c[2] == "Accepted";
    if success && c.get(3).is_some() {
        return None;
    }
    let time = &c[1];
    let unix = if time.as_bytes()[0].is_ascii_digit() {
        if let Some(timestamp) = unix(time) {
            Some(timestamp)
        } else {
            // Some syslog writers use local ISO timestamps without a zone.
            // Preserve those records but do not compare them as UTC times.
            chrono::NaiveDateTime::parse_from_str(time, "%Y-%m-%dT%H:%M:%S%.f").ok()?;
            None
        }
    } else {
        // Validate month/day, including Feb 29, without inferring a year or offset.
        chrono::NaiveDateTime::parse_from_str(&format!("2000 {time}"), "%Y %b %e %H:%M:%S").ok()?;
        None
    };
    Some(Event {
        time: time.into(),
        account: c[4].into(),
        addr,
        success,
        unix,
    })
}
fn json(line: &str) -> Option<Event> {
    let v: Value = serde_json::from_str(line).ok()?;
    let select = |names: &[&str]| {
        names.iter().find_map(|key| {
            v.get(*key).and_then(|x| match x {
                Value::String(s) if s.len() <= 128 => Some(s.clone()),
                Value::Number(n) => Some(n.to_string()),
                _ => None,
            })
        })
    };
    let action = select(&[
        "event_type",
        "event_name",
        "action",
        "operation",
        "event",
        "kind",
    ])?
    .to_ascii_lowercase()
    .replace([' ', '-', '.'], "_");
    let mut results = Vec::new();
    match action.as_str() {
        "login_success" | "sign_in_success" | "successful_login" | "user_login_success"
        | "登录成功" => results.push(true),
        "login_failed" | "login_failure" | "sign_in_failed" | "failed_login"
        | "user_login_failed" | "登录失败" => results.push(false),
        "login" | "user_login" | "signin" | "sign_in" | "登录" => {}
        _ => return None,
    }
    for field in ["result", "outcome", "status"] {
        let Some(outcome) = select(&[field]) else {
            continue;
        };
        match outcome.trim().to_ascii_lowercase().as_str() {
            "success" | "succeeded" | "成功" => results.push(true),
            "failure" | "failed" | "fail" | "失败" => results.push(false),
            _ => {}
        }
    }
    if let Some(flag) = v.get("success").and_then(Value::as_bool) {
        results.push(flag)
    }
    let success = *results.first()?;
    if results.iter().any(|b| *b != success) {
        return None;
    }
    let account = select(&[
        "username",
        "userName",
        "user_name",
        "account_name",
        "actor_name",
        "account_id",
        "user_id",
        "actor_id",
        "author_id",
    ])?;
    if !re!(r"^[\w@.+-]{1,96}$").is_match(&account) {
        return None;
    }
    let time = select(&[
        "timestamp",
        "event_time",
        "login_time",
        "loginTime",
        "time",
        "at",
        "occurred_at",
        "created_at",
    ])?;
    let ts = unix(&time)?;
    let addr = select(&[
        "remote_ip",
        "source_ip",
        "ip",
        "client_ip",
        "remoteIp",
        "sourceIp",
        "clientIp",
    ])
    .and_then(|s| s.parse::<IpAddr>().ok())
    .map(|a| a.to_string())
    .unwrap_or_default();
    Some(Event {
        time,
        account,
        addr,
        success,
        unix: Some(ts),
    })
}
pub fn inspect(p: &str, s: &str, r: &mut Report) {
    // Keep identical log records distinct by line. Only correlate explicit
    // timestamp offsets, never assign a guessed year to a syslog entry.
    let mut events = Vec::new();
    let mut count = [0usize; 2];
    let system = p.starts_with("/var/log/secure") || p.starts_with("/var/log/auth.log");
    let mut counted = false;
    let mut gaps = 0;
    for (idx, line) in s.lines().enumerate() {
        // Never splice partial tokens across a gap. Accept a complete record
        // following leading padding, keeping its original physical line number.
        let line = if line.contains('\0') {
            gaps += 1;
            let text = line.trim_matches('\0');
            if text.contains('\0') {
                continue;
            }
            text
        } else {
            line
        };
        if line.len() > 16384 {
            continue;
        }
        let l = line.trim();
        if l.contains("sshd")
            && let Some(c) = re!(
                r"\bsshd(?:\[[0-9]+\])?: Server listening on [a-fA-F0-9:.]+ port ([0-9]{1,5})\.?$"
            )
            .captures(l)
            && let Ok(port) = c[1].parse::<u16>()
            && port != 0
        {
            r.add(
                "基础信息",
                "SSH 历史监听端口",
                format!("{port} · 第 {} 行", idx + 1),
                p,
            );
        }
        let hit = if l.starts_with('{') { json(l) } else { ssh(l) };
        if let Some(hit) = hit {
            if system {
                if !counted {
                    r.logins.files += 1;
                    counted = true;
                }
                r.logins.record(l, &hit);
            }
            count[usize::from(hit.success)] += 1;
            if events.len() < 8192 {
                events.push((idx + 1, hit));
            }
        }
    }
    if gaps > 0 {
        r.add(
            "基础信息",
            "日志空字节",
            format!("{gaps} 行含空字节 · 仅解析完整记录，未拼接中断内容"),
            p,
        );
    }
    if events.is_empty() {
        return;
    }
    r.add(
        "基础信息",
        "可辨认登录事件",
        format!("成功 {} 次 · 失败 {} 次 · 已读取范围", count[1], count[0]),
        p,
    );
    let distinct = events
        .iter()
        .filter(|(_, e)| e.success)
        .map(|(_, e)| e.account.as_str())
        .collect::<HashSet<_>>()
        .len();
    let total = count[0] + count[1];
    r.add(
        "基础信息",
        "登录账号统计",
        format!(
            "成功事件中的账号标识去重 {distinct} 项 · 已核对 {}/{total} 条事件 · 仅限本文件",
            events.len()
        ),
        p,
    );
    events.sort_by_key(|(line, e)| (e.unix, *line));
    let mut series: HashMap<(&str, &str), VecDeque<i64>> = HashMap::new();
    let mut seen = HashSet::new();
    for (line, e) in &events {
        if e.addr.is_empty() {
            continue;
        }
        let Some(t) = e.unix else { continue };
        let key = (e.account.as_str(), e.addr.as_str());
        let prior = series.entry(key).or_default();
        while prior.front().is_some_and(|first| t - *first > 300) {
            prior.pop_front();
        }
        if !e.success {
            prior.push_back(t);
            if prior.len() == 3 && seen.insert(key) {
                r.add(
                    "登录记录",
                    "五分钟内重复失败",
                    format!("{} · {} · {} · 第 {line} 行", e.time, e.account, e.addr),
                    p,
                )
            }
        } else {
            if prior.len() >= 3 {
                r.add(
                    "登录记录",
                    "连续失败后登录成功",
                    format!(
                        "{} · {} · {} · 五分钟内 {} 次失败 · 第 {line} 行",
                        e.time,
                        e.account,
                        e.addr,
                        prior.len()
                    ),
                    p,
                )
            }
            prior.clear();
        }
    }
    if events.len() > 300 {
        r.add(
            "基础信息",
            "登录明细范围",
            "单个文件最多展示 300 条明细，统计包含已解析范围内的其余事件。",
            p,
        );
    }
    for (line, e) in events.iter().rev().take(300) {
        let h = if e.addr.is_empty() {
            "未记录来源 IP"
        } else {
            &e.addr
        };
        r.add(
            "登录记录",
            if e.success {
                "登录成功"
            } else {
                "登录失败"
            },
            format!("{} · {} · {h} · 第 {line} 行", e.time, e.account),
            p,
        );
    }
}
