//! Restricted SQLite 3 main-file reader. No SQLite runtime or dynamic SQL.
//! Table B-trees and overflow chains only; skip indices, views and virtual tables.
//! Format reference: https://www.sqlite.org/fileformat2.html
use super::{Database, LIMIT, MAX_COLUMNS, MAX_TABLES, Result, sql};
use std::collections::HashSet;
const CORRUPT: &str = "SQLite 文件不完整，或页结构、记录字段无法可靠核对。";

fn u16at(b: &[u8], at: usize) -> Result<usize> {
    let buf = b.get(at..at + 2).ok_or(CORRUPT)?;
    Ok(u16::from_be_bytes([buf[0], buf[1]]) as usize)
}
fn u32at(b: &[u8], at: usize) -> Result<usize> {
    let buf = b.get(at..at + 4).ok_or(CORRUPT)?;
    Ok(u32::from_be_bytes([buf[0], buf[1], buf[2], buf[3]]) as usize)
}
fn varint(bytes: &[u8], at: &mut usize) -> Result<u64> {
    let mut value = 0;
    for _ in 0..8 {
        let b = *bytes.get(*at).ok_or(CORRUPT)?;
        *at += 1;
        value = (value << 7) | u64::from(b & 127);
        if b & 128 == 0 {
            return Ok(value);
        }
    }
    let b = *bytes.get(*at).ok_or(CORRUPT)?;
    *at += 1;
    Ok((value << 8) | u64::from(b))
}

