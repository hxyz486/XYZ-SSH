//! MySQL 5.x legacy FRM schema with matching MyISAM or InnoDB files.
//! Only consume active records with validated boundaries and supported types.
use super::*;
use std::collections::{HashMap, HashSet};

struct Col {
    name: String,
    kind: u8,
    width: usize,
    flags: usize,
    offset: usize,
    comment: String,
    charset: usize,
}

#[derive(Clone, Copy)]
enum Layout {
    Fixed(usize),
    Variable(usize),
}
// A binary DECIMAL stores groups of nine base-10 digits in big-endian words.
// Decode into decimal text, preserving all fractional digits without floating point.
struct Decimal {
    integer: usize,
    scale: usize,
    signed: bool,
}
impl Decimal {
    fn size(&self) -> usize {
        let bytes = |digits: usize| (digits / 9) * 4 + [0, 1, 1, 2, 2, 3, 3, 4, 4][digits % 9];
        bytes(self.integer) + bytes(self.scale)
    }
    fn decode(&self, raw: &[u8]) -> Result<String> {
        require(!raw.is_empty() && raw.len() == self.size())?;
        let neg = raw[0] & 128 == 0;
        require(self.signed || !neg)?;
        let mut offset = 0;
        let mut group = |width: usize| -> Result<String> {
            let size = [0, 1, 1, 2, 2, 3, 3, 4, 4, 4][width];
            let mut value = 0u32;
            for _ in 0..size {
                let mut x = raw[offset];
                if offset == 0 {
                    x ^= 128;
                }
                if neg {
                    x = !x;
                }
                value = (value << 8) | u32::from(x);
                offset += 1;
            }
            require(value < 10u32.pow(width as u32))?;
            Ok(format!("{value:0width$}"))
        };
        let mut whole = String::new();
        if !self.integer.is_multiple_of(9) {
            whole += &group(self.integer % 9)?;
        }
        for _ in 0..self.integer / 9 {
            whole += &group(9)?;
        }
        let whole = whole.trim_start_matches('0');
        let mut text = if neg { "-".to_string() } else { String::new() };
        text.push_str(if whole.is_empty() { "0" } else { whole });
        if self.scale > 0 {
            text.push('.');
            for _ in 0..self.scale / 9 {
                text += &group(9)?;
            }
            if !self.scale.is_multiple_of(9) {
                text += &group(self.scale % 9)?;
            }
        }
        Ok(text)
    }
}
impl Col {
    fn decimal(&self) -> Option<Decimal> {
        if self.kind != 246 {
            return None;
        }
        let signed = self.flags & 1 != 0;
        let scale = (self.flags >> 8) & 31;
        let precision = self
            .width
            .checked_sub(usize::from(signed) + usize::from(scale > 0))?;
        if !(1..=65).contains(&precision) || scale > 30 || scale > precision {
            return None;
        }
        Some(Decimal {
            integer: precision - scale,
            scale,
            signed,
        })
    }
    fn fixed(&self) -> Option<usize> {
        self.integer().or_else(|| self.decimal().map(|d| d.size()))
    }

