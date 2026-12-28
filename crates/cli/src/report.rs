//! Projections over verified desktop findings. Preserve the original record for
//! citation even when an older report has no recognized structured fields.
use crate::request::Request;
use serde_json::{Value, json};
use std::{collections::BTreeMap, path::Path};
use xyz_analysis::{Finding, archive::Snapshot};

fn number(part: &str, prefix: &str, suffix: &str) -> Option<u64> {
    part.strip_prefix(prefix)?
        .strip_suffix(suffix)?
        .parse()
        .ok()
}

// Existing desktop archives store display strings. Decode known fields only,
// without substituting the (possibly truncated) detail count for a missing total.
fn auth(value: &str) -> Option<Value> {
    let mut parts = value.split(" · ");
    let logs = number(parts.next()?, "", " 份日志")?;
    let success = number(parts.next()?, "成功 ", " 条")?;
    let failure = number(parts.next()?, "失败 ", " 条")?;
    let unique = parts.next().and_then(|s| number(s, "成功账号去重 ", " 项"));
    let overlap = parts.next().and_then(|s| number(s, "跨文件相同行 ", " 条"));
    let dedup = if overlap == Some(0) {
        Some((success, failure))
    } else {
        parts.find_map(|s| {
            let (ok, fail) = s.split_once('、')?;
            let (fail, _) = fail.split_once('，')?;
            Some((
                number(ok, "扣除重叠后成功 ", " 条")?,
                number(fail, "失败 ", " 条")?,
            ))
        })
    };
    Some(
        json!({"logs":logs,"success":success,"failure":failure,"unique_success_accounts":unique,
        "cross_file_overlap":overlap,"success_without_overlap":dedup.map(|v|v.0),"failure_without_overlap":dedup.map(|v|v.1)}),
    )
}

fn wtmp(value: &str) -> Option<Value> {
    let mut parts = value.split(" · ");
    let logins = number(parts.next()?, "登录 ", " 条")?;
    let boots = number(parts.next()?, "开机 ", " 条")?;
    Some(json!({"logins":logins,"boots":boots}))
}

pub fn summary(s: &Snapshot, dir: Option<&Path>) -> Value {
    let field = |name: &str| {
        s.findings
            .iter()
            .find(|f| f.category == "基础信息" && f.label == name)
            .map(|f| f.value.as_str())
    };
    let mut categories = BTreeMap::new();
    let mut scope = Vec::new();
    for f in &s.findings {
        *categories.entry(&f.category).or_insert(0usize) += 1;
        if f.category == "基础信息"
            && matches!(
                f.label.as_str(),
                "镜像读取范围"
                    | "登录明细范围"
                    | "认证日志范围"
                    | "采集记录"
                    | "已达到分析上限"
                    | "分析已停止"
                    | "分析范围无效"
            )
        {
            scope.push(f);
        }
    }
    json!({
        "name":s.name, "host":s.host,"port":s.port,"timestamp":s.timestamp,"root":s.root,
        "archive":dir,"os":field("操作系统"),"hostname":field("主机名"),"volume":field("系统卷"),
        "auth":field("认证日志汇总").and_then(auth),
        "wtmp":field("wtmp 历史统计").and_then(wtmp),
        "findings":s.findings.len(),"categories":categories,"scope":scope
    })
}

fn event(f: &Finding) -> Option<Value> {
    if f.category != "登录记录" {
        return None;
    }
    let kind = match f.label.as_str() {
        "登录成功" => "success",
        "登录失败" => "failure",
        "wtmp 登录记录" => "wtmp",
        _ => return None,
    };
    let parts = f.value.split(" · ").collect::<Vec<_>>();
    let [time, account, source, position] = parts.as_slice() else {
        return None;
    };
    let ip = match *source {
        "未记录来源 IP" => None,
        other => Some(other.parse::<std::net::IpAddr>().ok()?),
    };
    let (line, record) = if kind == "wtmp" {
        (None, Some(number(position, "第 ", " 条")?))
    } else {
        (Some(number(position, "第 ", " 行")?), None)
    };
    Some(json!({"kind":kind,"time":time,"account":account,"ip":ip,"line":line,"record":record}))
}

fn matches(f: &Finding, req: &Request) -> bool {
    req.category.as_ref().is_none_or(|s| s == &f.category)
        && req.label.as_ref().is_none_or(|s| s == &f.label)
        && req
            .event
            .as_ref()
            .is_none_or(|e| f.category == "登录记录" && f.label == e.label())
        && req
            .source
            .as_ref()
            .is_none_or(|s| f.path.to_lowercase().contains(s))
        && req.contains.as_ref().is_none_or(|s| {
            [&f.category, &f.label, &f.value, &f.path]
                .iter()
                .any(|v| v.to_lowercase().contains(s))
        })
}

pub fn query(systems: &[(Option<std::path::PathBuf>, Snapshot)], req: &Request) -> Value {
    let mut total = 0;
    let mut items = Vec::new();
    for (dir, s) in systems {
        if req.system.as_ref().is_some_and(|name| name != &s.name) {
            continue;
        }
        for (index, f) in s.findings.iter().enumerate() {
            if !matches(f, req) {
                continue;
            }
            if total >= req.offset && items.len() < req.limit {
                items.push(json!({"system":s.name,"archive":dir,"host":s.host,"row":index+1,
                    "category":f.category,"label":f.label,"value":f.value,"path":f.path,"event":event(f)}));
            }
            total += 1;
        }
    }
    page(items, total, req)
}

pub fn page(items: Vec<Value>, total: usize, req: &Request) -> Value {
    let end = req.offset + items.len();
    let next = (!items.is_empty() && end < total).then_some(end);
    json!({"page":{"offset":req.offset,"limit":req.limit,"returned":items.len(),"total":total,"next_offset":next},
        "items":items})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn statistics_preserve_missing_counts_and_overlap() {
        let a=auth("3 份日志 · 成功 21 条 · 失败 2 条 · 成功账号去重 4 项 · 跨文件相同行 5 条 · 同文件重复保留 · 扣除重叠后成功 17 条、失败 1 条，仍需核实无年份日志").unwrap();
        assert_eq!(a["cross_file_overlap"], 5);
        assert_eq!(a["success_without_overlap"], 17);
        assert_eq!(a["failure_without_overlap"], 1);
        assert_eq!(a["unique_success_accounts"], 4);
        let a =
            auth("2 份日志 · 成功 5 条 · 失败 0 条 · 超过跨文件核对上限，未计算重叠和账号去重数")
                .unwrap();
        assert_eq!(a["failure"], 0);
        assert!(a["unique_success_accounts"].is_null());
        assert!(a["success_without_overlap"].is_null());
        assert!(auth("早期版本 无计数").is_none());
        assert!(wtmp("无数据").is_none());
    }

    #[test]
    fn structured_events_do_not_guess_years_or_sources() {
        let mut f = Finding {
            category: "登录记录".into(),
            label: "登录成功".into(),
            value: "Mar  3 01:02:03 · test · 2001:db8::1 · 第 12 行".into(),
            path: "/var/log/secure".into(),
        };
        let a = event(&f).unwrap();
        assert_eq!(a["time"], "Mar  3 01:02:03");
        assert_eq!(a["line"], 12);
        assert!(a["record"].is_null());
        f.label = "wtmp 登录记录".into();
        assert!(event(&f).is_none());
        f.value = "2026-01-01 10:00:00 +08:00 · test · 未记录来源 IP · 第 3 条".into();
        let b = event(&f).unwrap();
        assert_eq!(b["record"], 3);
        assert!(b["ip"].is_null());
    }
}
