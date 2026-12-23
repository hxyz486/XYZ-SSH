use super::*;
use encoding_rs::{Encoding, GBK, UTF_8, UTF_16BE, UTF_16LE};
const MAX: usize = 1 << 20;
fn parent(p: &str) -> String {
    p.trim_end_matches('/')
        .rsplit_once('/')
        .map(|(v, _)| v)
        .filter(|s| !s.is_empty())
        .unwrap_or("/")
        .into()
}
fn join(folder: &str, leaf: &str) -> Result<String, String> {
    if leaf.is_empty()
        || matches!(leaf, "." | "..")
        || leaf.contains(['\\', '/'])
        || leaf.chars().any(char::is_control)
    {
        return Err("请填写有效文件名".into());
    }
    Ok(format!("{}/{}", folder.trim_end_matches('/'), leaf))
}
fn encoding(b: &[u8]) -> (&'static Encoding, usize) {
    Encoding::for_bom(b).unwrap_or_else(|| {
        if std::str::from_utf8(b).is_ok() {
            (UTF_8, 0)
        } else {
            (GBK, 0)
        }
    })
}
fn decode(b: &[u8]) -> (String, bool) {
    let (enc, n) = encoding(b);
    if let Some(v) = enc.decode_without_bom_handling_and_without_replacement(&b[n..])
        && !v.contains('\0')
        && !v
            .chars()
            .any(|c| c.is_control() && !matches!(c, '\n' | '\t' | '\r'))
    {
        let lf = v.replace("\r\n", "\n");
        let mixed = lf.contains('\r') || v.contains("\r\n") && v.replace("\r\n", "").contains('\n');
        return (lf, !mixed);
    }
    let mut s = String::from("二进制摘要　前 4 KiB\n");
    for (i, line) in b.chunks(16).take(256).enumerate() {
        s.push_str(&format!("{:08X}    ", i * 16));
        for x in line {
            s.push_str(&format!("{x:02X} "))
        }
        s.push('\n')
    }
    (s, false)
}
fn encode(text: &str, b: &[u8]) -> Result<Vec<u8>, String> {
    let (enc, n) = encoding(b);
    let mut out = b[..n].to_vec();
    let raw = enc.decode_without_bom_handling(&b[n..]).0;
    let lf = text.replace("\r\n", "\n");
    let v = if raw.contains("\r\n") {
        lf.replace('\n', "\r\n")
    } else {
        lf
    };
    if enc == UTF_16LE || enc == UTF_16BE {
        for u in v.encode_utf16() {
            out.extend(if enc == UTF_16LE {
                u.to_le_bytes()
            } else {
                u.to_be_bytes()
            })
        }
    } else {
        let (data, _, loss) = enc.encode(&v);
        if loss {
            return Err("原编码无法无损表示这些字符".into());
        }
        out.extend_from_slice(&data)
    }
    if out.len() > MAX {
        return Err("编辑上限为 1 MiB".into());
    }
    Ok(out)
}
fn size_str(n: u64) -> String {
    if n < 1024 {
        format!("{n} B")
    } else if n < 1048576 {
        format!("{:.1} KiB", n as f64 / 1024.)
    } else {
        format!("{:.1} MiB", n as f64 / 1048576.)
    }
}
fn reset(s: &mut Session, w: &mut Window, c: &mut Cx) {
    s.edit_path.clear();
    s.editing = false;
    s.original.clear();
    s.baseline.clear();
    s.writable = false;
    s.picture = None;
    s.action = FileAction::None;
    s.editor = c.new(|cx| TextareaState::new(w, cx));
}
fn refresh(s: &mut Session, dir: String, items: Vec<Entry>, w: &mut Window, c: &mut Cx) {
    s.dir = dir;
    s.entries = items;
    s.file_page = 0;
    s.selected = None;
    s.action = FileAction::None;
    set(&s.f["dir"], s.dir.clone(), w, c);
    set(&s.f["filter"], "", w, c)
}
impl Workspace {
    pub fn list(&mut self, dir: String) {
        let s = self.tab();
        if s.listing || s.writing {
            return;
        }
        let Some(r) = s.remote.clone() else {
            self.notice = "尚未建立 SFTP 会话".into();
            return;
        };
        let id = s.id;
        s.listing = true;
        s.file_msg = "正在打开目录…".into();
        self.background(
            id,
            move || {
                let path = if dir.is_empty() { r.home()? } else { dir };
                anyhow::ensure!(
                    path.starts_with('/') && !path.split('/').any(|part| part == ".."),
                    "请使用绝对路径"
                );
                let items = r.list(&path)?;
                Ok::<_, anyhow::Error>((path, items))
            },
            |s, result, w, c| {
                s.listing = false;
                match result {
                    Ok((dir, entries)) => {
                        s.file_msg.clear();
                        refresh(s, dir, entries, w, c)
                    }
                    Err(e) => s.file_msg = e.to_string(),
                }
            },
        )
    }
    pub fn locate(&mut self, path: &str, w: &mut Window, c: &mut Cx) {
        set(&self.cur().f["find"], "", w, c);
        self.tab().page = "远程文件";
        self.tab().editing = false;
        self.list(parent(path))
    }
    fn open_file(&mut self, path: String) {
        let s = self.tab();
        if s.writing || s.listing {
            return;
        }
        if !s.edit_path.is_empty() {
            s.editing = true;
            s.file_msg = "请先关闭原预览，未保存的草稿将保留。".into();
            return;
        }
        let Some(r) = s.remote.clone() else { return };
        s.writing = true;
        s.action = FileAction::None;
        s.file_msg = "正在读取文件…".into();
        let id = s.id;
        self.background(
            id,
            move || {
                let m = r.stat(&path)?;
                let b = r.read(
                    &path,
                    if m.size > MAX as u64 {
                        256 * 1024
                    } else {
                        MAX + 1
                    },
                )?;
                Ok::<_, anyhow::Error>((m, b))
            },
            |s, res, w, c| {
                s.writing = false;
                match res {
                    Err(e) => s.file_msg = e.to_string(),
                    Ok((m, b)) => {
                        let complete = b.len() == m.size as usize && b.len() <= MAX;
                        let fmt = if b.starts_with(b"\x89PNG\r\n\x1a\n") {
                            Some(ImageFormat::Png)
                        } else if b.starts_with(&[255, 216, 255]) {
                            Some(ImageFormat::Jpeg)
                        } else {
                            None
                        };
                        reset(s, w, c);
                        s.edit_path = m.path;
                        s.editing = true;
                        if let Some(fmt) = fmt.filter(|_| complete) {
                            s.picture = Some(Arc::new(Image::from_bytes(fmt, b)));
                            s.file_msg = "图片预览".into();
                            return;
                        }
                        let (text, editable) = decode(&b);
                        s.writable = complete
                            && editable
                            && m.mode & 0o7000 == 0
                            && encode(&text, &b).is_ok_and(|v| v == b);
                        s.file_msg = if s.writable {
                            format!("可编辑　{}　保存会写入服务器", encoding(&b).0.name())
                        } else if !complete {
                            "文件较大，仅预览开头".into()
                        } else {
                            "只读预览".into()
                        };
                        s.editor =
                            c.new(|cx| TextareaState::new(w, cx).default_value(text.clone()));
                        c.subscribe(&s.editor, |_, _, event: &InputEvent, c| {
                            if matches!(event, InputEvent::Change) {
                                c.notify();
                            }
                        })
                        .detach();
                        s.original = b;
                        s.baseline = text;
                        set(&s.f["filefind"], "", w, c)
                    }
                }
            },
        )
    }
    fn mutate(&mut self, op: impl FnOnce(&Remote) -> anyhow::Result<()> + Send + 'static) {
        let s = self.tab();
        if s.writing || s.listing {
            return;
        }
        let Some(r) = s.remote.clone() else { return };
        let dir = s.dir.clone();
        let id = s.id;
        s.writing = true;
        s.action = FileAction::None;
        s.file_msg = "处理中…".into();
        self.background(
            id,
            move || {
                op(&r)?;
                Ok::<_, anyhow::Error>((dir.clone(), r.list(&dir)))
            },
            |s, res, w, c| {
                s.writing = false;
                match res {
                    Err(e) => s.file_msg = e.to_string(),
                    Ok((p, Ok(entries))) => {
                        refresh(s, p, entries, w, c);
                        s.file_msg = "操作完成".into()
                    }
                    Ok((_, Err(e))) => s.file_msg = format!("操作完成，刷新失败　{e}"),
                }
            },
        )
    }
    fn file_act(&mut self, w: &mut Window, c: &mut Cx) {
        let s = self.tab();
        let selected = s.selected.clone();
        let target = join(&s.dir, &value(&s.f["filename"], c));
        match s.action {
            FileAction::Discard => {
                reset(s, w, c);
                s.file_msg.clear()
            }
            FileAction::Save => {
                if !s.writable || s.writing {
                    return;
                }
                let text = s.editor.read(c).value().to_string();
                let data = match encode(&text, &s.original) {
                    Ok(d) => d,
                    Err(e) => {
                        s.file_msg = e;
                        return;
                    }
                };
                let Some(r) = s.remote.clone() else {
                    s.file_msg = "已断开，草稿已保留".into();
                    return;
                };
                let id = s.id;
                let path = s.edit_path.clone();
                let orig = s.original.clone();
                s.writing = true;
                s.action = FileAction::None;
                s.file_msg = "正在核对原文件…".into();
                self.background(
                    id,
                    move || r.save(&path, &orig, &data).map(|_| (data, text)),
                    |s, res, _, _| {
                        s.writing = false;
                        match res {
                            Ok((data, text)) => {
                                s.original = data;
                                s.baseline = text;
                                s.file_msg = "已写回远程文件".into()
                            }
                            Err(e) => s.file_msg = e.to_string(),
                        }
                    },
                )
            }
            FileAction::Mkdir | FileAction::Rename => {
                let path = match target {
                    Ok(p) => p,
                    Err(e) => {
                        s.file_msg = e;
                        return;
                    }
                };
                if s.action == FileAction::Mkdir {
                    self.mutate(move |r| r.mkdir(&path))
                } else if let Some(e) = selected {
                    self.mutate(move |r| r.rename(&e.path, &path))
                }
            }
            FileAction::Delete => {
                if let Some(e) = selected {
                    self.mutate(move |r| r.delete(&e.path))
                }
            }
            _ => (),
        }
    }
    fn upload(&mut self) {
        let Some(src) = rfd::FileDialog::new()
            .set_title("上传文件，已有同名文件将跳过")
            .pick_file()
        else {
            return;
        };
        let Some(leaf) = src.file_name() else { return };
        match join(&self.cur().dir, &leaf.to_string_lossy()) {
            Ok(dst) => self.mutate(move |r| r.upload(&src, &dst)),
            Err(e) => self.notice = e,
        }
    }
    fn export_file(&mut self, e: Entry, hash: bool) {
        let s = self.tab();
        if s.writing {
            return;
        }
        let Some(r) = s.remote.clone() else { return };
        let id = s.id;
        let mut dest = None;
        if !hash {
            let safe = e
                .name
                .replace(['/', '\\', ':', '*', '?', '"', '<', '>', '|'], "_");
            dest = rfd::FileDialog::new().set_file_name(safe).save_file();
            if dest.is_none() {
                return;
            }
        }
        s.action = FileAction::None;
        s.file_msg = if hash {
            "正在计算哈希值…"
        } else {
            "正在导出… "
        }
        .into();
        s.writing = true;
        self.background(
            id,
            move || {
                if let Some(d) = dest {
                    r.download(&e.path, &d)?;
                    Ok::<_, anyhow::Error>(format!("已保存到 {}", d.display()))
                } else {
                    let d = r.hash(&e.path)?;
                    Ok(format!(
                        "{}   ·   {} B\nMD5       {}\nSHA-1    {}\nSHA-256  {}",
                        e.name, d.size, d.md5, d.sha1, d.sha256
                    ))
                }
            },
            |s, res, _, _| {
                s.writing = false;
                s.file_msg = res.unwrap_or_else(|e| e.to_string())
            },
        )
    }
    pub fn preview_html(&mut self, path: String) {
        let Some(r) = self.cur().remote.clone() else {
            return;
        };
        let id = self.cur().id;
        self.background(
            id,
            move || xyz_analysis::preview::open(&Source(r), &path),
            |s, res, _, c| match res {
                Ok(p) if s.connected => {
                    c.open_url(&p.url());
                    s.preview = Some(p)
                }
                Ok(_) => (),
                Err(e) => s.scan_msg = e,
            },
        )
    }
    pub fn search_files(&mut self, c: &Cx) {
        let s = self.tab();
        if s.search_stop.is_some() {
            return;
        }
        let Some(r) = s.remote.clone() else {
            self.notice = "请先连接 SFTP".into();
            return;
        };
        let id = s.id;
        let scope = value(&s.f["scope"], c);
        let term = value(&s.f["search"], c);
        let content = s.by_content;
        let stop = Arc::new(AtomicBool::new(false));
        s.search_stop = Some(stop.clone());
        s.search_msg = "正在搜索…".into();
        self.background(
            id,
            move || xyz_analysis::search::search(&Source(r), &scope, &term, content, &stop),
            |s, (v, msg), _, _| {
                s.found = v;
                s.search_msg = msg;
                s.search_stop = None
            },
        )
    }
    pub fn search_view(&self, c: &Cx) -> Div {
        let s = self.cur();
        let mut rows = scroll("server-search");
        for (i, f) in s.found.iter().enumerate() {
            let path = f.path.clone();
            let parent = path.clone();
            rows = rows.child(
                row()
                    .id(("remote-hit", i))
                    .flex_shrink_0()
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .py_2()
                    .px_4()
                    .child(
                        col()
                            .flex_1()
                            .child(ell(path.clone()))
                            .child(sub(f.value.clone())),
                    )
                    .child(btn(c, "folder-open", "所在目录", move |a, w, c| {
                        a.locate(&parent, w, c)
                    }))
                    .child(btn(c, "eye", "预览", move |a, _, _| {
                        a.tab().page = "远程文件";
                        a.open_file(path.clone())
                    })),
            )
        }
        col()
            .flex_1()
            .child(
                bar()
                    .child(title("搜索服务器"))
                    .child(inp(&s.f["scope"]))
                    .child(btn(c, "folder", "当前目录", |a, w, c| {
                        let s = a.cur();
                        set(&s.f["scope"], s.dir.clone(), w, c)
                    })),
            )
            .child(
                bar()
                    .child(inp(&s.f["search"]))
                    .child(toggle(c, !s.by_content, "文件名", |a, _, _| {
                        a.tab().by_content = false
                    }))
                    .child(toggle(c, s.by_content, "文件内容", |a, _, _| {
                        a.tab().by_content = true
                    }))
                    .child(if let Some(stop) = s.search_stop.clone() {
                        btn(c, "pause", "停止", move |_, _, _| {
                            stop.store(true, Ordering::Relaxed)
                        })
                    } else {
                        main_btn(c, "search", "搜索", |a, _, c| a.search_files(c))
                    }),
            )
            .child(
                sub(if s.search_msg.is_empty() {
                    "请输入具体目录，如 /var/www。内容搜索只返回业务文件路径和匹配行号。".into()
                } else {
                    s.search_msg.clone()
                })
                .p_3(),
            )
            .child(rows)
    }
}