    // InnoDB COMPACT stores CHAR with variable-width UTF-8 collations via the
    // lengths array. Fixed-width, BLOB and temporal columns can be skipped
    // safely without decoding them or following external page pointers.
    fn layout(&self) -> Option<(Layout, bool)> {
        let fraction = (self.flags >> 8) & 31;
        let storage = match self.kind {
            15 => (Layout::Variable(self.width), self.charset != 63),
            254 if self.flags & 0x0100 == 0 && self.width > 0 => match self.charset {
                33 | 45 | 46 | 83 | 192..=215 | 224..=247 => (Layout::Variable(self.width), true),
                8 | 11 | 47 | 63 | 65 => (Layout::Fixed(self.width), self.charset != 63),
                _ => return None,
            },
            249 => (Layout::Variable(255), false),
            250..=252 => (Layout::Variable(65535), false),
            4 | 7 => (Layout::Fixed(4), false),
            5 | 12 => (Layout::Fixed(8), false),
            10 | 11 | 14 => (Layout::Fixed(3), false),
            13 => (Layout::Fixed(1), false),
            17..=19 if fraction <= 6 => {
                let n = [4, 5, 3][self.kind as usize - 17];
                (Layout::Fixed(n + fraction.div_ceil(2)), false)
            }
            _ => (Layout::Fixed(self.fixed()?), true),
        };
        Some(storage)
    }
    fn integer(&self) -> Option<usize> {
        match self.kind {
            1 => Some(1),
            2 => Some(2),
            3 => Some(4),
            8 => Some(8),
            9 => Some(3),
            _ => None,
        }
    }
    fn nullable(&self) -> bool {
        self.flags & 0x8000 != 0
    }
    fn decode(&self, raw: &[u8], clustered: bool) -> Result<String> {
        if let Some(width) = self.integer() {
            require(raw.len() == width)?;
            let value = if clustered {
                let n = be(raw, 0, width)? as i128;
                if self.flags & 1 != 0 {
                    n - (1i128 << (8 * width - 1))
                } else {
                    n
                }
            } else if self.flags & 1 != 0 {
                signed(raw)? as i128
            } else {
                le(raw, 0, width)? as i128
            };
            Ok(value.to_string())
        } else if let Some(decimal) = self.decimal() {
            decimal.decode(raw)
        } else {
            require(matches!(self.kind, 15 | 254) && raw.len() <= self.width)?;
            let value = utf8(raw)?;
            Ok(if self.kind == 254 {
                value.trim_end_matches(' ').to_string()
            } else {
                value
            })
        }
    }
}
fn fields(frm: &[u8]) -> Result<Vec<Col>> {
    require(matches!(frm.get(..3), Some([254, 1, 9 | 10])))?;
    let form = if frm.get(64..67) == Some(b"//\0") {
        le(frm, 67, 4)?
    } else {
        let extra = le(frm, 4, 2)?;
        require(
            (1..=4096).contains(&extra)
                && le(frm, 6, 2)? == 68 + extra
                && le(frm, 10, 4)? == frm.len(),
        )?;
        let form = le(frm, 64 + extra, 4)?;
        require(form > 68 + extra)?;
        form
    };
    let count = le(frm, form + 258, 2)?;
    require((1..=super::super::MAX_COLUMNS).contains(&count))?;
    let start = form + 288 + le(frm, form + 260, 2)?;
    let n = le(frm, form + 268, 2)?;
    let raw = bytes_at(frm, start + 17 * count, n)?;
    // Enumerated value lists precede the per-column comment stream.
    let comment_start = start + 17 * count + n + le(frm, form + 274, 2)?;
    let comments = bytes_at(frm, comment_start, le(frm, form + 284, 2)?)?;
    let mut comment_offset = 0;
    require(le(frm, form + 286, 2)? == 0)?;
    require(n >= 3 && raw.starts_with(&[255]) && raw.ends_with(&[255, 0]))?;
    let mut cols = vec![];
    let mut seen = HashSet::new();
    for (i, name) in raw[1..n - 2].split(|x| *x == 255).enumerate() {
        let name = utf8(name)?;
        require(
            !name.is_empty()
                && name.chars().count() <= 64
                && name
                    .chars()
                    .all(|v| v.is_alphanumeric() || matches!(v, '_' | '$' | '.' | '-'))
                && seen.insert(name.to_lowercase()),
        )?;
        let rec = bytes_at(frm, start + i * 17, 17)?;
        let comment_size = le(rec, 15, 2)?;
        let comment = bytes_at(comments, comment_offset, comment_size)?;
        comment_offset += comment_size;
        cols.push(Col {
            name,
            kind: rec[13],
            width: le(rec, 3, 2)?,
            flags: le(rec, 8, 2)?,
            offset: le(rec, 5, 3)?,
            comment: std::str::from_utf8(comment).unwrap_or_default().to_string(),
            charset: usize::from(rec[14]) | (usize::from(rec[11]) << 8),
        })
    }
    require(cols.len() == count && comment_offset == comments.len())?;
    Ok(cols)
}
pub(super) fn load(
    path: &str,
    selected: Vec<u8>,
    read: &mut Reader,
    db: &mut Database,
) -> Result<()> {
    let (stem, ext) = path.rsplit_once('.').ok_or(INVALID)?;
    let table = stem.rsplit(['/', '\\']).next().ok_or(INVALID)?;
    require(!table.is_empty() && !table.starts_with(['#', '.']) && !privacy::table(table))?;
    let frm = bounded(read, &format!("{stem}.frm"), 128 * 1024)?;
    let fields = fields(&frm)?;
    if ext.eq_ignore_ascii_case("ibd") {
        innodb(db, table, &frm, Some(&selected), &fields, false)?;
        return Ok(());
    }
    let (index, data) = if ext.eq_ignore_ascii_case("myi") {
        let other = if ext == "myi" { "myd" } else { "MYD" };
        let size = be(&selected, 68, 8)?;
        require(size <= FILE_LIMIT)?;
        let d = bounded(read, &format!("{stem}.{other}"), size)?;
        (selected, d)
    } else {
        let other = if ext == "myd" { "myi" } else { "MYI" };
        let header = bounded(read, &format!("{stem}.{other}"), FILE_LIMIT)?;
        (header, selected)
    };
    myisam(db, table, &fields, &index, &data)?;
    for c in &fields {
        db.annotate(table, &c.name, &c.comment);
    }
    Ok(())
}

