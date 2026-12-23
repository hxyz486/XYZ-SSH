//! One explicit, user-supplied business table per connection. No connection
//! discovery, credential discovery, interactive SQL, or user-defined queries.
#![forbid(unsafe_code)]

#[cfg(test)]
mod tests;

use futures_util::TryStreamExt;
use smallvec::SmallVec;
use sqlx::{
    ConnectOptions, Connection, MySql, Postgres, QueryBuilder, Row,
    mysql::{MySqlConnectOptions, MySqlSslMode},
    postgres::{PgConnectOptions, PgSslMode},
};
use std::{net::IpAddr, time::Duration};
use tokio::time::timeout;
use xyz_database::{Database, SnapshotBuilder};

const ROWS: usize = 20_000;
const DATA_BYTES: usize = 16 * 1024 * 1024;
const COLUMNS: usize = 96;
const CONNECT: Duration = Duration::from_secs(6);
const TOTAL: Duration = Duration::from_secs(20);
const TABLE_ERROR: &str = "未找到可读取的业务表。请核对库名、模式、表名和读取权限。";
const QUERY_ERROR: &str = "只读查询失败。请检查表结构、字段权限和数据库版本。";
const CONNECT_ERROR: &str =
    "数据库连接失败。请核对地址、端口、账号和数据库名。远程地址需要有效的 TLS 证书。";
const TIMEOUT: &str = "数据库连接或读取超时，已断开连接。";
type Result<T> = std::result::Result<T, String>;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Engine {
    Postgres,
    MySql,
}

/// A borrowed request, intentionally without Debug or serialization.
pub struct Request<'a> {
    pub engine: Engine,
    pub host: &'a str,
    pub port: u16,
    pub database: &'a str,
    pub schema: &'a str,
    pub username: &'a str,
    pub password: &'a str,
    pub table: &'a str,
}

/// Must be called from a worker thread outside any existing Tokio runtime.
/// No connection pool or persistent cache, including on failure or timeout.
pub fn snapshot(request: Request<'_>) -> Result<Database> {
    let target = request.validate()?;
    if tokio::runtime::Handle::try_current().is_ok() {
        return Err("请从独立后台线程读取数据库。".into());
    }
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|_| "无法初始化数据库连接。")?;
    let result = runtime.block_on(async {
        timeout(TOTAL, async {
            match request.engine {
                Engine::Postgres => postgres(&request, &target).await,
                Engine::MySql => mysql(&request, &target).await,
            }
        })
        .await
    });
    // DNS resolution may use a blocking system thread independent of the TCP timeout.
    runtime.shutdown_timeout(Duration::from_millis(100));
    result.map_err(|_| TIMEOUT)?
}

struct Target<'a> {
    host: &'a str,
    local: bool,
    schema: &'a str,
    table: &'a str,
}

// SQL parameters cannot stand in for identifiers. Restrict each component,
// quote it with the driver-specific delimiter and bind all metadata values.
fn identifier(name: &str, engine: Engine) -> bool {
    let length_ok = match engine {
        Engine::Postgres => name.len() <= 63,
        Engine::MySql => name.chars().count() <= 64,
    };
    !name.is_empty()
        && length_ok
        && name
            .chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '_' | '-'))
}

fn application(name: &str, engine: Engine) -> bool {
    let lower = name.to_ascii_lowercase();
    identifier(name, engine)
        && !lower.starts_with("pg_")
        && !matches!(
            lower.as_str(),
            "postgres"
                | "template0"
                | "template1"
                | "mysql"
                | "sys"
                | "system"
                | "information_schema"
                | "performance_schema"
                | "rdsadmin"
                | "auth"
                | "authentication"
                | "admin"
                | "adminer"
                | "authn"
                | "authz"
        )
}