impl Workspace {
    pub fn files_view(&self, w: &Window, c: &Cx) -> Div {
        let s = self.cur();
        let mut body = col().flex_1();
        if s.editing {
            body = body.child(
                bar()
                    .child(btn(c, "arrow-left", "目录", |a, _, _| {
                        a.tab().editing = false
                    }))
                    .child(ell(s.edit_path.clone()).flex_1())
                    .when(s.dirty(c), |e| e.child(tag("未保存")))
                    .when(s.writable, |e| {
                        e.child(main_btn(c, "check", "保存", |a, _, _| {
                            a.tab().action = FileAction::Save
                        }))
                    })
                    .child(btn(c, "close", "关闭预览", |a, w, c| {
                        let s = a.tab();
                        if s.writing {
                            return;
                        }
                        if s.dirty(c) {
                            s.action = FileAction::Discard
                        } else {
                            reset(s, w, c);
                            s.file_msg.clear()
                        }
                    })),
            )
        } else {
            body = body
                .child(
                    bar()
                        .child(title("远程文件"))
                        .child(btn(c, "arrow-up", "", |a, _, _| {
                            a.list(parent(&a.cur().dir))
                        }))
                        .child(btn(c, "folder", "", |a, _, _| a.list(String::new())))
                        .child(inp(&s.f["dir"]))
                        .child(btn(c, "refresh-cw", "", |a, _, _| {
                            a.list(a.cur().dir.clone())
                        }))
                        .child(btn(c, "arrow-up", "上传", |a, _, _| a.upload()))
                        .child(btn(c, "plus", "新建目录", |a, w, c| {
                            a.tab().action = FileAction::Mkdir;
                            set(&a.cur().f["filename"], "", w, c)
                        })),
                )
                .child(
                    row()
                        .px_4()
                        .py_2()
                        .child(inp(&s.f["filter"]))
                        .child(sub(format!("{} 项", s.entries.len())))
                        .child(fill())
                        .when(!s.edit_path.is_empty(), |e| {
                            e.child(btn(c, "file-text", "返回草稿", |a, _, _| {
                                a.tab().action = FileAction::None;
                                a.tab().editing = true
                            }))
                        })
                        .child(btn(c, "search", "在此搜索", |a, w, c| {
                            set(&a.cur().f["scope"], a.cur().dir.clone(), w, c);
                            a.page("搜索服务器", w, c)
                        }))
                        .child(main_btn(c, "frame", "分析目录", |a, w, c| {
                            let root = a.cur().dir.clone();
                            set(&a.cur().f["work"], root.clone(), w, c);
                            a.page("基础信息", w, c);
                            a.analyze(a.cur().id, root, true)
                        })),
                )
        }
        if !s.file_msg.is_empty() {
            body = body.child(
                row()
                    .bg(rgb(PAPER))
                    .py_1()
                    .px_3()
                    .child(sub(s.file_msg.clone()).flex_1())
                    .child(btn(c, "copy", "", |a, _, c| {
                        a.copy(a.cur().file_msg.clone(), c)
                    })),
            )
        }
        if s.action == FileAction::Menu {
            if let Some(entry) = s.selected.clone() {
                let hash = entry.clone();
                let download = entry.clone();
                let file = entry.clone();
                body = body.child(
                    row()
                        .bg(rgb(PALE))
                        .px_3()
                        .py_2()
                        .child(ell(entry.name.clone()).flex_1())
                        .when(!entry.is_dir && !entry.is_symlink, |e| {
                            e.child(btn(c, "frame", "计算哈希值", move |a, _, _| {
                                a.export_file(hash.clone(), true)
                            }))
                            .child(btn(
                                c,
                                "arrow-down",
                                "导出",
                                move |a, _, _| a.export_file(download.clone(), false),
                            ))
                        })
                        .when(
                            !entry.is_dir
                                && !entry.is_symlink
                                && (tables::db_path(&file.path) || file.path.ends_with(".json")),
                            |e| {
                                e.child(btn(c, "hard-drive", "数据表", move |a, _, _| {
                                    a.tab().page = "数据库";
                                    a.tab().action = FileAction::None;
                                    a.load_db(file.path.clone())
                                }))
                            },
                        )
                        .child(btn(c, "replace", "重命名", move |a, w, c| {
                            a.tab().action = FileAction::Rename;
                            set(&a.cur().f["filename"], entry.name.clone(), w, c)
                        }))
                        .child(
                            btn(c, "delete", "删除", |a, _, _| {
                                a.tab().action = FileAction::Delete
                            })
                            .text_color(rgb(RED)),
                        )
                        .child(btn(c, "close", "", |a, _, _| {
                            a.tab().action = FileAction::None
                        })),
                )
            }
        } else if s.action != FileAction::None {
            let hint = match s.action {
                FileAction::Mkdir => "新建目录".into(),
                FileAction::Rename => "重命名".into(),
                FileAction::Delete => format!(
                    "删除远程项目 {}？",
                    s.selected.as_ref().map(|e| e.name.as_str()).unwrap_or("")
                ),
                FileAction::Discard => "放弃未保存的文件修改？".into(),
                FileAction::Save => "确认写回工作副本？这会改变文件及其时间戳。".into(),
                _ => String::new(),
            };
            body = body.child(
                row()
                    .bg(rgb(0xffefdf))
                    .px_3()
                    .py_2()
                    .child(ell(hint))
                    .when(
                        matches!(s.action, FileAction::Mkdir | FileAction::Rename),
                        |e| e.child(inp(&s.f["filename"])),
                    )
                    .child(fill())
                    .child(btn(c, "", "取消", |a, _, _| {
                        a.tab().action = FileAction::None
                    }))
                    .child(main_btn(c, "check", "确认", Self::file_act)),
            )
        }
        if s.editing {
            if let Some(pic) = &s.picture {
                return body.child(
                    scroll("image-preview")
                        .items_center()
                        .child(img(pic.clone()).max_w_full()),
                );
            }
            return body
                .child(row().px_4().py_2().child(inp(&s.f["filefind"])).child(btn(
                    c,
                    "search",
                    "查找",
                    |a, w, c| {
                        let s = a.cur();
                        let q = value(&s.f["filefind"], c);
                        if q.is_empty() {
                            return;
                        }
                        let text = s.editor.read(c).value().to_string();
                        if let Some(i) = text.find(&q) {
                            s.editor.update(c, |e, c| {
                                e.focus(w, c);
                                e.set_selected_range(i..i + q.len(), c)
                            })
                        } else {
                            a.notice = "未找到匹配文本".into()
                        }
                    },
                )))
                .child(
                    fill()
                        .px_3()
                        .overflow_hidden()
                        .font_family("Consolas")
                        .id("editor-body")
                        .overflow_y_scroll()
                        .child(
                            Textarea::new(&s.editor)
                                .h(px((f32::from(w.viewport_size().height) - 280.).max(200.)))
                                .readonly(!s.writable || s.writing),
                        ),
                );
        }
        let filter = value(&s.f["filter"], c);
        let list: Vec<_> = s
            .entries
            .iter()
            .filter(|e| matches_all(&e.name, &filter))
            .collect();
        let mut rows = scroll(format!("files-{}-{}-{}", s.id, s.dir, s.file_page)).px_3();
        for (i, e) in list.iter().enumerate().skip(s.file_page * 100).take(100) {
            let item = (*e).clone();
            let menu = item.clone();
            let path = item.path.clone();
            let dir = e.is_dir;
            let link = e.is_symlink;
            let date = chrono::DateTime::from_timestamp(e.mtime as i64, 0)
                .map(|d| {
                    d.with_timezone(&chrono::Local)
                        .format("%Y-%m-%d %H:%M")
                        .to_string()
                })
                .unwrap_or_default();
            rows = rows.child(
                row()
                    .id(("file", i))
                    .flex_shrink_0()
                    .h(px(41.))
                    .px_2()
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .cursor_pointer()
                    .when(s.selected.as_ref() == Some(*e), |r| r.bg(rgb(PALE)))
                    .hover(|r| r.bg(rgb(PAPER)))
                    .child(
                        ico(if dir { "folder" } else { "file-text" }).text_color(rgb(if dir {
                            0xb58136
                        } else {
                            SUB
                        })),
                    )
                    .child(ell(e.name.clone()).flex_1())
                    .child(
                        sub(if dir {
                            "目录".into()
                        } else if link {
                            "链接".into()
                        } else {
                            size_str(e.size)
                        })
                        .w(px(93.)),
                    )
                    .child(sub(format!("{:04o}", e.mode & 0o7777)).w(px(62.)))
                    .child(sub(date).w(px(145.)))
                    .child(btn(c, "ellipsis", "", move |a, _, _| {
                        a.tab().selected = Some(item.clone());
                        a.tab().action = FileAction::Menu
                    }))
                    .on_mouse_down(
                        MouseButton::Right,
                        c.listener(move |a, _, _, c| {
                            a.tab().selected = Some(menu.clone());
                            a.tab().action = FileAction::Menu;
                            c.notify()
                        }),
                    )
                    .on_click(c.listener(move |a, _, _, c| {
                        if link {
                            a.notice = "已跳过符号链接".into()
                        } else if dir {
                            a.list(path.clone())
                        } else {
                            a.open_file(path.clone())
                        }
                        c.notify()
                    })),
            )
        }
        body.child(
            row()
                .bg(rgb(PAPER))
                .px_5()
                .h(px(34.))
                .child(sub("名称").flex_1())
                .child(sub("大小").w(px(93.)))
                .child(sub("权限").w(px(62.)))
                .child(sub("修改时间").w(px(145.)))
                .child(sub("操作").w(px(32.))),
        )
        .child(rows)
        .child(
            row()
                .px_4()
                .py_1()
                .child(sub("单击打开，右键计算哈希值或导出"))
                .child(fill())
                .when(s.file_page > 0, |e| {
                    e.child(btn(c, "chevron-left", "上一页", |a, _, _| {
                        a.tab().file_page -= 1
                    }))
                })
                .child(sub(format!(
                    "{} / {}",
                    s.file_page + 1,
                    list.len().div_ceil(100).max(1)
                )))
                .when(list.len() > (s.file_page + 1) * 100, |e| {
                    e.child(btn(c, "chevron-right", "下一页", |a, _, _| {
                        a.tab().file_page += 1
                    }))
                }),
        )
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bom_and_newlines() {
        for b in [
            b"hi\r\n".as_slice(),
            b"\xef\xbb\xbfxyz",
            b"\xff\xfea\0\r\0\n\0",
            b"\xd6\xd0\xce\xc4",
        ] {
            let (s, ok) = decode(b);
            assert!(ok);
            assert_eq!(encode(&s, b).unwrap(), b);
        }
        assert!(!decode(b"1\n2\r\n").1);
        assert!(!decode(b"\0\0\xff").1)
    }
    #[test]
    fn path() {
        assert_eq!(parent("/test"), "/");
        assert!(join("/dir", "../test").is_err());
        assert_eq!(join("/", "ok").unwrap(), "/ok")
    }
}
