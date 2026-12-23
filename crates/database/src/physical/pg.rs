//! PostgreSQL 14, ordinary x86-64 heap segments, standard 8 KiB page size.
use super::*;
use std::collections::{BTreeMap, HashMap, HashSet};

const PAGE: usize = 8192;

// PostgreSQL numeric.c stores base-10000 groups, a signed exponent and a
// decimal display scale. Convert directly to decimal text to preserve cents.
fn numeric(raw: &[u8]) -> Result<String> {
    require(raw.len().is_multiple_of(2))?;
    let head = le(raw, 0, 2)?;
    let (negative, scale, weight, skip) = match head & 0xc000 {
        0xc000 => {
            return match head {
                0xc000 if matches!(raw.len(), 2 | 4) => Ok("NaN".into()),
                0xd000 if raw.len() == 2 => Ok("Infinity".into()),
                0xf000 if raw.len() == 2 => Ok("-Infinity".into()),
                _ => Err(INVALID.into()),
            };
        }
        0x8000 => (
            head & 0x2000 != 0,
            (head >> 7) & 63,
            (head & 63) as i32 - if head & 64 == 0 { 0 } else { 64 },
            2,
        ),
        _ => (
            head & 0x4000 != 0,
            head & 0x3fff,
            le(raw, 2, 2)? as i16 as i32,
            4,
        ),
    };
    let groups = raw[skip..].as_chunks::<2>().0;
    let weight = if groups.is_empty() { 0 } else { weight };
    let decimals = scale.div_ceil(4) as i32;
    require(groups.len() as i32 <= weight + 1 + decimals)?;
    if (weight + 1).max(0) * 4 + scale as i32 > 65_530 {
        return Ok("长文本 · 超出 64 KiB 显示限制".into());
    }
    let mut text = String::new();
    if negative && !groups.is_empty() {
        text.push('-');
    }
    for exponent in (-decimals..=weight.max(0)).rev() {
        if exponent == -1 {
            text.push('.');
        }
        let digit = if exponent > weight {
            0
        } else {
            groups
                .get((weight - exponent) as usize)
                .map(|g| u16::from_le_bytes(*g))
                .unwrap_or(0)
        };
        require(digit < 10_000)?;
        if exponent == weight.max(0) {
            text.push_str(&digit.to_string());
        } else {
            text.push_str(&format!("{digit:04}"));
        }
    }
    let extra = decimals as usize * 4 - scale;
    require(text[text.len() - extra..].bytes().all(|b| b == b'0'))?;
    text.truncate(text.len() - extra);
    Ok(text)
}

fn records(bytes: &[u8], mut visit: impl FnMut(&[u8], usize) -> Result<()>) -> Result<()> {
    require(bytes.len().is_multiple_of(PAGE))?;
    for page in bytes.as_chunks::<PAGE>().0 {
        if page[..24].iter().all(|v| *v == 0) {
            continue;
        }
        let low = le(page, 12, 2)?;
        let high = le(page, 14, 2)?;
        let special = le(page, 16, 2)?;
        require(
            low >= 24
                && low <= high
                && high <= special
                && special == PAGE
                && low % 4 == 0
                && le(page, 18, 2)? == 8196,
        )?;
        let mut intervals = Vec::new();
        for p in (24..low).step_by(4) {
            let lp = le(page, p, 4)?;
            if (lp >> 15) & 3 != 1 {
                continue;
            }
            let offset = lp & 32767;
            let len = lp >> 17;
            require(offset >= high && offset + len <= special && len >= 23)?;
            intervals.push((offset, offset + len));
            let tuple = &page[offset..offset + len];
            let flags = le(tuple, 20, 2)?;
            if (flags & 0x0300) == 0x0200 || le(tuple, 4, 4)? != 0 && flags & 0x0880 == 0 {
                continue;
            }
            let pos = tuple[22] as usize;
            require((24..=tuple.len()).contains(&pos) && pos.is_multiple_of(8))?;
            visit(tuple, pos)?;
        }
        intervals.sort_unstable();
        require(intervals.windows(2).all(|p| p[0].1 <= p[1].0))?;
    }
    Ok(())
}