impl Request<'_> {
    fn validate(&self) -> Result<Target<'_>> {
        let host = if self.host.eq_ignore_ascii_case("localhost") {
            "127.0.0.1"
        } else {
            self.host
        };
        let local = if let Ok(ip) = host.parse::<IpAddr>() {
            if ip.is_unspecified() || ip.is_multicast() {
                return Err("请指定一个有效的数据库主机地址。".into());
            }
            ip.is_loopback()
        } else {
            if host.len() > 253
                || !host.split('.').all(|v| {
                    (1..=63).contains(&v.len())
                        && !v.starts_with('-')
                        && !v.ends_with('-')
                        && v.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
                })
            {
                return Err("请输入主机名或 IP 地址，不含协议、路径或端口。".into());
            }
            false
        };
        if self.port == 0
            || self.username.trim().is_empty()
            || self.username.len() > 128
            || self.username.chars().any(char::is_control)
            || self.password.is_empty()
            || self.password.len() > 4096
            || self.password.contains('\0')
        {
            return Err("请填写端口和本次查询的数据库用户名与密码。".into());
        }
        let schema = match self.engine {
            Engine::Postgres if self.schema.is_empty() => "public",
            Engine::Postgres => self.schema,
            Engine::MySql if self.schema.is_empty() || self.schema == self.database => {
                self.database
            }
            Engine::MySql => return Err("MySQL 仅支持当前数据库，模式请留空。".into()),
        };
        if ![self.database, schema, self.table]
            .iter()
            .all(|v| application(v, self.engine))
            || !SnapshotBuilder::allows_table(self.table)
            || self.table.to_ascii_lowercase().split(['_', '-']).any(|v| {
                matches!(
                    v,
                    "auth"
                        | "authn"
                        | "authz"
                        | "admin"
                        | "admins"
                        | "account"
                        | "accounts"
                        | "authentication"
                        | "grants"
                        | "vault"
                        | "oauth"
                        | "otp"
                        | "mfa"
                )
            })
        {
            return Err("请分别填写业务库、模式和单张业务表的名称。仅支持文字、数字、下划线和短横线，不能读取系统或认证表。".into());
        }
        Ok(Target {
            host,
            local,
            schema,
            table: self.table,
        })
    }
}

// Metadata lookup is restricted to the requested ordinary table and built-in
// scalar types. Skip views, generated columns, JSON documents and binary blobs.
const PG_FIELDS: &str = "
    SELECT a.attname::pg_catalog.text,
        CASE WHEN lower(a.attname::pg_catalog.text) IN
          ('status','state','result','review_status','audit_status','withdraw_status','withdrawal_status',
           'payout_status','payment_status','transfer_status','money_pay','amount','actual_amount','net_amount')
        THEN left(pg_catalog.col_description(t.oid,a.attnum::integer),1025) ELSE NULL END
    FROM pg_catalog.pg_attribute AS a
    JOIN pg_catalog.pg_class AS t ON t.oid = a.attrelid
    JOIN pg_catalog.pg_namespace AS n ON n.oid = t.relnamespace
    WHERE n.nspname = $1 AND t.relname = $2 AND t.relkind = 'r'
      AND t.relpersistence <> 't' AND NOT a.attisdropped
      AND a.attgenerated = '' AND a.attnum > 0
      AND a.atttypid IN (16,20,21,23,25,26,700,701,1042,1043,1082,1083,1114,1184,1266,1700,2950)
    ORDER BY a.attnum LIMIT 513";
const MY_FIELDS: &str = "
    SELECT c.COLUMN_NAME,
        CASE WHEN LOWER(c.COLUMN_NAME) IN
          ('status','state','result','review_status','audit_status','withdraw_status','withdrawal_status',
           'payout_status','payment_status','transfer_status','money_pay','amount','actual_amount','net_amount')
        THEN LEFT(c.COLUMN_COMMENT,1025) ELSE NULL END
    FROM information_schema.COLUMNS AS c
    JOIN information_schema.TABLES AS t
      ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
    WHERE c.TABLE_SCHEMA = ? AND c.TABLE_NAME = ?
      AND t.TABLE_TYPE = 'BASE TABLE' AND t.ENGINE IN ('InnoDB','MyISAM')
      AND c.EXTRA NOT LIKE '%STORED GENERATED%' AND c.EXTRA NOT LIKE '%VIRTUAL GENERATED%'
      AND c.DATA_TYPE IN ('tinyint','smallint','mediumint','int','bigint','decimal','float',
          'double','char','varchar','tinytext','text','mediumtext','longtext','date','time',
          'datetime','timestamp','year','enum','set')
    ORDER BY c.ORDINAL_POSITION LIMIT 513";

