//! Offline, read-only database snapshots. Never execute SQL or load database extensions.
//! All paging, matching and export use the same projected, sanitized set of cells.
#![forbid(unsafe_code)]
mod accounts;
mod audit;
mod physical;
mod privacy;
mod sql;
mod sqlite;
mod text;

pub use accounts::{AccountKind, AccountSummary};
pub use physical::{business_summary, is_business_table};

use regex::{Regex, RegexBuilder};
use serde::Serialize;
use serde_json::{Map, Value};
use std::{
    collections::{BTreeMap, HashSet},
    io::Read,
};

pub const FILE_LIMIT: usize = 96 * 1024 * 1024;
const MAX_EXPORT: usize = 128 * 1024 * 1024;
const MAX_CELLS: usize = 12_000_000;
const MAX_TABLES: usize = 4096;
const MAX_COLUMNS: usize = 512;
const LIMIT: &str = "文件或解析结果超出内存预览上限。";
const SHAPE: &str = "不能可靠确定字段与记录的对应关系。";
type Result<T> = std::result::Result<T, String>;

#[derive(Debug, Clone, Serialize, Eq, PartialEq)]
pub struct Table {
    pub name: String,
    pub columns: Vec<String>,
    pub rows: usize,
}
#[derive(Debug, Clone, Serialize, Eq, PartialEq)]
pub struct Page {
    pub columns: Vec<String>,
    pub rows: Vec<Vec<String>>,
    pub total: usize,
}
#[derive(Debug, Clone, Serialize, Eq, PartialEq)]
pub struct Hit {
    pub table: String,
    pub row: usize,
    pub column: String,
    pub value: String,
}

#[derive(Default)]
pub struct Database {
    tables: BTreeMap<String, Data>,
    used: usize,
    cells: usize,
    notes: Vec<String>,
    only_columns: Option<HashSet<String>>,
    only_status: Option<(String, String)>,
}

// A single UTF-8 arena per table. One four-byte offset per visible cell.
// The top bit distinguishes SQL NULL from an empty string or the literal "NULL".
#[derive(Default)]
struct Data {
    columns: Vec<String>,
    hints: BTreeMap<usize, audit::Hint>,
    offsets: Vec<u32>,
    contents: String,
}
const NIL: u32 = 1 << 31;
impl Data {
    fn len(&self) -> usize {
        self.offsets.len() / self.columns.len()
    }
    fn row(&self, index: usize) -> impl Iterator<Item = Option<&str>> {
        let start = index * self.columns.len();
        (start..start + self.columns.len()).map(|i| {
            let offset = self.offsets[i];
            if offset & NIL != 0 {
                return None;
            }
            let end = self
                .offsets
                .get(i + 1)
                .copied()
                .unwrap_or(self.contents.len() as u32)
                & !NIL;
            Some(&self.contents[offset as usize..end as usize])
        })
    }
}

fn check_names(names: &[String]) -> Result<()> {
    if names.is_empty() || names.len() > MAX_COLUMNS {
        return Err(SHAPE.into());
    }
    let mut seen = HashSet::new();
    for name in names {
        if name.trim().is_empty()
            || name.len() > 640
            || name.chars().any(|c| {
                c.is_control() || matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}')
            })
            || !seen.insert(name.to_lowercase())
        {
            return Err(SHAPE.into());
        }
    }
    Ok(())
}

/// Map raw column numbers to output columns once. Excluded cells are never retained.
struct Projection {
    table: String,
    indices: Vec<usize>,
}

/// Incremental adapter for a read-only data source. Build the source query from
/// columns() so omitted cells never need to cross the connection.
pub struct SnapshotBuilder {
    db: Database,
    projection: Projection,
}

impl SnapshotBuilder {
    pub fn allows_table(table: &str) -> bool {
        !privacy::table(table)
    }

    pub fn new(table: &str, available: &[String]) -> Result<Self> {
        let mut db = Database::default();
        let mut projection = db
            .create(table, available)?
            .ok_or("所选表没有可预览的普通业务字段。")?;
        projection.indices = (0..projection.indices.len()).collect();
        Ok(Self { db, projection })
    }

    pub fn columns(&self) -> &[String] {
        &self.db.tables[&self.projection.table].columns
    }

    /// Extract only known business-field and status annotations. No raw
    /// comments are stored in the browser snapshot.
    pub fn annotate(&mut self, column: &str, comment: &str) {
        self.db.annotate(&self.projection.table, column, comment);
    }

    pub fn push(&mut self, mut values: Vec<Option<String>>) -> Result<()> {
        if values.len() != self.columns().len() {
            return Err(SHAPE.into());
        }
        let (cells, bytes) = (self.db.cells, self.db.used);
        if let Err(error) = self.db.append(&self.projection, |i| Ok(values[i].take())) {
            // Single-table builder, roll back partial appends on limit errors.
            let data = self
                .db
                .tables
                .get_mut(&self.projection.table)
                .ok_or(SHAPE)?;
            data.contents.truncate(bytes);
            data.offsets.truncate(cells);
            self.db.cells = cells;
            self.db.used = bytes;
            return Err(error);
        }
        Ok(())
    }