struct Header {
    rows: usize,
    deleted: usize,
    blocks: usize,
    options: usize,
    flags: usize,
    record: usize,
    desc: Vec<(usize, usize)>,
}
fn header(index: &[u8], data: &[u8], fields: &[Col]) -> Result<Header> {
    require(
        index.len() >= 84
            && index.starts_with(&[254, 254, 7, 1])
            && be(index, 8, 2)? == 176
            && be(index, 10, 2)? == 100
            && index[26] & 6 == 0,
    )?;
    let length = be(index, 6, 2)?;
    let base = be(index, 12, 2)?;
    require(base >= 176 && length >= base + 100 && length <= 32768 && length <= index.len())?;
    let rows = be(index, 28, 8)?;
    let deleted = be(index, 36, 8)?;
    let blocks = be(index, 44, 8)?;
    let options = be(index, 4, 2)?;
    require(
        be(index, 60, 8)? == index.len()
            && be(index, 68, 8)? == data.len()
            && be(index, 76, 8)? <= data.len(),
    )?;
    require(
        rows.checked_add(deleted).is_some_and(|v| v <= blocks)
            && blocks <= data.len()
            && ((blocks == 0) == data.is_empty()),
    )?;
    let count = be(index, base + 64, 4)?;
    let flags = be(index, base + 68, 4)?;
    let record = be(index, base + 44, 4)?;
    require(
        (count == fields.len() || count == fields.len() + 1)
            && flags <= 128
            && length >= base + 100 + 7 * count,
    )?;
    let mut desc = Vec::new();
    if count == fields.len() {
        require(fields.iter().all(|f| !f.nullable()))?;
        desc.push((0, 0));
    }
    for i in (length - 7 * count..length).step_by(7) {
        let kind = be(index, i, 2)?;
        let width = be(index, i + 2, 2)?;
        require(width > 0 && matches!(kind, 0..=4 | 8))?;
        desc.push((kind, width))
    }
    require(desc[0].0 == 0)?;
    let mut offset = desc[0].1 + 1;
    for (col, &(_, w)) in fields.iter().zip(&desc[1..]) {
        require(col.offset == offset)?;
        offset += w;
    }
    require(offset - 1 == record && record > 0 && record <= MIB)?;
    Ok(Header {
        rows,
        deleted,
        blocks,
        options,
        flags,
        record,
        desc,
    })
}

fn dynamic(data: &[u8], h: &Header, mut visit: impl FnMut(&[u8]) -> Result<()>) -> Result<()> {
    require(matches!(h.options, 1 | 3) && h.blocks <= 100_000)?;
    let mut heads = vec![];
    let mut tails = HashMap::new();
    let (mut pos, mut blocks, mut deleted) = (0, 0, 0);
    while pos < data.len() {
        blocks += 1;
        require(blocks <= h.blocks)?;
        let kind = data[pos];
        if kind == 0 {
            let size = be(data, pos + 1, 3)?;
            require(size >= 20)?;
            deleted += 1;
            pos += size;
        } else {
            require((1..=10).contains(&kind))?;
            let width = if kind % 2 == 1 { 2 } else { 3 };
            let mut start = pos + 1 + width;
            let total = be(data, pos + 1, width)?;
            require(total > 0 && total <= MIB)?;
            let pad = if matches!(kind, 3 | 4 | 9 | 10) {
                let n = be(data, start, 1)?;
                start += 1;
                n
            } else {
                0
            };
            let size = if matches!(kind, 5 | 6) {
                let size = be(data, start, width)?;
                let next = be(data, start + width, 8)?;
                start += width + 8;
                require(size > 0 && size < total)?;
                heads.push((start, size, Some(next), total));
                size
            } else {
                if kind >= 7 {
                    tails.insert(pos, (start, total));
                } else {
                    heads.push((start, total, None, total));
                }
                total
            };
            pos = start + size + pad
        }
        require(pos <= data.len() && pos % 4 == 0)?;
    }
    require(blocks == h.blocks && deleted == h.deleted && heads.len() == h.rows)?;
    for (offset, len, tail, total) in heads {
        let bytes = bytes_at(data, offset, len)?;
        if let Some(link) = tail {
            let (other, n) = tails.remove(&link).ok_or(INVALID)?;
            require(len + n == total)?;
            let mut record = bytes.to_vec();
            record.extend_from_slice(bytes_at(data, other, n)?);
            visit(&record)?;
        } else {
            visit(bytes)?
        }
    }
    require(tails.is_empty())
}