struct Preview {
    builder: SnapshotBuilder,
    count: usize,
    size: usize,
    truncated: bool,
}

impl Preview {
    fn annotated(
        engine: Engine,
        table: &str,
        fields: Vec<(String, Option<String>)>,
    ) -> Result<Self> {
        let mut preview = Self::new(
            engine,
            table,
            fields.iter().map(|(n, _)| n.clone()).collect(),
        )?;
        for (column, comment) in fields {
            if let Some(comment) = comment {
                preview.builder.annotate(&column, &comment);
            }
        }
        Ok(preview)
    }

    fn new(engine: Engine, table: &str, columns: Vec<String>) -> Result<Self> {
        if columns.is_empty() || columns.len() > 512 {
            return Err(TABLE_ERROR.into());
        }
        let allowed: SmallVec<[_; 16]> = columns
            .into_iter()
            .filter(|v| identifier(v, engine))
            .collect();
        if allowed.is_empty() {
            return Err(TABLE_ERROR.into());
        }
        let builder = SnapshotBuilder::new(table, &allowed)?;
        if builder.columns().len() > COLUMNS {
            return Err("可读字段超过 96 列，请选择较窄的表或改用离线快照。".into());
        }
        Ok(Self {
            builder,
            count: 0,
            size: 0,
            truncated: false,
        })
    }

    fn select<DB: sqlx::Database>(&self, engine: Engine, target: &Target<'_>) -> QueryBuilder<DB> {
        let mut query = QueryBuilder::<DB>::new("SELECT ");
        let quote = match engine {
            Engine::Postgres => '"',
            Engine::MySql => '\x60',
        };
        for (i, col) in self.builder.columns().iter().enumerate() {
            if i != 0 {
                query.push(", ");
            }
            let value = match engine {
                Engine::Postgres => format!("{quote}{col}{quote}::pg_catalog.text"),
                Engine::MySql => format!("CAST({quote}{col}{quote} AS CHAR CHARACTER SET utf8mb4)"),
            };
            query
                .push("CASE WHEN OCTET_LENGTH(")
                .push(&value)
                .push(") > 65536 THEN '长文本 · 超出 64 KiB 显示限制' ELSE ")
                .push(value)
                .push(" END AS ")
                .push(quote)
                .push(col)
                .push(quote);
        }
        query.push(if engine == Engine::Postgres {
            " FROM ONLY "
        } else {
            " FROM "
        });
        query
            .push(quote)
            .push(target.schema)
            .push(quote)
            .push(".")
            .push(quote)
            .push(target.table)
            .push(quote)
            .push(" LIMIT ")
            .push(ROWS + 1);
        query
    }

    fn add(&mut self, row: Vec<Option<String>>) -> Result<bool> {
        let bytes = row.iter().flatten().map(String::len).sum::<usize>();
        if self.count >= ROWS || bytes > DATA_BYTES - self.size {
            self.truncated = true;
            return Ok(false);
        }
        self.builder.push(row)?;
        self.count += 1;
        self.size += bytes;
        Ok(true)
    }

    fn finish(self, db: &str) -> Database {
        let limit = if self.truncated {
            "已达 20,000 行或 16 MiB 上限，结果不完整。"
        } else {
            ""
        };
        self.builder.finish(format!("{db} 只读快照，共 {} 行。{limit}仅显示支持的普通业务字段，按服务器返回顺序排列，单字段上限 64 KiB。", self.count))
    }
}