    pub fn finish(mut self, note: String) -> Database {
        self.db.notes.push(note);
        self.db
    }
}

impl Database {
    pub fn open(name: &str, bytes: Vec<u8>) -> Result<Self> {
        if bytes.len() > FILE_LIMIT {
            return Err(LIMIT.into());
        }
        let mut db = Self::default();
        let name = name.rsplit(['/', '\\']).next().unwrap_or(name);
        let (name, bytes) = if bytes.starts_with(&[31, 139]) {
            let mut data = Vec::new();
            flate2::read::MultiGzDecoder::new(&bytes[..])
                .take(FILE_LIMIT as u64 + 1)
                .read_to_end(&mut data)
                .map_err(|_| "gzip 文件损坏或不完整。")?;
            if data.len() > FILE_LIMIT {
                return Err(LIMIT.into());
            }
            (
                name.strip_suffix(".gz")
                    .or_else(|| name.strip_suffix(".GZ"))
                    .unwrap_or(name),
                data,
            )
        } else {
            (name, bytes)
        };
        if bytes.starts_with(b"SQLite format 3\0") {
            sqlite::read(&bytes, &mut db)?;
        } else {
            let suffix = name.rsplit('.').next().unwrap_or("").to_ascii_lowercase();
            let bytes = bytes.strip_prefix(&[0xef, 0xbb, 0xbf]).unwrap_or(&bytes);
            match suffix.as_str() {
                "csv" | "tsv" => text::csv(name, bytes, suffix == "tsv", &mut db)?,
                "json" | "ndjson" | "jsonl" => text::json(name, bytes, suffix != "json", &mut db)?,
                "sql" | "dump" => sql::dump(bytes, &mut db)?,
                _ => {
                    return Err(
                        "支持 SQLite 主文件、SQL 文本备份、CSV、TSV、JSON 及 JSON Lines。".into(),
                    );
                }
            }
        }
        if db.tables.is_empty() {
            return Err("未找到可展示的普通业务表。".into());
        }
        Ok(db)
    }
    pub fn notes(&self) -> &[String] {
        &self.notes
    }
    fn create(&mut self, table: &str, raw: &[String]) -> Result<Option<Projection>> {
        check_names(&[table.to_string()])?;
        if privacy::table(table) {
            return Ok(None);
        }
        check_names(raw)?;
        let indices: Vec<usize> = raw
            .iter()
            .enumerate()
            .filter(|(_, c)| {
                !privacy::column(c) && self.only_columns.as_ref().is_none_or(|v| v.contains(*c))
            })
            .map(|(i, _)| i)
            .collect();
        if indices.is_empty() {
            return Ok(None);
        }
        if self.tables.len() >= MAX_TABLES {
            return Err(LIMIT.into());
        }
        if self.tables.contains_key(table) {
            return Err(SHAPE.into());
        }
        let columns = indices.iter().map(|&i| raw[i].clone()).collect();
        self.tables.insert(
            table.to_string(),
            Data {
                columns,
                ..Default::default()
            },
        );
        Ok(Some(Projection {
            table: table.to_string(),
            indices,
        }))
    }
    fn append(
        &mut self,
        proj: &Projection,
        mut cell: impl FnMut(usize) -> Result<Option<String>>,
    ) -> Result<()> {
        let t = self.tables.get_mut(&proj.table).ok_or(SHAPE)?;
        // A review may be authorized to inspect only the records in one
        // documented state. Decode the state first and leave every other
        // column of non-matching rows untouched.
        let mut cached = None;
        if let Some((field, expected)) = &self.only_status {
            let i = t.columns.iter().position(|n| n == field).ok_or(SHAPE)?;
            let Some(actual) = cell(proj.indices[i])? else {
                return Ok(());
            };
            if &actual != expected {
                return Ok(());
            }
            cached = Some((i, actual));
        }
        self.cells += proj.indices.len();
        if self.cells > MAX_CELLS {
            return Err(LIMIT.into());
        }
        for (i, &j) in proj.indices.iter().enumerate() {
            let offset = t.contents.len() as u32;
            let raw = if cached.as_ref().is_some_and(|(k, _)| *k == i) {
                cached.take().map(|(_, v)| v)
            } else {
                cell(j)?
            };
            if let Some(s) = raw {
                let value = privacy::visible(&t.columns[i], s);
                self.used += value.len();
                if self.used > MAX_EXPORT {
                    return Err(LIMIT.into());
                }
                t.offsets.push(offset);
                t.contents.push_str(&value);
            } else {
                t.offsets.push(offset | NIL)
            }
        }
        Ok(())
    }
    pub fn tables(&self) -> Vec<Table> {
        self.tables
            .iter()
            .map(|(name, t)| Table {
                name: name.clone(),
                columns: t.columns.clone(),
                rows: t.len(),
            })
            .collect()
    }
    fn get(&self, name: &str) -> Result<&Data> {
        self.tables
            .get(name)
            .ok_or_else(|| "所选业务表不存在。".into())
    }
    /// Page and row numbers shown in the UI start at 1.
    pub fn page(&self, table: &str, page: usize, page_size: usize) -> Result<Page> {
        let t = self.get(table)?;
        if page == 0 || !(1..=1000).contains(&page_size) {
            return Err("页码从 1 开始，每页允许 1 到 1000 行。".into());
        }
        let start = (page - 1).saturating_mul(page_size);
        let rows = (start..start.saturating_add(page_size).min(t.len()))
            .map(|i| t.row(i).map(|s| s.unwrap_or("NULL").to_owned()).collect())
            .collect();
        Ok(Page {
            columns: t.columns.clone(),
            rows,
            total: t.len(),
        })
    }
    /// First matching column of each matching row. Row numbers refer to the unfiltered table.
    pub fn search(
        &self,
        table: Option<&str>,
        query: &str,
        regex: bool,
        limit: usize,
    ) -> Result<Vec<Hit>> {
        if let Some(name) = table {
            self.get(name)?;
        }
        if query.is_empty() || limit == 0 {
            return Ok(Vec::new());
        }
        let re = pattern(query, regex)?;
        let mut hits = Vec::new();
        let mut used = 0;
        for (name, t) in &self.tables {
            if table.is_some_and(|v| v != name) {
                continue;
            }
            for row in 0..t.len() {
                for (c, s) in t.columns.iter().zip(t.row(row)) {
                    if let Some(value) = s
                        && re.is_match(value)
                    {
                        used += name.len() + c.len() + value.len();
                        if used > MAX_EXPORT {
                            return Err(LIMIT.into());
                        }
                        hits.push(Hit {
                            table: name.to_string(),
                            row: row + 1,
                            column: c.clone(),
                            value: value.to_owned(),
                        });
                        if hits.len() >= limit {
                            return Ok(hits);
                        }
                        break;
                    }
                }
            }
        }
        Ok(hits)
    }
    /// An empty query exports every row, independently of the current UI page.
    pub fn export(&self, table: &str, format: &str, query: &str, regex: bool) -> Result<Vec<u8>> {
        let t = self.get(table)?;
        let re = if query.is_empty() {
            None
        } else {
            Some(pattern(query, regex)?)
        };
        let matched = (0..t.len()).filter(|&i| {
            re.as_ref()
                .is_none_or(|r| t.row(i).flatten().any(|x| r.is_match(x)))
        });
        let mut out = Vec::new();
        if format.eq_ignore_ascii_case("json") {
            out.push(b'[');
            for i in matched {
                if out.len() > 1 {
                    out.push(b',')
                }
                let record: Map<_, _> = t
                    .columns
                    .iter()
                    .cloned()
                    .zip(t.row(i).map(Value::from))
                    .collect();
                serde_json::to_writer(&mut out, &record).map_err(|_| "JSON 编码失败。")?;
                if out.len() > MAX_EXPORT {
                    return Err(LIMIT.into());
                }
            }
            out.push(b']');
        } else if format.eq_ignore_ascii_case("csv") {
            const FAIL: &str = "CSV 编码失败。";
            out.extend_from_slice(&[0xef, 0xbb, 0xbf]);
            let mut w = csv::WriterBuilder::new()
                .terminator(csv::Terminator::CRLF)
                .from_writer(out);
            w.write_record(t.columns.iter().map(|c| text::spreadsheet(c)))
                .map_err(|_| FAIL)?;
            for i in matched {
                w.write_record(t.row(i).map(|s| text::spreadsheet(s.unwrap_or_default())))
                    .map_err(|_| FAIL)?;
                if w.get_ref().len() > MAX_EXPORT {
                    return Err(LIMIT.into());
                }
            }
            out = w.into_inner().map_err(|_| FAIL)?;
        } else {
            return Err("请选择 CSV 或 JSON。".into());
        }
        if out.len() > MAX_EXPORT {
            return Err(LIMIT.into());
        }
        Ok(out)
    }
}
fn pattern(query: &str, regex: bool) -> Result<Regex> {
    if query.len() > 4096 {
        return Err("查询文本过长。".into());
    }
    let expression = if regex {
        query.to_owned()
    } else {
        regex::escape(query)
    };
    RegexBuilder::new(&expression)
        .case_insensitive(true)
        .size_limit(2 * 1024 * 1024)
        .build()
        .map_err(|_| "正则表达式无效、过长或包含不支持的语法。".into())
}
