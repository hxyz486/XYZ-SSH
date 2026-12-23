use super::*;
use chrono::DateTime;
use serde_json::Value;
use std::net::IpAddr;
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
    let c=re!(r"^(?:<\d{1,3}>)?(\d{4}-\d\d-\d\dT[0-9:Z.+-]{8,30}|[A-Z][a-z]{2}\s+\d{1,2} \d\d:\d\d:\d\d)\s+(?:[\w.-]+ )?sshd(?:-session)?(?:\[\d+\])?: (Accepted|Failed) [\w/-]+ for (?:invalid user )?([\w@.-]{1,96}) from ([a-fA-F0-9.:]{2,45})\b").captures(line)?;
    let addr = c[4].parse::<IpAddr>().ok()?.to_string();
    Some(Event {
        time: c[1].into(),
        account: c[3].into(),
        addr,
        success: &c[2] == "Accepted",
        unix: unix(&c[1]),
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
    if let Some(outcome) = select(&["result", "outcome", "status"]) {
        match outcome.to_ascii_lowercase().as_str() {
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
        "time",
        "at",
        "occurred_at",
        "created_at",
    ])?;
    let ts = unix(&time)?;
    let addr = select(&["remote_ip", "source_ip", "ip", "client_ip"])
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
    for (idx, line) in s.lines().enumerate() {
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
            count[usize::from(hit.success)] += 1;
            if events.len() < 8192 {
                events.push((idx + 1, hit));
            }
        }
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
    for (line, e) in events.iter().rev().take(100) {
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
