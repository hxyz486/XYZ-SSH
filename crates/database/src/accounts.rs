//! Data-quality totals for ordinary, already projected business snapshots.
//! No additional file reads, database queries, individual names or privilege lists.
use crate::{Database, privacy};
use std::collections::{BTreeMap, HashSet};

const MAX_ROWS: usize = 5_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AccountKind {
    Website,
    Database,
}

impl AccountKind {
    pub fn caption(self) -> &'static str {
        match self {
            Self::Website => "业务账号统计",
            Self::Database => "数据库角色统计",
        }
    }
}

pub struct AccountSummary {
    pub kind: AccountKind,
    pub field: String,
    pub count: usize,
    pub checked: usize,
    pub total: usize,
    pub missing: usize,
    pub repeated: usize,
}

impl AccountSummary {
    pub fn description(&self) -> String {
        format!(
            "字段 {} · 已核对 {} / {} 行 · 去重 {} 项 · 重复 {} 行 · 空白或不可用 {} 行",
            self.field, self.checked, self.total, self.count, self.repeated, self.missing
        )
    }
}

fn identify(table: &str, columns: &[String]) -> Option<(AccountKind, usize)> {
    let names = columns
        .iter()
        .map(|c| privacy::normalized(c))
        .collect::<Vec<_>>();
    let exact = |aliases: &[&str]| {
        aliases
            .iter()
            .find_map(|a| names.iter().position(|x| x == a))
    };
    if let Some(field) = exact(&["rolname"])
        .filter(|_| exact(&["rolcanlogin", "rolinherit"]).is_some())
        .or_else(|| {
            exact(&["grantee"]).filter(|_| exact(&["privilege_type", "is_grantable"]).is_some())
        })
    {
        return Some((AccountKind::Database, field));
    }
    let explicit = exact(&["user_login", "login_name", "登录名", "登录账号"]);
    let label = privacy::normalized(table);
    let candidate = label.split('_').any(|part| {
        matches!(
            part,
            "user"
                | "users"
                | "member"
                | "members"
                | "account"
                | "accounts"
                | "会员"
                | "用户"
                | "账号"
        )
    });
    let activity = label.split('_').any(|part| {
        matches!(
            part,
            "order" | "orders" | "events" | "logs" | "history" | "withdraw" | "payments"
        )
    });
    if activity
        || !(candidate
            || explicit.is_some() && exact(&["role", "account_status", "角色"]).is_some())
    {
        return None;
    }
    let field = explicit.or_else(|| {
        exact(&[
            "username",
            "user_name",
            "account",
            "account_name",
            "login",
            "用户名",
            "账号",
        ])
    })?;
    Some((AccountKind::Website, field))
}

impl Database {
    pub fn account_tables(&self) -> BTreeMap<String, AccountKind> {
        self.tables
            .iter()
            .filter_map(|(name, table)| {
                identify(name, &table.columns).map(|(kind, _)| (name.clone(), kind))
            })
            .collect()
    }
    pub fn account_summary(&self, table_name: &str) -> Option<AccountSummary> {
        let table = self.tables.get(table_name)?;
        let (kind, field) = identify(table_name, &table.columns)?;
        let total = table.len();
        let checked = total.min(MAX_ROWS);
        let mut values = HashSet::new();
        let mut missing = 0;
        for i in 0..checked {
            let value = table.row(i).nth(field).flatten().unwrap_or_default().trim();
            if value.is_empty()
                || value.len() > 256
                || matches!(value, "NULL" | "已遮蔽" | "已过滤" | "[已遮蔽]")
            {
                missing += 1;
            } else {
                values.insert(value);
            }
        }
        let count = values.len();
        Some(AccountSummary {
            kind,
            field: table.columns[field].clone(),
            count,
            checked,
            total,
            missing,
            repeated: checked - missing - count,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn summarize_only_projected_fields_without_identities() {
        let db=Database::open("users.csv",b"username,region,password\nfixtureA,E,marker\nfixtureA,E,marker\nfixtureB,W,marker\n,E,marker\n".to_vec()).unwrap();
        let s = db.account_summary("users").unwrap();
        assert_eq!(s.kind, AccountKind::Website);
        assert_eq!((s.count, s.repeated, s.missing, s.checked), (2, 1, 1, 4));
        assert!(!s.description().contains("fixture"));
        assert!(!s.description().contains("marker"));
        assert_eq!(db.tables()[0].columns, ["username", "region"]);
    }
    #[test]
    fn keep_database_role_exports_distinct_from_activity_tables() {
        let db = Database::open(
            "roles.csv",
            b"rolname,rolinherit\nteam,t\nteam,t\nviewers,f\n".to_vec(),
        )
        .unwrap();
        assert_eq!(
            db.account_tables().get("roles"),
            Some(&AccountKind::Database)
        );
        assert_eq!(db.account_summary("roles").unwrap().count, 2);
        let orders = Database::open(
            "user_orders.csv",
            b"username,product\nfixture,shirt\n".to_vec(),
        )
        .unwrap();
        assert!(orders.account_tables().is_empty());
    }
    #[test]
    fn sample_limit_is_visible_and_never_claims_a_full_count() {
        let input = format!("username,region\n{}", "same,E\n".repeat(MAX_ROWS + 1));
        let db = Database::open("members.csv", input.into_bytes()).unwrap();
        let s = db.account_summary("members").unwrap();
        assert_eq!((s.count, s.checked, s.total), (1, MAX_ROWS, MAX_ROWS + 1));
    }
}
