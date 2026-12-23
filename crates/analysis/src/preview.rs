//! A disposable static preview of one explicitly selected HTML file.
//! Nothing in the document is interpreted as a resource address, CSS, or code.
use super::*;
use html5ever::tokenizer::{
    BufferQueue, CharacterTokens, EndTag, StartTag, TagToken, Token, TokenSink, TokenSinkResult,
    Tokenizer, states::RawKind,
};
use std::{
    cell::RefCell,
    io::{Read, Write},
    net::{Ipv4Addr, TcpListener, TcpStream},
    sync::Arc,
    thread::{self, JoinHandle},
};

const MAX_HTML: usize = MIB;
const MAX_OUTPUT: usize = 3 * MIB;

#[derive(Default)]
struct Page {
    text: String,
    suppress: Option<String>,
}
#[derive(Default)]
struct Renderer(RefCell<Page>);

impl TokenSink for Renderer {
    type Handle = ();
    fn process_token(&self, token: Token, _: u64) -> TokenSinkResult<()> {
        let mut page = self.0.borrow_mut();
        if page.text.len() > MAX_OUTPUT {
            return TokenSinkResult::Continue;
        }
        match token {
            TagToken(tag) => {
                let name = tag.name.as_ref();
                if let Some(block) = &page.suppress {
                    if tag.kind == EndTag && name == block {
                        page.suppress = None;
                    }
                    return TokenSinkResult::Continue;
                }
                if tag.kind == StartTag {
                    let raw = match name {
                        "script" => Some(RawKind::ScriptData),
                        "style" | "iframe" | "xmp" | "noembed" | "noframes" => {
                            Some(RawKind::Rawtext)
                        }
                        "textarea" | "title" => Some(RawKind::Rcdata),
                        _ => None,
                    };
                    if let Some(raw) = raw {
                        page.suppress = Some(name.into());
                        return TokenSinkResult::RawData(raw);
                    }
                }
                // The only markup emitted consists of exact names known here.
                // No attribute (including CSS, class, id and href) is copied.
                if matches!(
                    name,
                    "h1" | "h2"
                        | "h3"
                        | "h4"
                        | "h5"
                        | "h6"
                        | "p"
                        | "div"
                        | "section"
                        | "article"
                        | "nav"
                        | "aside"
                        | "header"
                        | "footer"
                        | "span"
                        | "time"
                        | "ol"
                        | "ul"
                        | "li"
                        | "dl"
                        | "dt"
                        | "dd"
                        | "small"
                        | "sub"
                        | "sup"
                        | "mark"
                        | "strong"
                        | "em"
                        | "del"
                        | "ins"
                        | "i"
                        | "b"
                        | "u"
                        | "s"
                        | "blockquote"
                        | "pre"
                        | "code"
                        | "kbd"
                        | "figure"
                        | "figcaption"
                        | "table"
                        | "thead"
                        | "tbody"
                        | "tfoot"
                        | "tr"
                        | "th"
                        | "td"
                        | "caption"
                        | "hr"
                        | "br"
                ) {
                    page.text.push('<');
                    if tag.kind == EndTag {
                        page.text.push('/');
                    }
                    page.text.push_str(name);
                    page.text.push('>');
                } else if name == "img" && tag.kind == StartTag {
                    page.text.push_str("<small>〔图片〕</small>");
                }
            }
            CharacterTokens(text) if page.suppress.is_none() => {
                for ch in text.chars() {
                    match ch {
                        '&' => page.text.push_str("&amp;"),
                        '<' => page.text.push_str("&lt;"),
                        '>' => page.text.push_str("&gt;"),
                        '\t' | '\r' | '\n' => page.text.push(ch),
                        _ if !bad_char(ch) => page.text.push(ch),
                        _ => {}
                    }
                }
            }
            _ => {}
        }
        TokenSinkResult::Continue
    }
}

fn render(source: &str) -> Result<String, String> {
    let input = BufferQueue::default();
    input.push_back(source.into());
    let tok = Tokenizer::new(Renderer::default(), Default::default());
    let _ = tok.feed(&input);
    tok.end();
    let text = tok.sink.0.into_inner().text;
    if text.len() > MAX_OUTPUT {
        return Err("静态页面内容超出预览限制".into());
    }
    Ok(text)
}