fn extract<'a>(record: &'a [u8], h: &Header) -> Result<Vec<&'a [u8]>> {
    let (mut pos, mut bit) = (h.flags, 0);
    let mut result = Vec::new();
    for &(kind, width) in &h.desc {
        let mut n = width;
        if kind == 8 {
            n = le(record, pos, 1)?;
            pos += 1;
            if width > 256 && n == 255 {
                n = le(record, pos, 2)?;
                pos += 2
            }
            require(n + if width > 256 { 2 } else { 1 } <= width)?;
        } else if kind != 0 {
            require(bit < 8 * h.flags && bit / 8 < record.len())?;
            let skip = record[bit / 8] & (1 << (bit % 8)) != 0;
            bit += 1;
            if skip {
                n = 0;
                if matches!(kind, 1 | 2) {
                    n = le(record, pos, 1)?;
                    pos += 1;
                    if width > 255 && n & 128 != 0 {
                        n = (n & 127) | (le(record, pos, 1)? << 7);
                        pos += 1
                    }
                    require(n < width)?;
                }
            } else if kind == 4 {
                require((9..=12).contains(&width))?;
                n = width - 8 + le(record, pos, width - 8)?;
            }
        }
        result.push(bytes_at(record, pos, n)?);
        pos += n;
    }
    require(pos == record.len() && bit.div_ceil(8) == h.flags)?;
    Ok(result)
}
fn myisam(db: &mut Database, table: &str, cols: &[Col], index: &[u8], data: &[u8]) -> Result<()> {
    let h = header(index, data, cols)?;
    let mut bit = usize::from(h.options == 0);
    let mut nullbits = vec![];
    let mut names = vec![];
    for (i, c) in cols.iter().enumerate() {
        let (kind, width) = h.desc[i + 1];
        let ok = (c.integer() == Some(width) && matches!(kind, 0 | 3))
            || (c.kind == 15 && kind == 8)
            || (kind == 0 && c.decimal().is_some_and(|d| d.size() == width));
        names.push(if ok {
            c.name.clone()
        } else {
            format!("secret_unavailable_{i}")
        });
        let nullable = if c.nullable() {
            bit += 1;
            Some(bit - 1)
        } else {
            None
        };
        nullbits.push(nullable);
    }
    require(bit <= h.desc[0].1 * 8)?;
    let Some(proj) = db.create(table, &names)? else {
        return Ok(());
    };
    let mut rows = 0;
    let mut visit = |record: &[u8]| -> Result<()> {
        let values = extract(record, &h)?;
        db.append(&proj, |i| {
            if let Some(b) = nullbits[i]
                && values[0][b / 8] & (1 << (b % 8)) != 0
            {
                return Ok(None);
            }
            let raw = values[i + 1];
            if raw.is_empty() && cols[i].integer().is_some() {
                return Ok(Some("0".to_owned()));
            }
            cols[i].decode(raw, false).map(Some)
        })?;
        rows += 1;
        Ok(())
    };
    if h.options == 0 {
        require(
            h.flags == 0
                && h.desc[0].1 > 0
                && data.len() == h.record * h.blocks
                && h.desc.iter().all(|p| p.0 == 0),
        )?;
        for block in data.chunks_exact(h.record).filter(|b| b[0] & 1 != 0) {
            visit(block)?
        }
    } else {
        dynamic(data, &h, visit)?
    }
    require(rows == h.rows)?;
    db.notes.push(
        "MyISAM 已核对 FRM、MYI、MYD 的字段布局、索引计数和活动块。仅显示可验证的整数、定点小数与变长文本。"
            .into(),
    );
    if be(index, 24, 2)? != 0 {
        db.notes.push("索引打开计数非零，文件可能仍在使用。".into())
    }
    Ok(())
}

const INNO: usize = 16384;
const END: usize = 0xffff_ffff;

