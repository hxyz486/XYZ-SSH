//! Local CLI for agent tools. Only scan --save writes files.
#![forbid(unsafe_code)]
mod report;
mod request;

use request::{Format, Request};
use serde_json::{Value, json};
use std::{
    io::{self, Write},
    path::{Path, PathBuf},
    process::ExitCode,
    sync::atomic::AtomicBool,
};
use xyz_analysis::{
    archive::{self, Snapshot},
    image,
};

const VERSION: &str = env!("CARGO_PKG_VERSION");

struct Reply {
    data: Value,
    errors: Vec<Value>,
    code: u8,
}
impl Reply {
    fn ok(data: Value) -> Self {
        Self {
            data,
            errors: Vec::new(),
            code: 0,
        }
    }
    fn error(code: u8, kind: &str, path: Option<&Path>, message: &str) -> Self {
        Self {
            code,
            errors: vec![issue(kind, path, message)],
            data: json!({}),
        }
    }
    fn finish(mut self, cmd: Option<&str>) -> Value {
        self.data["version"] = json!(VERSION);
        self.data["schema_version"] = json!(1);
        self.data["command"] = json!(cmd);
        self.data["status"] = json!(match self.code {
            0 => "ok",
            4 => "partial",
            _ => "error",
        });
        self.data["errors"] = Value::Array(self.errors);
        self.data
    }
}
fn issue(kind: &str, path: Option<&Path>, message: &str) -> Value {
    json!({"code":kind,"input":path,"message":message})
}
fn local(input: &str) -> Result<PathBuf, String> {
    let path = std::path::absolute(input).map_err(|e| e.to_string())?;
    if !matches!(path.components().next(),Some(std::path::Component::Prefix(p)) if matches!(
        p.kind(),std::path::Prefix::Disk(_) | std::path::Prefix::VerbatimDisk(_)))
    {
        return Err("仅支持本机磁盘路径。".into());
    }
    Ok(path)
}
fn is_image(path: &Path) -> bool {
    path.extension()
        .is_some_and(|s| s.eq_ignore_ascii_case("e01"))
}
fn read_image(path: &Path) -> Result<Vec<Snapshot>, String> {
    if !is_image(path) || !path.is_file() {
        return Err("需要可读的本地首段 .E01 文件。".into());
    }
    image::scan(path, &AtomicBool::new(false))
}
fn save_verified(base: &Path, s: &Snapshot) -> Result<PathBuf, String> {
    let dir = archive::save(base, s)?;
    if archive::load(&dir)? != *s {
        return Err("归档回读结果不一致。".into());
    }
    Ok(dir)
}

fn scan(req: &Request) -> Reply {
    let base = match req.save.as_deref().map(local).transpose() {
        Ok(path) => path,
        Err(e) => return Reply::error(2, "invalid_request", None, &e),
    };
    let mut systems = Vec::new();
    let mut errors = Vec::new();
    let mut missing = false;
    let mut read = 0;
    let mut saved = 0;
    for input in &req.images {
        let snaps = match local(input).and_then(|path| read_image(&path)) {
            Ok(snaps) => snaps,
            Err(e) => {
                let kind = if e == image::NEED_READER {
                    missing = true;
                    "reader_unavailable"
                } else {
                    "image_error"
                };
                errors.push(issue(kind, Some(Path::new(input)), &e));
                continue;
            }
        };
        read += 1;
        for s in snaps {
            let dir = base
                .as_deref()
                .and_then(|base| match save_verified(base, &s) {
                    Ok(path) => {
                        saved += 1;
                        Some(path)
                    }
                    Err(e) => {
                        let mut failure = issue("save_error", Some(base), &e);
                        failure["system"] = json!(s.name);
                        failure["image"] = json!(input);
                        errors.push(failure);
                        None
                    }
                });
            systems.push(report::summary(&s, dir.as_deref()));
        }
    }
    let code = if errors.is_empty() {
        0
    } else if !systems.is_empty() {
        4
    } else if missing {
        5
    } else {
        3
    };
    Reply {
        code,
        errors,
        data: json!({"images_read":read,"saved":saved,"systems":systems}),
    }
}

fn list(path: &Path, req: &Request) -> Reply {
    if path.join("index.json").is_file() {
        return Reply::error(
            3,
            "archive_error",
            Some(path),
            "list 需要归档根目录。单次归档可用 summary 核验。",
        );
    }
    let catalog = match archive::catalog(path) {
        Ok(c) => c,
        Err(e) => return Reply::error(3, "archive_error", Some(path), &e),
    };
    let total = catalog.entries.len();
    if total == 0 && catalog.skipped > 0 {
        return Reply::error(
            3,
            "archive_error",
            Some(path),
            "没有可读取的归档索引，请检查目录和 index.json。",
        );
    }
    let items = catalog
        .entries
        .into_iter()
        .skip(req.offset)
        .take(req.limit)
        .map(|entry| json!(entry))
        .collect();
    let mut data = report::page(items, total, req);
    data["verified"] = json!(false);
    with_skipped(data, path, catalog.skipped)
}

