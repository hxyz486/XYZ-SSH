//! Literal-only dump reader. The same tokenizer decodes SQLite schema declarations.
//! A malformed statement fails closed so values cannot shift into adjacent columns.
use super::{Database, LIMIT, MAX_COLUMNS, MAX_TABLES, Projection, Result, SHAPE, check_names};
use std::collections::BTreeMap;

pub struct Schema {
    pub name: String,
    pub columns: Vec<String>,
    pub rowid: Option<usize>,
    pub without_rowid: bool,
    comments: Vec<(String, String)>,
}
struct Tokens<'a> {
    src: &'a str,
    at: usize,
    mysql: bool,
}
impl<'a> Tokens<'a> {
    fn new(src: &'a str, mysql: bool) -> Self {
        Self { src, at: 0, mysql }
    }
    fn token(&mut self) -> Result<&'a str> {
        let bytes = self.src.as_bytes();
        while self.at < bytes.len() {
            let pos = self.at;
            let b = bytes[pos];
            self.at += 1;
            if b.is_ascii_whitespace() {
                continue;
            }
            if (b == b'-' && bytes.get(self.at) == Some(&b'-')) || (self.mysql && b == b'#') {
                self.at += bytes[self.at..]
                    .iter()
                    .position(|b| *b == b'\n')
                    .unwrap_or(bytes.len() - self.at);
                continue;
            }
            if b == b'/' && bytes.get(self.at) == Some(&b'*') {
                self.at += 1;
                let end = self.src[self.at..].find("*/").ok_or(SHAPE)?;
                let comment = &self.src[self.at..self.at + end];
                if comment.starts_with('!') {
                    let directive = comment
                        .trim_start_matches(|c: char| c == '!' || c.is_ascii_digit())
                        .trim()
                        .to_ascii_uppercase();
                    if directive.contains("NO_BACKSLASH_ESCAPES")
                        || directive.contains("ANSI_QUOTES")
                        || !(directive.starts_with("SET ")
                            || (directive.starts_with("ALTER TABLE ")
                                && (directive.ends_with("DISABLE KEYS")
                                    || directive.ends_with("ENABLE KEYS")))
                            || directive == "IF NOT EXISTS"
                            || directive.starts_with("DEFAULT CHARACTER SET "))
                    {
                        return Err(SHAPE.into());
                    }
                }
                self.at += end + 2;
                continue;
            }
            if matches!(b, b'\'' | b'"' | b'\x60' | b'[') {
                let delimiter = if b == b'[' { b']' } else { b };
                loop {
                    let current = *bytes.get(self.at).ok_or(SHAPE)?;
                    self.at += 1;
                    if current == delimiter {
                        if bytes.get(self.at) == Some(&delimiter) {
                            self.at += 1
                        } else {
                            break;
                        }
                    } else if current == b'\\' && self.mysql {
                        self.at += 1;
                    }
                }
            } else if !b"(),;".contains(&b) {
                while self.at < bytes.len() {
                    let c = bytes[self.at];
                    if c.is_ascii_whitespace() || b"(),;'\"\x60[".contains(&c) {
                        break;
                    }
                    self.at += 1;
                }
            }
            return self.src.get(pos..self.at).ok_or_else(|| SHAPE.into());
        }
        Ok("")
    }
    fn eat(&mut self, word: &str) -> Result<bool> {
        let at = self.at;
        let matched = self.token()?.eq_ignore_ascii_case(word);
        if !matched {
            self.at = at
        }
        Ok(matched)
    }
    fn expect(&mut self, word: &str) -> Result<()> {
        if self.eat(word)? {
            Ok(())
        } else {
            Err(SHAPE.into())
        }
    }
    fn end(&mut self) -> Result<()> {
        loop {
            match self.token()? {
                "" => return Err(SHAPE.into()),
                ";" => return Ok(()),
                _ => (),
            }
        }
    }
}
fn identifier(v: &str) -> Result<String> {
    match v.as_bytes().first() {
        Some(b'"' | b'\x60' | b'[' | b'\'') => {
            let delimiter = &v[v.len() - 1..];
            Ok(v[1..v.len() - 1].replace(&delimiter.repeat(2), delimiter))
        }
        Some(_)
            if v.chars()
                .all(|c| c.is_alphanumeric() || matches!(c, '_' | '$') || !c.is_ascii()) =>
        {
            Ok(v.to_string())
        }
        _ => Err(SHAPE.into()),
    }
}
fn column_list(t: &mut Tokens) -> Result<Vec<String>> {
    let mut names = Vec::new();
    loop {
        names.push(identifier(t.token()?)?);
        if names.len() > MAX_COLUMNS {
            return Err(SHAPE.into());
        }
        if t.eat(")")? {
            break;
        }
        t.expect(",")?;
    }
    check_names(&names)?;
    Ok(names)
}
fn declaration(t: &mut Tokens) -> Result<Schema> {
    if t.eat("IF")? {
        t.expect("NOT")?;
        t.expect("EXISTS")?
    }
    let name = identifier(t.token()?)?;
    t.expect("(")?;
    let mut columns = vec![];
    let mut integers = vec![];
    let mut rowid = None;
    let mut key = None;
    let mut comments = Vec::new();
    loop {
        let mut def = vec![];
        let mut depth = 0;
        let done = loop {
            let token = t.token()?;
            match token {
                "" | ";" => return Err(SHAPE.into()),
                "(" => depth += 1,
                ")" if depth == 0 => break true,
                "," if depth == 0 => break false,
                ")" => depth -= 1,
                _ => (),
            }
            if def.len() > 16384 {
                return Err(LIMIT.into());
            }
            def.push(token);
        };
        let first = def.first().ok_or(SHAPE)?.to_ascii_uppercase();
        let words: Vec<_> = def.iter().map(|w| w.to_ascii_uppercase()).collect();
        if (t.mysql || first != "KEY")
            && matches!(
                first.as_str(),
                "PRIMARY"
                    | "FOREIGN"
                    | "UNIQUE"
                    | "INDEX"
                    | "CONSTRAINT"
                    | "CHECK"
                    | "KEY"
                    | "FULLTEXT"
                    | "SPATIAL"
            )
        {
            if let Some(i) = words.windows(3).position(|a| a == ["PRIMARY", "KEY", "("])
                && words.get(i + 4).is_some_and(|c| c == ")")
            {
                key = Some(identifier(def[i + 3])?);
            }
        } else {
            if words.iter().skip(1).any(|w| w == "AS" || w == "GENERATED") {
                // VIRTUAL generated columns have no physical slot; STORED ones do.
                // Never project either form or calculate an expression.
                if t.mysql {
                    return Err(SHAPE.into());
                }
                if words.iter().any(|w| w == "STORED") {
                    columns.push(format!("secret_generated_{}", columns.len()));
                    integers.push(false);
                }
            } else {
                let int = words
                    .get(1)
                    .is_some_and(|w| w == "INTEGER" || w == "\"INTEGER\"");
                if int
                    && let Some(i) = words.windows(2).position(|w| w == ["PRIMARY", "KEY"])
                    && !words.get(i + 2).is_some_and(|w| w == "DESC")
                {
                    rowid = Some(columns.len())
                }
                let column = identifier(def[0])?;
                if t.mysql
                    && let Some((i, _)) = words
                        .iter()
                        .enumerate()
                        .skip(1)
                        .find(|(_, s)| *s == "COMMENT")
                    && let Some(&literal) = def.get(i + 1)
                    && literal.starts_with('\'')
                    && literal.len() <= 1026
                    && let Ok(Some(comment)) = value(literal)
                {
                    comments.push((column.clone(), comment));
                }
                columns.push(column);
                integers.push(int);
            }
        }
        if columns.len() > MAX_COLUMNS {
            return Err(LIMIT.into());
        }
        if done {
            break;
        }
    }
    if let Some(key) = key {
        rowid = columns
            .iter()
            .position(|c| c.eq_ignore_ascii_case(&key))
            .filter(|i| integers[*i]);
    }
    check_names(&columns)?;
    let mut without_rowid = false;
    loop {
        match t.token()?.to_ascii_uppercase().as_str() {
            "" if !t.mysql => break,
            ";" => break,
            "WITHOUT" => {
                t.expect("ROWID")?;
                without_rowid = true
            }
            "STRICT" | "," => (),
            "ENGINE" | "DEFAULT" | "CHARSET" | "COLLATE" | "COMMENT" | "AUTO_INCREMENT"
            | "ROW_FORMAT" => {
                t.end()?;
                break;
            }
            v if v.starts_with("ENGINE=")
                || v.starts_with("CHARSET=")
                || v.starts_with("COMMENT=") =>
            {
                t.end()?;
                break;
            }
            _ => return Err(SHAPE.into()),
        }
    }
    Ok(Schema {
        name,
        columns,
        rowid,
        without_rowid,
        comments,
    })
}
pub fn schema(src: &str) -> Result<Schema> {
    let mut t = Tokens::new(src, false);
    t.expect("CREATE")?;
    t.expect("TABLE")?;
    declaration(&mut t)
}
fn value(token: &str) -> Result<Option<String>> {
    if token.eq_ignore_ascii_case("null") {
        return Ok(None);
    }
    if token.starts_with(['\'', '"']) {
        let delim = token.chars().next().ok_or(SHAPE)?;
        let mut chars = token[1..token.len() - 1].chars();
        let mut result = String::new();
        while let Some(c) = chars.next() {
            result.push(if c == '\\' {
                match chars.next().ok_or(SHAPE)? {
                    '0' => '\0',
                    'n' => '\n',
                    'r' => '\r',
                    't' => '\t',
                    'b' => '\x08',
                    'Z' => '\x1a',
                    x @ ('\\' | '\'' | '"') => x,
                    _ => return Err(SHAPE.into()),
                }
            } else if c == delim {
                if chars.next() != Some(delim) {
                    return Err(SHAPE.into());
                }
                delim
            } else {
                c
            })
        }
        Ok(Some(result))
    } else if token.starts_with("0x") && token[2..].bytes().all(|b| b.is_ascii_hexdigit()) {
        Ok(Some(format!("二进制 · {} 字节", (token.len() - 2) / 2)))
    } else if token.eq_ignore_ascii_case("true")
        || token.eq_ignore_ascii_case("false")
        || token.parse::<f64>().is_ok_and(f64::is_finite)
    {
        Ok(Some(token.to_string()))
    } else {
        Err("备份含非常量值，未执行表达式。".into())
    }
}
struct State {
    columns: Vec<String>,
    projection: Option<Projection>,
    declared: bool,
}
pub fn dump(src: &[u8], db: &mut Database) -> Result<()> {
    let mut t = Tokens::new(
        std::str::from_utf8(src).map_err(|_| "SQL 备份需要 UTF-8 编码。")?,
        true,
    );
    let mut defs = BTreeMap::<String, State>::new();
    loop {
        let word = t.token()?.to_ascii_uppercase();
        match word.as_str() {
            "" => break,
            ";" => continue,
            "SET" | "LOCK" | "UNLOCK" | "START" | "BEGIN" | "COMMIT" | "END" | "PRAGMA"
            | "SAVEPOINT" | "RELEASE" => {
                let pos = t.at;
                t.end()?;
                if word == "SET" {
                    let mode = t.src[pos..t.at].to_ascii_uppercase();
                    if mode.contains("ANSI_QUOTES") || mode.contains("NO_BACKSLASH_ESCAPES") {
                        return Err(SHAPE.into());
                    }
                }
            }
            "USE" if defs.is_empty() => t.end()?,
            "DROP" => {
                t.expect("TABLE")?;
                if t.eat("IF")? {
                    t.expect("EXISTS")?
                }
                if defs.contains_key(&identifier(t.token()?)?) {
                    return Err(SHAPE.into());
                }
                t.expect(";")?;
            }
            "CREATE" => {
                if t.eat("DATABASE")? && defs.is_empty() {
                    t.end()?;
                    continue;
                }
                let _ = t.eat("UNIQUE")?;
                if t.eat("INDEX")? {
                    t.end()?;
                    continue;
                }
                t.expect("TABLE")?;
                let schema = declaration(&mut t)?;
                if defs.contains_key(&schema.name) {
                    return Err(SHAPE.into());
                }
                let projection = db.create(&schema.name, &schema.columns)?;
                for (name, comment) in schema.comments {
                    db.annotate(&schema.name, &name, &comment);
                }
                defs.insert(
                    schema.name,
                    State {
                        columns: schema.columns,
                        projection,
                        declared: true,
                    },
                );
            }
            "INSERT" | "REPLACE" => {
                let _ = t.eat("IGNORE")?;
                t.expect("INTO")?;
                let name = identifier(t.token()?)?;
                let explicit = t.eat("(")?;
                let keys = if explicit {
                    column_list(&mut t)?
                } else {
                    defs.get(&name)
                        .filter(|d| d.declared)
                        .ok_or(SHAPE)?
                        .columns
                        .clone()
                };
                if !defs.contains_key(&name) {
                    let projection = db.create(&name, &keys)?;
                    defs.insert(
                        name.clone(),
                        State {
                            columns: keys.clone(),
                            projection,
                            declared: false,
                        },
                    );
                }
                let state = defs.get(&name).ok_or(SHAPE)?;
                let mut positions = vec![None; state.columns.len()];
                for (k, col) in keys.iter().enumerate() {
                    let index = state
                        .columns
                        .iter()
                        .position(|c| c.eq_ignore_ascii_case(col))
                        .ok_or(SHAPE)?;
                    positions[index] = Some(k);
                }
                if !t.eat("VALUES")? {
                    t.expect("VALUE")?
                }
                loop {
                    t.expect("(")?;
                    let mut raw = Vec::with_capacity(keys.len());
                    for i in 0..keys.len() {
                        if i > 0 {
                            t.expect(",")?
                        }
                        let token = t.token()?;
                        if matches!(token, "" | "," | "(" | ")" | ";") {
                            return Err(SHAPE.into());
                        }
                        raw.push(token);
                    }
                    t.expect(")")?;
                    if let Some(p) = &state.projection {
                        db.append(p, |j| match positions[j] {
                            Some(i) => value(raw[i]),
                            None => Ok(None),
                        })?;
                    }
                    if !t.eat(",")? {
                        break;
                    }
                }
                t.expect(";")?;
            }
            _ => return Err("SQL 备份包含不支持的语句，未执行任何 SQL。".into()),
        }
        if defs.len() > MAX_TABLES {
            return Err(LIMIT.into());
        }
    }
    db.notes.push(
        "按备份中的 INSERT / REPLACE 记录顺序展示，未执行 SQL，未包含的列显示为 NULL。".to_owned(),
    );
    Ok(())
}