fn table_name(name: &str, schema_only: bool) -> Result<&str> {
    let file = name.rsplit(['/', '\\']).next().ok_or(INVALID)?;
    let table = match file.rsplit_once('.') {
        Some((table, ext))
            if ext.eq_ignore_ascii_case("ibd")
                || (schema_only && ext.eq_ignore_ascii_case("frm")) =>
        {
            table
        }
        None if schema_only => file,
        _ => return Err(INVALID.into()),
    };
    require(
        !name.contains('\0')
            && !name.split(['/', '\\']).any(|c| matches!(c, "." | ".."))
            && !table.is_empty()
            && !table.starts_with(['#', '.'])
            && !privacy::table(table),
    )?;
    Ok(table)
}

/// Preflight a legacy .frm without reading records. Accepts a bare table
/// name, .frm path or .ibd path. A positive result confirms only the schema,
/// not the state codes in use or the availability of intact data pages.
pub fn is_business_table(name: &str, frm: &[u8]) -> bool {
    if frm.len() > 128 * 1024 {
        return false;
    }
    let Ok(table) = table_name(name, true) else {
        return false;
    };
    let Ok(cols) = fields(frm) else {
        return false;
    };
    let mut db = Database::default();
    innodb(&mut db, table, frm, None, &cols, true).is_ok() && !db.tables.is_empty()
}

/// Summarize a single InnoDB business table. Provide the full path or filename
/// ending in .ibd and the bytes of the matching .frm. Numeric status codes
/// require explicit column annotations. This never performs filesystem I/O.
pub fn business_summary(name: &str, data: Vec<u8>, frm: Vec<u8>) -> Result<Vec<String>> {
    if data.len() > FILE_LIMIT || frm.len() > 128 * 1024 {
        return Err(LIMIT.into());
    }
    let table = table_name(name, false)?;
    let mut db = Database::default();
    let cols = fields(&frm)?;
    innodb(&mut db, table, &frm, Some(&data), &cols, true)?;
    let mut result = db.audit(table);
    if result.is_empty() {
        return Err("没有识别到可核对的提现或审核业务表。".into());
    }
    let rows = db.get(table)?.len();
    result.push(format!(
        "物理快照共 {rows} 条活动记录。已跳过删除标记，未重放事务日志。"
    ));
    Ok(result)
}