const CSS: &str = r#"
body { margin:0; background:#f7f6f3; color:#282723; font:16px/1.7 system-ui,sans-serif; overflow-wrap:anywhere }
body>header { padding:12px 4vw; background:#ece5dc; color:#714528; font-size:14px }
main { max-width:1000px; min-height:60vh; margin:28px auto; padding:24px 4vw; background:#fff; border:1px solid #e4e2dc; border-radius:10px; overflow:auto }
h1,h2,h3 { line-height:1.35 } table { border-collapse:collapse } th,td { border:1px solid #d6d3ca; padding:.4em .6em }
pre,code,kbd,th,blockquote { background:#f5f4f0 } pre,blockquote { padding:1em; white-space:pre-wrap } small { color:#777 }
"#;

fn response(text: &str, nonce: &str) -> String {
    let page = format!(
        r#"<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>XYZ-SSH 静态预览</title><style nonce="{nonce}">{CSS}</style></head><body><header>XYZ-SSH　静态预览　仅保留文本与基本排版，脚本、表单、链接、图片及原网页样式已停用。</header><main>{text}</main></body></html>"#
    );
    format!(
        "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\n\
        Content-Security-Policy: sandbox; default-src 'none'; style-src 'nonce-{nonce}'; script-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; connect-src 'none'\r\n\
        Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\n\
        Cross-Origin-Opener-Policy: same-origin\r\nCross-Origin-Resource-Policy: same-origin\r\n\
        Referrer-Policy: no-referrer\r\nX-DNS-Prefetch-Control: off\r\nConnection: close\r\n\r\n{page}",
        page.len()
    )
}

fn request_allowed(request: &[u8], host: &str, path: &str) -> bool {
    let Ok(header) = std::str::from_utf8(request) else {
        return false;
    };
    let Some((header, _)) = header.split_once("\r\n\r\n") else {
        return false;
    };
    let mut lines = header.split("\r\n");
    if lines.next() != Some(format!("GET {path} HTTP/1.1").as_str()) {
        return false;
    }
    let mut seen_host = false;
    for line in lines {
        let Some((key, value)) = line.split_once(':') else {
            return false;
        };
        if key.eq_ignore_ascii_case("host") {
            if seen_host || value.trim() != host {
                return false;
            }
            seen_host = true;
        }
        if key.eq_ignore_ascii_case("sec-fetch-site") && value.trim() == "cross-site" {
            return false;
        }
    }
    seen_host
}

fn serve(mut conn: TcpStream, host: &str, path: &str, body: &[u8], stop: &AtomicBool) {
    if conn
        .set_read_timeout(Some(Duration::from_millis(200)))
        .is_err()
        || conn
            .set_write_timeout(Some(Duration::from_millis(200)))
            .is_err()
    {
        return;
    }
    let mut buf = [0; 8192];
    let now = Instant::now();
    let mut end = 0;
    while end < buf.len() && now.elapsed() < Duration::from_secs(1) && !stop.load(Ordering::Relaxed)
    {
        let Ok(n) = conn.read(&mut buf[end..]) else {
            return;
        };
        if n == 0 {
            return;
        }
        let begin = end.saturating_sub(3);
        end += n;
        if buf[begin..end].windows(4).any(|w| w == b"\r\n\r\n") {
            break;
        }
    }
    if request_allowed(&buf[..end], host, path) {
        for chunk in body.chunks(32 * 1024) {
            if stop.load(Ordering::Relaxed) || conn.write_all(chunk).is_err() {
                break;
            }
        }
    } else {
        let _ = conn
            .write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
    }
}

/// Keep this handle alive while the local preview is visible. Dropping it
/// stops the listener and releases the in-memory document.
pub struct Preview {
    url: String,
    stop: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
}
impl Preview {
    pub fn url(&self) -> String {
        self.url.clone()
    }
}
impl Drop for Preview {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(worker) = self.worker.take() {
            worker.thread().unpark();
            let _ = worker.join();
        }
    }
}

fn unique() -> Result<String, String> {
    let mut data = [0; 16];
    getrandom::fill(&mut data).map_err(|_| "无法创建本机临时地址".to_string())?;
    Ok(format!("{:032x}", u128::from_le_bytes(data)))
}

/// Prepare one HTML snapshot in memory. This does not launch a browser, visit
/// the remote site, or request anything referenced in the remote document.
pub fn open(src: &dyn Source, path: &str) -> Result<Preview, String> {
    let Some(p) = norm_root(path).filter(|p| {
        !search::restricted_path(p)
            && matches!(
                leaf(p).to_ascii_lowercase().rsplit('.').next(),
                Some("html" | "htm")
            )
    }) else {
        return Err("请指定可读取的 .html 或 .htm 文件绝对路径".into());
    };
    src.validate_path(&p, false)
        .map_err(|_| "文件不存在、权限不足或路径包含链接".to_string())?;
    let bytes = src
        .read(&p, MAX_HTML + 1)
        .map_err(|_| "读取 HTML 文件失败".to_string())?;
    if bytes.len() > MAX_HTML || bytes.contains(&0) {
        return Err("预览仅支持不超过 1 MiB 的 UTF-8 HTML 文件".into());
    }
    let source =
        std::str::from_utf8(&bytes).map_err(|_| "预览仅支持 UTF-8 HTML 文件".to_string())?;
    let sanitized = render(source)?;
    let body = response(&sanitized, &unique()?);
    let path = format!("/{}.html", unique()?);
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).map_err(|e| e.to_string())?;
    listener.set_nonblocking(true).map_err(|e| e.to_string())?;
    let host = listener
        .local_addr()
        .map_err(|e| e.to_string())?
        .to_string();
    let url = format!("http://{host}{path}");
    let stop = Arc::new(AtomicBool::new(false));
    let canceled = stop.clone();
    let worker = thread::Builder::new()
        .name("xyz-preview".into())
        .spawn(move || {
            while !canceled.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((conn, addr)) if addr.ip().is_loopback() => {
                        serve(conn, &host, &path, body.as_bytes(), &canceled)
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        thread::park_timeout(Duration::from_millis(40))
                    }
                    Err(_) => break,
                    _ => {}
                }
            }
        })
        .map_err(|e| e.to_string())?;
    Ok(Preview {
        url,
        stop,
        worker: Some(worker),
    })
}
