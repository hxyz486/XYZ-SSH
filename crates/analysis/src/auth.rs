//! Non-secret policy overview. Reuse the general algorithm inventory; never
//! match individual database rows to application code or store settings values.
use super::Report;
use std::collections::BTreeSet;

pub(super) fn policy_summary(report: &mut Report) {
    let methods = report
        .out
        .iter()
        .filter(|x| x.category == "算法" && x.value.starts_with("口令散列"))
        .filter_map(|x| match x.label.as_str() {
            "bcrypt" => Some("bcrypt"),
            "Argon2" => Some("Argon2"),
            "PHP password_hash" => Some("PHP 散列接口"),
            _ => None,
        })
        .collect::<BTreeSet<_>>();
    if methods.is_empty() {
        return;
    }
    let text = methods.into_iter().collect::<Vec<_>>().join("、");
    report.add("网站","口令存储概览",format!("{text} · 检测到散列接口。仅反映本次扫描范围，无法据此确认某个网站或账号的实际存储方式。"),"应用静态分析汇总");
}

pub(super) fn server_setting(service: &str, line: &str, report: &mut Report) {
    let Some((key, raw)) = line.split_once('=') else {
        return;
    };
    let raw = raw.trim().trim_matches(['\'', '"']).to_ascii_lowercase();
    let key = key.trim().to_ascii_lowercase();
    let declaration = match (service, key.as_str(), raw.as_str()) {
        ("PostgreSQL", "password_encryption", "scram-sha-256") => "PostgreSQL · SCRAM-SHA-256",
        ("PostgreSQL", "password_encryption", "md5") => "PostgreSQL · MD5",
        (
            "MySQL",
            "default_authentication_plugin" | "default-authentication-plugin",
            "caching_sha2_password",
        ) => "MySQL · caching_sha2_password",
        (
            "MySQL",
            "default_authentication_plugin" | "default-authentication-plugin",
            "mysql_native_password",
        ) => "MySQL · mysql_native_password",
        (
            "MySQL",
            "default_authentication_plugin" | "default-authentication-plugin",
            "sha256_password",
        ) => "MySQL · sha256_password",
        _ => return,
    };
    let note = format!("{declaration} · 服务端声明的默认策略，未核实是否生效或适用于已有账号。");
    for category in ["基础信息", "算法"] {
        report.add(category, "数据库认证策略", &note, "服务配置汇总");
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::host;

    #[test]
    fn summaries_never_reproduce_free_text_or_general_checksums() {
        let mut report = Report::default();
        report.add("算法", "MD5", "摘要 · 普通文件校验", "/example");
        report.finish();
        assert!(report.out.iter().all(|r| r.category != "网站"));
        report.add("算法", "bcrypt", "口令散列 · internal-marker", "/private");
        report.add("算法", "bcrypt", "口令散列 · 另一次出现", "/other");
        report.finish();
        let items = report
            .out
            .iter()
            .filter(|r| r.category == "网站")
            .collect::<Vec<_>>();
        assert_eq!(items.len(), 1);
        assert!(!items[0].value.contains("internal-marker"));
        assert!(!items[0].path.contains("/private"));
    }

    #[test]
    fn config_defaults_are_allowlisted_and_skip_client_settings() {
        let mut report = Report::default();
        host::inspect(
            "/etc/my.cnf",
            "[client]\ndefault_authentication_plugin=mysql_native_password\n[MYSQLD]\ndefault_authentication_plugin=caching_sha2_password\npassword=internal-marker",
            &mut report,
        );
        host::inspect(
            "/etc/postgresql/postgresql.conf",
            "password_encryption = 'scram-sha-256' # ignored\npassword_encryption='internal-marker'",
            &mut report,
        );
        assert_eq!(report.out.len(), 4);
        assert!(
            report
                .out
                .iter()
                .all(|r| !r.value.contains("internal-marker")
                    && !r.value.contains("mysql_native_password"))
        );
        assert!(report.out.iter().any(|r| r.value.contains("SCRAM-SHA-256")));
    }
}