fn name(record: &[u8]) -> Result<String> {
    let raw = bytes_at(record, 4, 64)?
        .split(|b| *b == 0)
        .next()
        .ok_or(INVALID)?;
    let text = utf8(raw)?;
    require(
        !text.is_empty()
            && text
                .chars()
                .all(|c| c.is_alphanumeric() || matches!(c, '_' | '$' | '-')),
    )?;
    Ok(text)
}
struct Rel {
    name: String,
    file: usize,
    count: usize,
    fields: BTreeMap<usize, Col>,
    valid: bool,
}
struct Col {
    name: String,
    oid: usize,
    length: i16,
    align: usize,
}
impl Col {
    fn supported(&self) -> bool {
        !self.name.is_empty()
            && matches!(
                (self.oid, self.length),
                (16, 1)
                    | (20, 8)
                    | (21, 2)
                    | (23 | 26 | 700 | 1082, 4)
                    | (701 | 1114 | 1184, 8)
                    | (25 | 1042 | 1043 | 1700, -1)
            )
    }
    fn value(&self, b: &[u8]) -> Result<String> {
        let text = match self.oid {
            16 => {
                require(b[0] <= 1)?;
                (b[0] == 1).to_string()
            }
            20 | 21 | 23 => signed(b)?.to_string(),
            26 => le(b, 0, 4)?.to_string(),
            700 => f32::from_le_bytes(b.try_into().map_err(|_| INVALID)?).to_string(),
            701 => f64::from_le_bytes(b.try_into().map_err(|_| INVALID)?).to_string(),
            1082 => {
                let days = signed(b)?;
                let epoch = chrono::NaiveDate::from_ymd_opt(2000, 1, 1).ok_or(INVALID)?;
                let diff = chrono::TimeDelta::try_days(days).ok_or(INVALID)?;
                epoch.checked_add_signed(diff).ok_or(INVALID)?.to_string()
            }
            1114 | 1184 => {
                let micros = signed(b)?.checked_add(946684800000000).ok_or(INVALID)?;
                let date = chrono::DateTime::from_timestamp_micros(micros).ok_or(INVALID)?;
                format!(
                    "{}{}",
                    date.naive_utc(),
                    if self.oid == 1184 { " UTC" } else { "" }
                )
            }
            25 | 1042 | 1043 => utf8(b)?,
            1700 => numeric(b)?,
            _ => return Err(INVALID.into()),
        };
        Ok(text)
    }
}