fn with_skipped(mut data: Value, path: &Path, skipped: usize) -> Reply {
    data["skipped"] = json!(skipped);
    let mut result = Reply::ok(data);
    if skipped != 0 {
        result.code = 4;
        result.errors.push(issue(
            "archives_skipped",
            Some(path),
            "部分目录或索引不可读、超出批量上限或校验失败。请检查索引，并对列出的归档逐份运行 summary。",
        ));
    }
    result
}

fn inspect(req: &Request) -> Reply {
    let path = match local(&req.input) {
        Ok(p) => p,
        Err(e) => return Reply::error(3, "input_error", Some(Path::new(&req.input)), &e),
    };
    if req.command == "list" {
        return list(&path, req);
    }
    let mut systems = Vec::new();
    let mut skipped = 0;
    if req.command == "query" && is_image(&path) && !path.is_dir() {
        match read_image(&path) {
            Ok(snaps) => systems.extend(snaps.into_iter().map(|s| (None, s))),
            Err(e) if e == image::NEED_READER => {
                return Reply::error(5, "reader_unavailable", Some(&path), &e);
            }
            Err(e) => return Reply::error(3, "image_error", Some(&path), &e),
        }
    } else {
        let (records, n) = match archive::group(&path) {
            Ok(v) => v,
            Err(e) => return Reply::error(3, "archive_error", Some(&path), &e),
        };
        skipped = n;
        systems.extend(records.into_iter().map(|(p, s)| (Some(p), s)));
    }
    let mut data = if req.command == "summary" {
        let rows = systems
            .iter()
            .map(|(dir, s)| report::summary(s, dir.as_deref()))
            .collect::<Vec<_>>();
        json!({"systems":rows})
    } else {
        report::query(&systems, req)
    };
    data["systems_read"] = json!(systems.len());
    with_skipped(data, &path, skipped)
}

fn execute(req: &Request) -> Reply {
    match req.command.as_str() {
        "schema" => Reply::ok(request::schema()),
        "doctor" => {
            let mut r = match image::check_reader() {
                Ok(()) => Reply::ok(json!({})),
                Err(e) => Reply::error(5, "reader_unavailable", None, &e),
            };
            r.data["archives_ready"] = json!(true);
            r.data["e01_ready"] = json!(r.code == 0);
            r
        }
        "scan" => scan(req),
        "list" | "summary" | "query" => inspect(req),
        _ => Reply::error(2, "invalid_request", None, "未知命令。"),
    }
}

fn emit(mut out: impl Write, mut value: Value, lines: bool) -> io::Result<()> {
    let mut line = |v: &Value| -> io::Result<()> {
        serde_json::to_writer(&mut out, v)?;
        out.write_all(b"\n")
    };
    if lines {
        let items = value.as_object_mut().unwrap().remove("items");
        value["type"] = json!("meta");
        line(&value)?;
        if let Some(Value::Array(items)) = items {
            for item in items {
                line(&json!({"type":"item","item":item}))?
            }
        }
    } else {
        line(&value)?;
    }
    out.flush()
}

fn run() -> io::Result<u8> {
    let args = std::env::args_os()
        .skip(1)
        .map(|s| {
            s.into_string()
                .map_err(|_| "参数必须为有效 Unicode。".to_owned())
        })
        .collect::<Result<Vec<_>, _>>();
    if let Ok(args) = &args
        && args.len() == 1
    {
        match args[0].as_str() {
            "-h" | "--help" | "help" => {
                writeln!(io::stdout(), "{}", request::HELP)?;
                return Ok(0);
            }
            "-V" | "--version" => {
                writeln!(io::stdout(), "XYZ-SSH-CLI {VERSION}")?;
                return Ok(0);
            }
            _ => {}
        }
    }
    let req = args.and_then(request::parse);
    let reply = match &req {
        Ok(r) => execute(r),
        Err(e) => Reply::error(2, "invalid_request", None, e),
    };
    let code = reply.code;
    let value = reply.finish(req.as_ref().ok().map(|r| r.command.as_str()));
    emit(
        io::BufWriter::new(io::stdout().lock()),
        value,
        req.is_ok_and(|r| r.format == Format::Jsonl),
    )?;
    Ok(code)
}

fn main() -> ExitCode {
    ExitCode::from(match std::panic::catch_unwind(run) {
        Ok(Ok(code)) => code,
        Ok(Err(_)) => 6,
        Err(_) => {
            let error = Reply::error(7, "internal_error", None, "程序内部错误。");
            let _ = emit(io::stdout().lock(), error.finish(None), false);
            7
        }
    })
}