fn innodb(
    db: &mut Database,
    table: &str,
    frm: &[u8],
    data: Option<&[u8]>,
    cols: &[Col],
    business: bool,
) -> Result<()> {
    let key = le(frm, 6, 2)?;
    let keys = le(frm, key, 1)?;
    let parts = le(frm, key + 1, 1)?;
    let nkey = le(frm, key + 10, 1)?;
    require((1..128).contains(&keys) && (1..=16).contains(&nkey) && nkey <= parts)?;
    require(bytes_at(frm, key + 6 + keys * 8 + parts * 9, 9)? == b"\xffPRIMARY\xff")?;
    let mut order = Vec::new();
    for i in 0..nkey {
        let p = key + 14 + 9 * i;
        let index = (le(frm, p, 2)? & 0x3fff).checked_sub(1).ok_or(INVALID)?;
        let c = cols.get(index).ok_or(INVALID)?;
        require(
            !order.contains(&index) && !c.nullable() && (c.integer().is_some() || c.kind == 15),
        )?;
        require(c.integer().unwrap_or(c.width) == le(frm, p + 7, 2)?)?;
        order.push(index)
    }
    for i in 0..cols.len() {
        if !order.contains(&i) {
            order.push(i)
        }
    }
    let fields = order.iter().map(|&i| &cols[i]).collect::<Vec<_>>();
    let layout = fields.iter().map_while(|c| c.layout()).collect::<Vec<_>>();
    let names = layout
        .iter()
        .enumerate()
        .map(|(i, &(_, visible))| {
            if visible {
                fields[i].name.clone()
            } else {
                format!("secret_unavailable_{i}")
            }
        })
        .collect::<Vec<_>>();
    let Some(mut proj) = db.create(table, &names)? else {
        return Ok(());
    };
    for c in cols {
        db.annotate(table, &c.name, &c.comment);
    }
    let gate = if business {
        db.business_projection(&mut proj)?
    } else {
        None
    };
    let Some(data) = data else {
        return Ok(());
    };
    require(data.len() >= 4 * INNO && data.len().is_multiple_of(INNO))?;
    let index = be(data, 3 * INNO + 66, 8)?;
    let get = |n: usize| -> Result<&[u8]> {
        require(n >= 3 && n < data.len() / INNO)?;
        let page = &data[n * INNO..(n + 1) * INNO];
        require(
            be(page, 4, 4)? == n
                && be(page, 24, 2)? == 0x45bf
                && be(page, 66, 8)? == index
                && be(page, 42, 2)? & 0x8000 != 0,
        )?;
        Ok(page)
    };
    let mut page = get(3)?;
    let height = be(page, 64, 2)?;
    require(height <= 8 && page[8..16] == [255; 8])?;
    for level in (1..=height).rev() {
        let width = fields[..nkey]
            .iter()
            .try_fold(0, |v, c| c.integer().map(|n| n + v))
            .ok_or(INVALID)?;
        let pos = (99 + be(page, 97, 2)?) % INNO;
        require(pos >= 120 && pos + width + 4 <= 16376 && page[pos - 3] & 7 == 1)?;
        page = get(be(page, pos + width, 4)?)?;
        require(be(page, 64, 2)? == level - 1 && be(page, 8, 4)? == END)?;
    }
    let mut seen = HashSet::new();
    let nullable = fields.iter().filter(|c| c.nullable()).count().div_ceil(8);
    let mut previous = None;
    let intkey = fields[..nkey]
        .iter()
        .all(|c| c.integer().is_some() && !privacy::column(&c.name));
    loop {
        let n = be(page, 4, 4)?;
        let bound = be(page, 40, 2)?;
        let count = be(page, 54, 2)?;
        require(seen.insert(n) && (120..=16376).contains(&bound) && count <= 2048)?;
        let mut offsets = Vec::new();
        let mut pos = 99;
        for _ in 0..count {
            pos = (pos + be(page, pos - 2, 2)?) % INNO;
            require((125..bound).contains(&pos) && page[pos - 3] & 7 == 0)?;
            offsets.push(pos)
        }
        require((pos + be(page, pos - 2, 2)?) % INNO == 112)?;
        let mut sorted = offsets.clone();
        sorted.sort_unstable();
        sorted.dedup();
        require(sorted.len() == count)?;
        sorted.push(bound);
        for start in offsets {
            if page[start - 5] & 32 != 0 {
                continue;
            }
            let idx = sorted.binary_search(&start).map_err(|_| INVALID)?;
            let end = sorted[idx + 1];
            require(start >= 125 + nullable && page[start - 5] & 0xc0 == 0)?;
            let mut ptr = start - 6 - nullable;
            let mut at = start;
            let mut bit = 0;
            let mut values = Vec::new();
            for (i, col) in fields.iter().take(names.len()).enumerate() {
                if i == nkey {
                    at += 13
                }
                if col.nullable() {
                    let missing = page[start - 6 - bit / 8] & (1 << (bit % 8)) != 0;
                    bit += 1;
                    if missing {
                        values.push(None);
                        continue;
                    }
                }
                let width = match layout[i].0 {
                    Layout::Fixed(width) => width,
                    Layout::Variable(max) => {
                        require(ptr >= 120)?;
                        let mut len = page[ptr] as usize;
                        ptr -= 1;
                        if max > 255 && len & 128 != 0 {
                            let external = len & 64 != 0;
                            require(ptr >= 120 && (!external || !layout[i].1))?;
                            len = (len & 63) * 256 + page[ptr] as usize;
                            ptr -= 1;
                            require(!external || len >= 20)?;
                        }
                        require(len <= max)?;
                        len
                    }
                };
                require(at + width <= end)?;
                values.push(Some(&page[at..at + width]));
                at += width;
            }
            if intkey {
                // InnoDB stores fixed-width integer keys in lexical sort order.
                let key = values[..nkey]
                    .iter()
                    .flatten()
                    .flat_map(|b| b.iter().copied())
                    .collect::<Vec<_>>();
                require(previous.as_ref().is_none_or(|prev| prev < &key))?;
                previous = Some(key);
            }
            let decode = |i: usize| values[i].map(|raw| fields[i].decode(raw, true)).transpose();
            db.append(&proj, |i| {
                if let Some(gate) = &gate
                    && i == gate.person
                    && !gate.matches(decode(gate.status)?.as_deref())
                {
                    return Ok(None);
                }
                decode(i)
            })?;
        }
        let next = be(page, 12, 4)?;
        if next == END {
            break;
        }
        page = get(next)?;
        require(be(page, 8, 4)? == n && be(page, 64, 2)? == 0)?;
    }
    db.notes.push("InnoDB 16 KiB 聚簇索引叶页，跳过删除标记，仅展示可验证的整数、定点小数与文本字段，未重放事务日志。".into());
    Ok(())
}