fn table(db: &mut Database, rel: &Rel, bytes: &[u8]) -> Result<()> {
    require(rel.valid && rel.fields.len() == rel.count)?;
    let fields = rel.fields.values().collect::<Vec<_>>();
    let names = fields
        .iter()
        .enumerate()
        .map(|(i, c)| {
            if c.supported() {
                c.name.clone()
            } else {
                format!("secret_unavailable_{i}")
            }
        })
        .collect::<Vec<_>>();
    let Some(proj) = db.create(&rel.name, &names)? else {
        return Ok(());
    };
    let mut projected = vec![false; fields.len()];
    for &index in &proj.indices {
        projected[index] = true;
    }
    records(bytes, |tuple, mut pos| {
        let count = le(tuple, 18, 2)? & 2047;
        let nulls = tuple[20] & 1 != 0;
        require((1..=fields.len()).contains(&count) && (!nulls || pos >= 23 + count.div_ceil(8)))?;
        let mut values = vec![None; fields.len()];
        for (i, col) in fields.iter().enumerate().take(count) {
            if nulls && tuple[23 + i / 8] & (1 << (i % 8)) == 0 {
                values[i] = None;
                continue;
            }
            if col.length > 0 || *tuple.get(pos).ok_or(INVALID)? == 0 {
                pos = pos.next_multiple_of(col.align);
            }
            let (raw, next) = if col.length > 0 {
                let n = col.length as usize;
                (Some(bytes_at(tuple, pos, n)?), pos + n)
            } else {
                let first = *tuple.get(pos).ok_or(INVALID)?;
                match first {
                    1 => {
                        require(bytes_at(tuple, pos, 18)?[1] == 18)?;
                        (None, pos + 18)
                    }
                    v if v & 1 != 0 => {
                        let n = (v >> 1) as usize;
                        (Some(bytes_at(tuple, pos + 1, n - 1)?), pos + n)
                    }
                    _ => {
                        let n = le(tuple, pos, 4)? >> 2;
                        require(n >= 4 && pos + n <= tuple.len())?;
                        (
                            if first & 2 == 0 {
                                Some(&tuple[pos + 4..pos + n])
                            } else {
                                None
                            },
                            pos + n,
                        )
                    }
                }
            };
            if projected[i] {
                values[i] = Some(if let Some(raw) = raw {
                    col.value(raw)?
                } else {
                    "压缩或外部字段".into()
                });
            }
            pos = next;
        }
        require(pos == tuple.len())?;
        db.append(&proj, |i| {
            Ok(if i >= count {
                Some("未存储".into())
            } else {
                values[i].take()
            })
        })
    })
}

