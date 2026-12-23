//! Read-only physical table entry points. The caller supplies the selected file
//! and a bounded reader for fixed sibling names. Never interpret a catalog text
//! field as a path or connect to a database service.
use super::{Database, FILE_LIMIT, LIMIT, Result, privacy};
mod mysql;
mod pg;
pub use mysql::{business_summary, is_business_table};

type Reader<'a> = dyn FnMut(&str, usize) -> Result<Vec<u8>> + 'a;
const INVALID: &str = "物理页或字段映射未通过校验，未返回不完整的记录。";
const MIB: usize = 1024 * 1024;

impl Database {
    /// As for open(), but also reads companion files for MyISAM, InnoDB and
    /// PostgreSQL 14. The reader must reject symlinks and honor the byte limit.
    pub fn open_with(
        name: &str,
        bytes: Vec<u8>,
        read: impl FnMut(&str, usize) -> Result<Vec<u8>>,
    ) -> Result<Self> {
        Self::open_selected(name, bytes, None, None, read)
    }

    /// Restrict physical records to an exact list of column names before
    /// decoding. A non-physical file is rejected instead of widening the read.
    pub fn open_physical_columns(
        name: &str,
        bytes: Vec<u8>,
        columns: &[&str],
        read: impl FnMut(&str, usize) -> Result<Vec<u8>>,
    ) -> Result<Self> {
        if columns.is_empty() || columns.len() > super::MAX_COLUMNS {
            return Err(INVALID.into());
        }
        Self::open_selected(name, bytes, Some(columns), None, read)
    }

    /// Read a named MySQL physical table, restricted to a documented business
    /// state and an explicit field list. Other rows' text is never decoded.
    pub fn open_business_rows(
        name: &str,
        bytes: Vec<u8>,
        columns: &[&str],
        state: (&str, &str),
        read: impl FnMut(&str, usize) -> Result<Vec<u8>>,
    ) -> Result<Self> {
        let label = privacy::normalized(state.0).replace('_', "");
        let supported = matches!(
            label.as_str(),
            "status"
                | "reviewstatus"
                | "auditstatus"
                | "approvalstatus"
                | "withdrawstatus"
                | "paymentstatus"
                | "payoutstatus"
                | "提现状态"
                | "审核状态"
                | "审批状态"
        );
        let file = name
            .rsplit('.')
            .next()
            .unwrap_or_default()
            .to_ascii_lowercase();
        if !matches!(file.as_str(), "ibd" | "myd" | "myi")
            || !supported
            || !columns.contains(&state.0)
            || columns.len() > super::MAX_COLUMNS
            || state.1.is_empty()
            || state.1.len() > 64
            || !state.1.chars().all(|v| v.is_alphanumeric() || v == '_')
        {
            return Err(INVALID.into());
        }
        let mut db = Self::open_selected(name, bytes, Some(columns), Some(state), read)?;
        db.notes
            .push("已按指定业务状态筛选，行号对应筛选后的快照。".to_string());
        Ok(db)
    }

    fn open_selected(
        name: &str,
        bytes: Vec<u8>,
        columns: Option<&[&str]>,
        state: Option<(&str, &str)>,
        mut read: impl FnMut(&str, usize) -> Result<Vec<u8>>,
    ) -> Result<Self> {
        if bytes.len() > FILE_LIMIT {
            return Err(LIMIT.into());
        }
        let filename = name.rsplit(['/', '\\']).next().unwrap_or(name);
        let suffix = filename
            .rsplit('.')
            .next()
            .unwrap_or("")
            .to_ascii_lowercase();
        let pg = filename.bytes().all(|b| b.is_ascii_digit()) && !filename.is_empty();
        if !pg && !matches!(suffix.as_str(), "myi" | "myd" | "ibd") {
            if columns.is_some() {
                return Err(INVALID.into());
            }
            return Self::open(name, bytes);
        }
        if name.contains('\0')
            || name
                .split(['/', '\\'])
                .any(|component| matches!(component, "." | ".."))
        {
            return Err(INVALID.into());
        }
        let mut db = Self {
            only_status: state.map(|(c, v)| (c.to_string(), v.to_string())),
            only_columns: columns.map(|names| names.iter().map(|s| s.to_string()).collect()),
            ..Self::default()
        };
        if pg {
            pg::load(&name.replace('\\', "/"), bytes, &mut read, &mut db)?
        } else {
            mysql::load(name, bytes, &mut read, &mut db)?
        }
        if db.tables.is_empty() {
            return Err(
                "当前物理快照未找到可核对的业务表，请检查配套文件、数据库版本和文件大小。"
                    .to_owned(),
            );
        }
        Ok(db)
    }
}
fn bounded(read: &mut Reader, path: &str, limit: usize) -> Result<Vec<u8>> {
    let value = read(path, limit + 1)?;
    if value.len() > limit {
        return Err(LIMIT.into());
    }
    Ok(value)
}
fn require(value: bool) -> Result<()> {
    if value { Ok(()) } else { Err(INVALID.into()) }
}
fn bytes_at(b: &[u8], offset: usize, n: usize) -> Result<&[u8]> {
    b.get(offset..offset.checked_add(n).ok_or(INVALID)?)
        .ok_or_else(|| INVALID.into())
}
fn le(b: &[u8], offset: usize, n: usize) -> Result<usize> {
    require(n <= 8)?;
    let mut buf = [0u8; 8];
    buf[..n].copy_from_slice(bytes_at(b, offset, n)?);
    usize::try_from(u64::from_le_bytes(buf)).map_err(|_| INVALID.into())
}
fn be(b: &[u8], offset: usize, n: usize) -> Result<usize> {
    require(n <= 8)?;
    let mut buf = [0u8; 8];
    buf[8 - n..].copy_from_slice(bytes_at(b, offset, n)?);
    usize::try_from(u64::from_be_bytes(buf)).map_err(|_| INVALID.into())
}
fn signed(bytes: &[u8]) -> Result<i64> {
    require((1..=8).contains(&bytes.len()))?;
    let mut buf = [if bytes[bytes.len() - 1] & 128 != 0 {
        255
    } else {
        0
    }; 8];
    buf[..bytes.len()].copy_from_slice(bytes);
    Ok(i64::from_le_bytes(buf))
}
fn utf8(bytes: &[u8]) -> Result<String> {
    String::from_utf8(bytes.to_vec()).map_err(|_| INVALID.into())
}