struct File<'a> {
    bytes: &'a [u8],
    page: usize,
    usable: usize,
    seen: HashSet<usize>,
}
impl<'a> File<'a> {
    fn claim(&mut self, number: usize) -> Result<&'a [u8]> {
        if number == 0 || number > self.bytes.len() / self.page || !self.seen.insert(number) {
            return Err(CORRUPT.into());
        }
        let at = (number - 1) * self.page;
        self.bytes
            .get(at..at + self.usable)
            .ok_or_else(|| CORRUPT.into())
    }
    fn walk(
        &mut self,
        root: usize,
        mut accept: impl FnMut(i64, &[Field<'_>]) -> Result<()>,
    ) -> Result<()> {
        let mut stack = vec![root];
        let mut last_id = None;
        while let Some(number) = stack.pop() {
            let page = self.claim(number)?;
            let base = if number == 1 { 100 } else { 0 };
            let kind = *page.get(base).ok_or(CORRUPT)?;
            let count = u16at(page, base + 3)?;
            let start = base
                + match kind {
                    5 => 12,
                    13 => 8,
                    _ => return Err(CORRUPT.into()),
                };
            let end = start + count * 2;
            if end > self.usable {
                return Err(CORRUPT.into());
            }
            let pointer = |i: usize| -> Result<usize> {
                let pos = u16at(page, start + 2 * i)?;
                if pos < end || pos >= page.len() {
                    return Err(CORRUPT.into());
                }
                Ok(pos)
            };
            if kind == 5 {
                if stack.len() + count + 1 > self.bytes.len() / self.page {
                    return Err(CORRUPT.into());
                }
                stack.push(u32at(page, base + 8)?);
                for i in (0..count).rev() {
                    stack.push(u32at(page, pointer(i)?)?)
                }
                continue;
            }
            for i in 0..count {
                let mut cursor = pointer(i)?;
                let n = usize::try_from(varint(page, &mut cursor)?).map_err(|_| CORRUPT)?;
                if n == 0 || n > self.bytes.len() {
                    return Err(CORRUPT.into());
                }
                let id = varint(page, &mut cursor)? as i64;
                if last_id.is_some_and(|v| v >= id) {
                    return Err(CORRUPT.into());
                }
                last_id = Some(id);
                let max = self.usable - 35;
                if n <= max {
                    let data = page.get(cursor..cursor + n).ok_or(CORRUPT)?;
                    accept(id, &fields(data)?)?;
                } else {
                    let min = (self.usable - 12) * 32 / 255 - 23;
                    let k = min + (n - min) % (self.usable - 4);
                    let local = if k <= max { k } else { min };
                    let mut record = page.get(cursor..cursor + local).ok_or(CORRUPT)?.to_vec();
                    let mut next = u32at(page, cursor + local)?;
                    while record.len() < n {
                        let chunk = self.claim(next)?;
                        next = u32at(chunk, 0)?;
                        let remaining = (n - record.len()).min(self.usable - 4);
                        record.extend_from_slice(&chunk[4..4 + remaining])
                    }
                    if next != 0 {
                        return Err(CORRUPT.into());
                    }
                    accept(id, &fields(&record)?)?;
                }
            }
        }
        Ok(())
    }
}
struct Field<'a> {
    kind: u64,
    bytes: &'a [u8],
}
fn fields(row: &[u8]) -> Result<Vec<Field<'_>>> {
    let mut pos = 0;
    let head = usize::try_from(varint(row, &mut pos)?).map_err(|_| CORRUPT)?;
    if head < pos || head > row.len() {
        return Err(CORRUPT.into());
    }
    let mut at = head;
    let mut out = Vec::new();
    while pos < head {
        let kind = varint(&row[..head], &mut pos)?;
        let len = match kind {
            0 | 8 | 9 => 0,
            1..=4 => kind as usize,
            5 => 6,
            6 | 7 => 8,
            10 | 11 => return Err(CORRUPT.into()),
            _ => usize::try_from((kind - 12) / 2).map_err(|_| CORRUPT)?,
        };
        if len > row.len() || out.len() >= MAX_COLUMNS {
            return Err(CORRUPT.into());
        }
        let bytes = row.get(at..at + len).ok_or(CORRUPT)?;
        out.push(Field { kind, bytes });
        at += len;
    }
    if at != row.len() {
        return Err(CORRUPT.into());
    }
    Ok(out)
}
impl Field<'_> {
    fn decode(&self, encoding: usize) -> Result<Option<String>> {
        let b = self.bytes;
        let value = match self.kind {
            0 => return Ok(None),
            1..=6 => {
                let mut dst = [if b[0] & 128 != 0 { 255 } else { 0 }; 8];
                dst[8 - b.len()..].copy_from_slice(b);
                i64::from_be_bytes(dst).to_string()
            }
            7 => f64::from_be_bytes(b.try_into().map_err(|_| CORRUPT)?).to_string(),
            8 => "0".into(),
            9 => "1".into(),
            k if k % 2 == 0 => format!("二进制 · {} 字节", b.len()),
            _ if encoding == 1 => String::from_utf8_lossy(b).into_owned(),
            _ if b.len().is_multiple_of(2) => {
                let words = b.as_chunks::<2>().0.iter().map(|c| {
                    if encoding == 2 {
                        u16::from_le_bytes([c[0], c[1]])
                    } else {
                        u16::from_be_bytes([c[0], c[1]])
                    }
                });
                char::decode_utf16(words)
                    .map(|c| c.unwrap_or('�'))
                    .collect()
            }
            _ => return Err(CORRUPT.into()),
        };
        Ok(Some(value))
    }
}
pub fn read(bytes: &[u8], db: &mut Database) -> Result<()> {
    if bytes.len() < 100 {
        return Err(CORRUPT.into());
    }
    let page = match u16at(bytes, 16)? {
        1 => 65536,
        n => n,
    };
    let encoding = u32at(bytes, 56)?;
    if page < 512
        || !page.is_power_of_two()
        || !bytes.len().is_multiple_of(page)
        || !(1..=3).contains(&encoding)
        || bytes[21..24] != [64, 32, 32]
        || !(1..=2).contains(&bytes[18])
        || !(1..=2).contains(&bytes[19])
    {
        return Err(CORRUPT.into());
    }
    let usable = page - bytes[20] as usize;
    if usable < 480 {
        return Err(CORRUPT.into());
    }
    let n = u32at(bytes, 28)?;
    if n > 0 && u32at(bytes, 24)? == u32at(bytes, 92)? && n != bytes.len() / page {
        return Err(CORRUPT.into());
    }
    let mut file = File {
        bytes,
        page,
        usable,
        seen: HashSet::new(),
    };
    let mut roots = vec![];
    let mut virtuals = Vec::new();
    let mut skipped = 0;
    file.walk(1, |_, columns| {
        if columns.len() != 5 {
            return Err(CORRUPT.into());
        }
        if columns[0].decode(encoding)?.as_deref() != Some("table") {
            return Ok(());
        }
        let name = columns[1].decode(encoding)?.ok_or(CORRUPT)?;
        if name.to_ascii_lowercase().starts_with("sqlite_") {
            return Ok(());
        }
        let number = columns[3]
            .decode(encoding)?
            .ok_or(CORRUPT)?
            .parse::<usize>()
            .map_err(|_| CORRUPT)?;
        if roots.len() + virtuals.len() >= MAX_TABLES {
            return Err(LIMIT.into());
        }
        if number == 0 {
            virtuals.push(format!("{}_", name.to_lowercase()));
            skipped += 1;
            return Ok(());
        }
        let statement = columns[4].decode(encoding)?.ok_or(CORRUPT)?;
        if let Ok(s) = sql::schema(&statement)
            && s.name == name
            && !s.without_rowid
        {
            roots.push((number, s))
        } else {
            skipped += 1
        }
        Ok(())
    })?;
    for (root, s) in roots {
        if virtuals
            .iter()
            .any(|v| s.name.to_lowercase().starts_with(v))
        {
            skipped += 1;
            continue;
        }
        let Some(proj) = db.create(&s.name, &s.columns)? else {
            continue;
        };
        file.walk(root, |id, values| {
            if values.len() > s.columns.len() {
                return Err(CORRUPT.into());
            }
            db.append(&proj, |i| {
                if let Some(field) = values.get(i) {
                    if field.kind == 0 && Some(i) == s.rowid {
                        return Ok(Some(id.to_string()));
                    }
                    field.decode(encoding)
                } else {
                    // The table gained a column after this physical row was written.
                    Ok(Some("未存储".to_owned()))
                }
            })
        })?;
    }
    db.notes.push(
        "只读 SQLite 主文件，未合并 WAL。按物理表记录顺序展示，未计算生成列或补填默认值。".into(),
    );
    if skipped > 0 {
        db.notes.push(format!(
            "已跳过 {skipped} 张虚拟表、关联表、无 ROWID 表或无法确认结构的表。"
        ));
    }
    Ok(())
}