async fn postgres(r: &Request<'_>, target: &Target<'_>) -> Result<Database> {
    // Prevent unrelated local PG settings from replacing the hostname, TLS
    // identity, or connection options on this explicitly supplied request.
    if [
        "PGHOSTADDR",
        "PGSSLKEY",
        "PGSSLCERT",
        "PGSSLROOTCERT",
        "PGOPTIONS",
    ]
    .iter()
    .any(|v| std::env::var_os(v).is_some_and(|s| !s.is_empty()))
    {
        return Err("检测到外部 PostgreSQL 主机、证书或启动参数，无法确认本次连接配置。".into());
    }
    let opts = PgConnectOptions::new_without_pgpass()
        .host(target.host)
        .port(r.port)
        .database(r.database)
        .username(r.username)
        .password(r.password)
        .application_name("XYZ-SSH")
        .ssl_mode(if target.local {
            PgSslMode::Disable
        } else {
            PgSslMode::VerifyFull
        })
        .options([
            ("search_path", "pg_catalog"),
            ("statement_timeout", "10000"),
            ("lock_timeout", "2000"),
        ])
        .disable_statement_logging();
    let mut conn = timeout(CONNECT, opts.connect())
        .await
        .map_err(|_| TIMEOUT)?
        .map_err(|_| CONNECT_ERROR)?;
    drop(opts);
    let mut tx = conn
        .begin_with("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        .await
        .map_err(|_| QUERY_ERROR)?;
    let columns = sqlx::query_as::<Postgres, (String, Option<String>)>(PG_FIELDS)
        .bind(target.schema)
        .bind(target.table)
        .fetch_all(&mut *tx)
        .await
        .map_err(|_| TABLE_ERROR)?;
    let mut preview = Preview::annotated(r.engine, target.table, columns)?;
    let mut query = preview.select::<Postgres>(r.engine, target);
    let mut stream = query.build().fetch(&mut *tx);
    while let Some(row) = stream.try_next().await.map_err(|_| QUERY_ERROR)? {
        let values = (0..row.len())
            .map(|i| row.try_get(i))
            .collect::<std::result::Result<_, _>>()
            .map_err(|_| QUERY_ERROR)?;
        if !preview.add(values)? {
            break;
        }
    }
    drop(stream);
    // For an incomplete stream, closing the connection aborts the read-only
    // transaction without draining the unread tail over the network.
    if !preview.truncated {
        tx.rollback().await.map_err(|_| QUERY_ERROR)?;
    }
    Ok(preview.finish("PostgreSQL"))
}

async fn mysql(r: &Request<'_>, target: &Target<'_>) -> Result<Database> {
    let opts = MySqlConnectOptions::new()
        .host(target.host)
        .port(r.port)
        .database(r.database)
        .username(r.username)
        .password(r.password)
        .ssl_mode(if target.local {
            MySqlSslMode::Disabled
        } else {
            MySqlSslMode::VerifyIdentity
        })
        .enable_cleartext_plugin(false)
        .timezone(None)
        .disable_statement_logging();
    let mut conn = timeout(CONNECT, opts.connect())
        .await
        .map_err(|_| TIMEOUT)?
        .map_err(|_| CONNECT_ERROR)?;
    drop(opts);
    let mut tx = conn
        .begin_with("START TRANSACTION READ ONLY")
        .await
        .map_err(|_| QUERY_ERROR)?;
    let columns = sqlx::query_as::<MySql, (String, Option<String>)>(MY_FIELDS)
        .bind(target.schema)
        .bind(target.table)
        .fetch_all(&mut *tx)
        .await
        .map_err(|_| TABLE_ERROR)?;
    let mut preview = Preview::annotated(r.engine, target.table, columns)?;
    let mut query = preview.select::<MySql>(r.engine, target);
    let mut stream = query.build().fetch(&mut *tx);
    while let Some(row) = stream.try_next().await.map_err(|_| QUERY_ERROR)? {
        let values = (0..row.len())
            .map(|i| row.try_get(i))
            .collect::<std::result::Result<_, _>>()
            .map_err(|_| QUERY_ERROR)?;
        if !preview.add(values)? {
            break;
        }
    }
    drop(stream);
    if !preview.truncated {
        tx.rollback().await.map_err(|_| QUERY_ERROR)?;
    }
    Ok(preview.finish("MySQL"))
}