pub(super) fn load(
    path: &str,
    selected: Vec<u8>,
    read: &mut Reader,
    db: &mut Database,
) -> Result<()> {
    let (root, no) = path.rsplit_once('/').ok_or(INVALID)?;
    let (cluster, oid) = root.rsplit_once("/base/").ok_or(INVALID)?;
    require(oid.parse::<u32>().is_ok_and(|v| v > 0))?;
    let version = bounded(read, &format!("{root}/PG_VERSION"), 32)
        .or_else(|_| bounded(read, &format!("{cluster}/PG_VERSION"), 32))?;
    if utf8(&version)?.trim() != "14" {
        return Err("物理表支持 PostgreSQL 14 的标准 8 KiB 堆页。".into());
    }
    let no = no.parse::<usize>().map_err(|_| INVALID)?;
    let catalog = matches!(no, 1259 | 1249);
    let mut selected = Some(selected);
    let class = if no == 1259 {
        selected.take().ok_or(INVALID)?
    } else {
        bounded(read, &format!("{root}/1259"), 12 * MIB)?
    };
    let attrs = if no == 1249 {
        selected.take().ok_or(INVALID)?
    } else {
        bounded(read, &format!("{root}/1249"), 12 * MIB)?
    };
    require(class.len() <= 12 * MIB && attrs.len() <= 12 * MIB)?;
    let mut relations = BTreeMap::new();
    let mut files = HashSet::new();
    let mut table_counts = HashMap::new();
    records(&class, |tuple, pos| {
        let r = &tuple[pos..];
        if r.len() < 118 || r[115] != b'r' {
            return Ok(());
        }
        let ns = le(r, 68, 4)?;
        if ns != 2200 && ns < 16384 {
            return Ok(());
        }
        let file = le(r, 88, 4)?;
        if file < 16384 || !catalog && file != no {
            return Ok(());
        }
        let Ok(mut table) = name(r) else {
            return Ok(());
        };
        if privacy::table(&table) || table.starts_with("pg_") {
            return Ok(());
        }
        if ns != 2200 {
            table = format!("schema_{ns}.{table}")
        }
        let count = le(r, 116, 2)?;
        if !(1..=super::super::MAX_COLUMNS).contains(&count) {
            return Ok(());
        }
        let oid = le(r, 0, 4)?;
        require(relations.len() < 4096 && files.insert(file) && !relations.contains_key(&oid))?;
        *table_counts.entry(table.clone()).or_insert(0usize) += 1;
        relations.insert(
            oid,
            Rel {
                name: table,
                file,
                count,
                fields: BTreeMap::new(),
                valid: true,
            },
        );
        Ok(())
    })?;
    drop(class);
    records(&attrs, |tuple, pos| {
        let r = &tuple[pos..];
        if r.len() < 102 {
            return Ok(());
        }
        let Some(rel) = relations.get_mut(&le(r, 0, 4)?) else {
            return Ok(());
        };
        let column = le(r, 78, 2)? as i16;
        if column < 1 {
            return Ok(());
        }
        let column = column as usize;
        let align = match r[93] {
            b'c' => 1,
            b's' => 2,
            b'i' => 4,
            b'd' => 8,
            _ => 0,
        };
        let length = le(r, 76, 2)? as i16;
        if column > rel.count
            || rel.fields.contains_key(&column)
            || align == 0
            || (length != -1 && length <= 0)
        {
            rel.valid = false;
            return Ok(());
        }
        let name = if r[101] != 0 {
            String::new()
        } else {
            name(r).unwrap_or_default()
        };
        rel.fields.insert(
            column,
            Col {
                name,
                oid: le(r, 68, 4)?,
                length,
                align,
            },
        );
        Ok(())
    })?;
    drop(attrs);
    let mut remaining = FILE_LIMIT;
    let mut skipped = 0;
    let mut ordered: Vec<_> = relations.values().collect();
    let preferred = [
        "projects",
        "users",
        "namespaces",
        "issues",
        "merge_requests",
        "notes",
        "events",
        "orders",
        "shipments",
    ];
    ordered.sort_by_key(|r| preferred.iter().position(|s| *s == r.name).unwrap_or(100));
    for (i, rel) in ordered.into_iter().enumerate() {
        if i >= 96
            || remaining == 0
            || table_counts[&rel.name] != 1
            || !rel.valid
            || rel.fields.len() != rel.count
        {
            skipped += 1;
            continue;
        }
        let data = if catalog {
            let result = read(&format!("{root}/{}", rel.file), remaining + 1);
            let Ok(data) = result else {
                skipped += 1;
                continue;
            };
            let over = data.len() > remaining;
            remaining = remaining.saturating_sub(data.len());
            if over {
                skipped += 1;
                continue;
            }
            data
        } else {
            selected.take().ok_or(INVALID)?
        };
        let (cells, used) = (db.cells, db.used);
        if let Err(error) = table(db, rel, &data) {
            if !catalog {
                return Err(error);
            }
            db.tables.remove(&rel.name);
            db.cells = cells;
            db.used = used;
            skipped += 1;
        }
    }
    db.notes.push("PostgreSQL 14 标准 8 KiB 堆页，仅依据首段元组标志筛选。未重放事务日志、核验事务可见性或解压外部字段。".into());
    if skipped > 0 {
        db.notes.push(format!(
            "有 {skipped} 张表未读取，可能缺少配套文件、布局不支持或超出 96 张表与 96 MiB 范围。"
        ))
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_postgres_decimal_values() {
        let decode = |words: &[u16]| {
            numeric(
                &words
                    .iter()
                    .flat_map(|n| n.to_le_bytes())
                    .collect::<Vec<_>>(),
            )
        };
        assert_eq!(decode(&[0x8100, 999, 9900]).unwrap(), "999.99");
        assert_eq!(decode(&[0xa17f, 100]).unwrap(), "-0.01");
        assert_eq!(decode(&[0x8100]).unwrap(), "0.00");
        assert_eq!(decode(&[0x4002, 1, 12, 3456, 7800]).unwrap(), "-123456.78");
        assert_eq!(decode(&[0xc000]).unwrap(), "NaN");
        assert!(decode(&[0x8100, 42, 9876]).is_err());
        assert!(decode(&[0x8100, 10000]).is_err());
        assert!(decode(&[0x8100, 1, 2, 3]).is_err());
    }
}
