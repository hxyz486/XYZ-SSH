use super::{Database, LIMIT, MAX_COLUMNS, Result, SHAPE, Value};
use std::{borrow::Cow, collections::BTreeSet};

pub fn spreadsheet(s: &str) -> Cow<'_, [u8]> {
    let trimmed = s.trim_start_matches(|c: char| c.is_whitespace() || c == '\u{feff}');
    if trimmed.starts_with(['=', '+', '-', '@', '＝', '＋', '－', '＠'])
        && trimmed.parse::<f64>().is_err()
    {
        Cow::Owned(format!("'{s}").into_bytes())
    } else {
        Cow::Borrowed(s.as_bytes())
    }
}
fn stem(name: &str) -> &str {
    name.rsplit_once('.')
        .map(|p| p.0)
        .filter(|s| !s.is_empty())
        .unwrap_or("data")
}

pub fn csv(name: &str, bytes: &[u8], tsv: bool, db: &mut Database) -> Result<()> {
    let mut reader = csv::ReaderBuilder::new()
        .has_headers(true)
        .delimiter(if tsv { b'\t' } else { b',' })
        .from_reader(bytes);
    let headers: Vec<_> = reader
        .headers()
        .map_err(|_| SHAPE)?
        .iter()
        .map(|s| s.trim().to_string())
        .collect();
    if let Some(proj) = db.create(stem(name), &headers)? {
        for record in reader.records() {
            let record = record.map_err(|_| "列数不一致或文本不是 UTF-8。")?;
            db.append(&proj, |i| Ok(Some(record[i].to_string())))?;
        }
    }
    Ok(())
}

pub fn json(name: &str, bytes: &[u8], lines: bool, db: &mut Database) -> Result<()> {
    const BAD: &str = "JSON 应为对象数组、按表名分组的对象数组或逐行对象。";
    if bytes.len() > 16 * 1024 * 1024 {
        return Err(LIMIT.into());
    }
    let v = if lines {
        let rows = serde_json::Deserializer::from_slice(bytes)
            .into_iter::<Value>()
            .collect::<std::result::Result<Vec<_>, _>>()
            .map_err(|_| BAD)?;
        Value::Array(rows)
    } else {
        serde_json::from_slice(bytes).map_err(|_| BAD)?
    };
    let mut add = |name: &str, rows: &[Value]| -> Result<()> {
        let mut fields = BTreeSet::new();
        for row in rows {
            for key in row.as_object().ok_or(BAD)?.keys() {
                fields.insert(key.clone());
                if fields.len() > MAX_COLUMNS {
                    return Err(SHAPE.into());
                }
            }
        }
        if fields.is_empty() {
            return Ok(());
        }
        let names = fields.into_iter().collect::<Vec<_>>();
        if let Some(proj) = db.create(name, &names)? {
            for row in rows {
                db.append(&proj, |i| {
                    Ok(match &row[&names[i]] {
                        Value::Null => None,
                        Value::String(s) => Some(s.clone()),
                        v @ Value::Bool(_) | v @ Value::Number(_) => Some(v.to_string()),
                        Value::Array(_) | Value::Object(_) => Some("复合数据".into()),
                    })
                })?
            }
        }
        Ok(())
    };
    match &v {
        Value::Array(a) => add(stem(name), a)?,
        Value::Object(map) if map.values().all(Value::is_array) => {
            for (name, value) in map {
                add(name, value.as_array().ok_or(BAD)?)?
            }
        }
        Value::Object(_) => add(stem(name), std::slice::from_ref(&v))?,
        _ => return Err(BAD.into()),
    }
    Ok(())
}
