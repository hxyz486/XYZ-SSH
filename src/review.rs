//! Additional, bounded business review of file pairs from the current scan.
//! Never follow a path provided by database contents or by a saved report.
use std::{
    collections::{BTreeMap, HashSet},
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};
use xyz_analysis::{Finding, Source};
use xyz_database::{SnapshotBuilder, business_summary, is_business_table};
const MAX_SCHEMA: usize = 128 * 1024;
const MAX_DATA: usize = 96 * 1024 * 1024;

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

fn priority(path: &str) -> u8 {
    let n = path.rsplit('/').next().unwrap_or("").to_lowercase();
    if [
        "withdra", "cashout", "cash_out", "tixian", "提现", "审核", "review", "audit", "approval",
    ]
    .iter()
    .any(|v| n.contains(v))
    {
        0
    } else if [
        "member", "user", "customer", "client", "profile", "person", "realname",
    ]
    .iter()
    .any(|v| n.contains(v))
    {
        1
    } else {
        2
    }
}

pub fn add_business(source: &dyn Source, rows: &mut Vec<Finding>, root: &str, stop: &AtomicBool) {
    let mut seen = HashSet::new();
    let mut paths: Vec<_> = rows
        .iter()
        .filter(|f| f.category == "数据库" && f.label == "InnoDB 表空间")
        .map(|f| f.path.as_str())
        .filter(|p| {
            p.starts_with('/')
                && !p.contains('\\')
                && !p.chars().any(char::is_control)
                && !p.split('/').any(|c| c == ".." || c == ".")
                && (*p == root
                    || p.strip_prefix(root.trim_end_matches('/'))
                        .is_some_and(|rest| rest.starts_with('/')))
                && p.rsplit('/').next().is_some_and(|name| {
                    name.rsplit_once('.').is_some_and(|(t, e)| {
                        e.eq_ignore_ascii_case("ibd")
                            && !t.starts_with(['#', '.'])
                            && SnapshotBuilder::allows_table(t)
                    })
                })
                && seen.insert(*p)
        })
        .map(str::to_owned)
        .collect();
    if paths.is_empty() || stop.load(Ordering::Relaxed) {
        return;
    }
    paths.sort_by_key(|p| priority(p));
    let start = Instant::now();
    let halted = || stop.load(Ordering::Relaxed) || start.elapsed() > Duration::from_secs(100);
    let mut folders = BTreeMap::new();
    let (mut remaining, mut checked, mut attempts, mut matched, mut skipped) =
        (MAX_DATA, 0, 0, 0, 0);
    let mut count = 0;
    for path in &paths {
        if halted() || checked >= 128 || attempts >= 8 || remaining == 0 {
            break;
        }
        let Some((dir, file)) = path.rsplit_once('/') else {
            continue;
        };
        let dir = if dir.is_empty() { "/" } else { dir };
        if !folders.contains_key(dir) && folders.len() >= 12 {
            break;
        }
        count += 1;
        let directory = folders.entry(dir).or_insert_with(|| {
            source.list(dir).map(|entries| {
                entries
                    .into_iter()
                    .filter(|e| !e.dir)
                    .map(|e| (e.name, e.size))
                    .collect::<BTreeMap<_, _>>()
            })
        });
        let Ok(files) = directory else {
            skipped += 1;
            continue;
        };
        let Some((table, _)) = file.rsplit_once('.') else {
            continue;
        };
        let Some((schema, &size)) = ["frm", "FRM"]
            .iter()
            .find_map(|ext| files.get_key_value(&format!("{table}.{ext}")))
        else {
            skipped += 1;
            continue;
        };
        if size == 0 || size > MAX_SCHEMA as u64 || halted() {
            skipped += 1;
            continue;
        }
        let frm_path = format!("{}/{}", dir.trim_end_matches('/'), schema);
        let Ok(frm) = source.read(&frm_path, size as usize + 1) else {
            skipped += 1;
            continue;
        };
        if frm.len() as u64 != size {
            skipped += 1;
            continue;
        }
        checked += 1;
        if !is_business_table(path, &frm) {
            continue;
        }
        let Some(&bytes) = files.get(file) else {
            skipped += 1;
            continue;
        };
        if bytes == 0 || bytes > remaining as u64 || halted() {
            skipped += 1;
            continue;
        }
        let n = bytes as usize;
        remaining -= n;
        attempts += 1;
        let result = source.read(path, n + 1).and_then(|data| {
            if data.len() != n {
                return Err("表文件长度发生变化，未计算".into());
            }
            if halted() {
                return Err("已停止或超时".into());
            }
            business_summary(path, data, frm)
        });
        let lines = match result {
            Ok(lines) => {
                matched += 1;
                lines
            }
            Err(_) => {
                skipped += 1;
                vec!["文件读取失败或记录布局不完整，未计算。请核对同名 FRM 和 IBD 快照。".into()]
            }
        };
        for value in lines {
            rows.push(Finding {
                category: "基础信息".into(),
                label: "业务核对".into(),
                value,
                path: path.clone(),
            })
        }
    }
    if !stop.load(Ordering::Relaxed) {
        let value = format!(
            "{} 个表空间 · 已检查 {checked} 份表结构 · 已汇总 {matched} 张业务表 · 缺少配套文件、读取失败或超限 {} 项 · 仅统计可验证的审核与提现业务",
            paths.len(),
            skipped + paths.len() - count
        );
        rows.push(Finding {
            category: "基础信息".into(),
            label: "业务核对范围".into(),
            value,
            path: root.to_owned(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    struct NoReads;
    impl Source for NoReads {
        fn list(&self, _: &str) -> Result<Vec<xyz_analysis::Entry>, String> {
            panic!("unexpected listing")
        }
        fn read(&self, _: &str, _: usize) -> Result<Vec<u8>, String> {
            panic!("unexpected read")
        }
    }
    fn row(path: &str) -> Finding {
        Finding {
            category: "数据库".into(),
            label: "InnoDB 表空间".into(),
            value: String::new(),
            path: path.to_owned(),
        }
    }
    #[test]
    fn obeys_scope_and_cancellation() {
        let mut rows = vec![
            row("/db-old/money.ibd"),
            row("/db/../test.ibd"),
            row("/db/demo.csv"),
            row("/db/credentials.ibd"),
        ];
        add_business(&NoReads, &mut rows, "/db", &AtomicBool::new(false));
        rows.push(row("/db/review.ibd"));
        add_business(&NoReads, &mut rows, "/db", &AtomicBool::new(true));
        assert_eq!(rows.len(), 5)
    }
    #[test]
    fn facts_precede_logs() {
        assert!(rank("VMID 123 · 最早成功创建") < rank("任务时间线"));
        assert!(rank("现存 QEMU 虚拟机") < rank("虚拟机配置"));
        assert!(priority("/d/new_withdraw.ibd") < priority("/d/zz.ibd"));
    }
    #[test]
    fn no_data_without_verified_schema() {
        struct Invalid;
        impl Source for Invalid {
            fn list(&self, _: &str) -> Result<Vec<xyz_analysis::Entry>, String> {
                Ok(["abc.ibd", "abc.frm"]
                    .iter()
                    .map(|p| xyz_analysis::Entry {
                        name: p.to_string(),
                        dir: false,
                        size: 64,
                    })
                    .collect())
            }
            fn read(&self, p: &str, _: usize) -> Result<Vec<u8>, String> {
                assert_eq!(p, "/db/abc.frm");
                Ok(vec![0; 64])
            }
        }
        let mut rows = vec![row("/db/abc.ibd")];
        add_business(&Invalid, &mut rows, "/db", &AtomicBool::new(false));
        assert_eq!(rows.len(), 2);
        assert!(rows[1].value.contains("已汇总 0 张"))
    }
}
