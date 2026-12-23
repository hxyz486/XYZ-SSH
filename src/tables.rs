use super::*;
use xyz_database::FILE_LIMIT;
const PAGE: usize = 50;
pub fn db_path(path: &str) -> bool {
    let p = path.to_ascii_lowercase();
    p.ends_with("/1259")
        || [
            ".db", ".db3", ".sqlite", ".sqlite3", ".sql", ".sql.gz", ".csv", ".tsv", ".jsonl",
            ".myi", ".myd", ".ibd",
        ]
        .iter()
        .any(|s| p.ends_with(s))
}
fn auto_candidates(rows: &[Finding]) -> Vec<String> {
    let mut selected = HashSet::new();
    let mut candidates: Vec<_> = rows
        .iter()
        .filter(|f| f.category == "数据库" && db_path(&f.path) && selected.insert(f.path.as_str()))
        .collect();
    let reviewed = rows
        .iter()
        .filter(|f| f.label == "业务核对")
        .map(|f| f.path.as_str())
        .collect::<HashSet<_>>();
    candidates.sort_by_key(|f| {
        if reviewed.contains(f.path.as_str()) {
            0
        } else if f.label.contains("候选") {
            5
        } else if f.path.ends_with("/1259") {
            2
        } else if f.path.to_ascii_lowercase().ends_with(".ibd")
            || f.path.to_ascii_lowercase().ends_with(".myd")
        {
            3
        } else if f.path.to_ascii_lowercase().ends_with(".myi") {
            4
        } else {
            1
        }
    });
    candidates
        .into_iter()
        .take(5)
        .map(|f| f.path.clone())
        .collect()
}
pub(super) fn apply(
    s: &mut Session,
    result: Result<Database, String>,
    path: String,
    w: &mut Window,
    c: &mut Cx,
) {
    s.loading_db = false;
    match result {
        Err(e) => s.db_msg = format!("未能打开　{e}"),
        Ok(db) => {
            let tables = db.tables();
            s.table = tables
                .iter()
                .find(|v| v.rows > 0)
                .or(tables.first())
                .map(|v| v.name.clone())
                .unwrap_or_default();
            s.db_msg = format!("{} 张表　{}", tables.len(), db.notes().join(" · "));
            s.account_tables = db.account_tables();
            s.accounts = db.account_summary(&s.table);
            s.show_accounts = false;
            s.db = Some(Arc::new(db));
            s.db_path = path;
            s.db_time = chrono::Local::now().to_rfc3339();
            s.hits = None;
            s.db_page = 1;
            s.db_sources = false;
            s.marked = 0;
            s.audit.clear();
            s.audited = false;
            set(&s.f["q"], "", w, c);
            set(&s.f["tables"], "", w, c);
        }
    }
}
fn read_file(path: &Path, limit: usize) -> Result<Vec<u8>, String> {
    use std::io::Read;
    let f = std::fs::File::open(path).map_err(|e| e.to_string())?;
    let mut data = vec![];
    f.take(limit as u64)
        .read_to_end(&mut data)
        .map_err(|e| e.to_string())?;
    Ok(data)
}
fn size_msg() -> String {
    "文件大于 96 MiB，请选择较小的表或备份".into()
}
impl Workspace {
    pub fn auto_db(&mut self) {
        self.auto_db_for(self.cur().id)
    }
    pub fn auto_db_for(&mut self, id: usize) {
        let Some(s) = self.sessions.iter().find(|s| s.id == id) else {
            return;
        };
        let candidates = auto_candidates(s.findings());
        if !candidates.is_empty() {
            self.load_for(id, candidates, true)
        }
    }
    pub fn load_db(&mut self, path: String) {
        self.load_for(self.cur().id, vec![path], false)
    }
    fn load_for(&mut self, id: usize, paths: Vec<String>, auto: bool) {
        let Some(s) = self.sessions.iter_mut().find(|s| s.id == id) else {
            return;
        };
        if s.loading_db || s.db_busy {
            if !auto {
                self.notice = "当前数据库任务尚未完成，请稍后重试".into();
            }
            return;
        }
        let Some(r) = s.remote.clone() else {
            return;
        };
        s.loading_db = true;
        s.db_msg = "正在读取数据库快照…".into();
        self.background(
            id,
            move || {
                let mut left = if auto { 16 * 1024 * 1024 } else { FILE_LIMIT };
                let mut error = "没有可预览的业务数据".to_owned();
                for path in paths {
                    let open = |left: &mut usize| -> Result<Database, String> {
                        let meta = r.stat(&path).map_err(|e| e.to_string())?;
                        if meta.size > *left as u64 {
                            return Err(if auto {
                                "文件超出自动预览范围".into()
                            } else {
                                size_msg()
                            });
                        }
                        let n = meta.size as usize;
                        *left -= n;
                        let data = r.read(&path, n + 1).map_err(|e| e.to_string())?;
                        if data.len() != n {
                            return Err("文件长度变化，请重新读取快照".into());
                        }
                        Database::open_with(&path, data, |k, l| {
                            r.read(k, l).map_err(|e| e.to_string())
                        })
                    };
                    match open(&mut left) {
                        Ok(db) => return (path, Ok(db)),
                        Err(e) => error = e,
                    }
                    if left == 0 {
                        break;
                    }
                }
                if auto {
                    error = format!("自动预览未成功，可选择其他表。{error}");
                }
                (String::new(), Err(error))
            },
            move |s, (path, result), w, c| apply(s, result, path, w, c),
        )
    }
    pub fn open_db_file(&mut self, w: &mut Window, c: &mut Cx) {
        let Some(path) = rfd::FileDialog::new()
            .set_title("选择只读数据快照")
            .pick_file()
        else {
            return;
        };
        let mut p = Profile::fresh();
        p.name = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        let id = self.new_tab(p, Kind::Data, w, c);
        let s = self.tab();
        s.page = "数据库";
        s.status = "本地文件".into();
        s.loading_db = true;
        s.db_msg = "正在打开本地快照…".into();
        let display = path.to_string_lossy().to_string();
        self.background(
            id,
            move || {
                let b = read_file(&path, FILE_LIMIT + 1)?;
                if b.len() > FILE_LIMIT {
                    return Err(size_msg());
                }
                let name = path.to_string_lossy().replace('\\', "/");
                let dir = path
                    .parent()
                    .ok_or("数据文件路径无效")?
                    .canonicalize()
                    .map_err(|e| e.to_string())?;
                Database::open_with(&name, b, |k, n| {
                    let candidate = Path::new(k).canonicalize().map_err(|e| e.to_string())?;
                    if candidate.parent() != Some(&dir) {
                        return Err("配套文件不在原目录".into());
                    }
                    read_file(&candidate, n)
                })
            },
            move |s, result, w, c| apply(s, result, display, w, c),
        );
    }
    pub fn open_online(&mut self, w: &mut Window, c: &mut Cx) {
        let host = self
            .current()
            .filter(|s| s.kind == Kind::Ssh)
            .map(|s| s.profile.host.clone())
            .unwrap_or_default();
        self.open_screen(Screen::Online, w, c);
        for k in [
            "dbhost", "dbport", "dbpass", "dbuser", "database", "schema", "dbtable",
        ] {
            set(&self.form[k], "", w, c)
        }
        set(&self.form["dbhost"], host, w, c);
        self.engine(true, w, c)
    }
    fn engine(&mut self, pg: bool, w: &mut Window, c: &mut Cx) {
        self.pg = pg;
        set(&self.form["dbport"], if pg { "5432" } else { "3306" }, w, c);
        set(&self.form["schema"], if pg { "public" } else { "" }, w, c)
    }
    fn online(&mut self, w: &mut Window, c: &mut Cx) {
        use xyz_database_online::{Engine, Request, snapshot};
        let get = |key: &str| value(&self.form[key], c).trim().to_owned();
        let host = get("dbhost");
        let username = get("dbuser");
        let database = get("database");
        let schema = get("schema");
        let table = get("dbtable");
        let port = get("dbport").parse().unwrap_or(0);
        let pass = Zeroizing::new(value(&self.form["dbpass"], c));
        if host.is_empty()
            || username.is_empty()
            || database.is_empty()
            || table.is_empty()
            || port == 0
        {
            self.notice = "请填写数据库地址、端口、用户名、库名和业务表名".into();
            return;
        }
        let engine = if self.pg {
            Engine::Postgres
        } else {
            Engine::MySql
        };
        let mut p = Profile::fresh();
        p.name = table.clone();
        p.host = host.clone();
        p.port = port;
        p.user.clone_from(&username);
        let label = format!("{host}:{port}  /  {database}  /  {table}");
        let id = self.new_tab(p, Kind::Data, w, c);
        let s = self.tab();
        s.page = "数据库";
        s.status = "在线库只读快照".into();
        s.loading_db = true;
        s.db_msg = "正在读取所选业务表…".into();
        self.background(
            id,
            move || {
                snapshot(Request {
                    engine,
                    host: &host,
                    port,
                    database: &database,
                    schema: &schema,
                    username: &username,
                    password: &pass,
                    table: &table,
                })
            },
            move |s, v, w, c| apply(s, v, label, w, c),
        );
    }
    pub fn online_view(&self, c: &Cx) -> Div {
        let f = &self.form;
        col().flex_1().items_center().justify_center().child(
            card()
                .w(px(620.))
                .p_6()
                .gap_4()
                .child(title("连接数据库"))
                .child(sub(
                    "从本机直接建立只读连接，远程地址使用 TLS。需使用独立数据库账号。",
                ))
                .child(
                    row()
                        .child(toggle(c, self.pg, "PostgreSQL", |a, w, c| {
                            a.engine(true, w, c)
                        }))
                        .child(toggle(c, !self.pg, "MySQL / MariaDB", |a, w, c| {
                            a.engine(false, w, c)
                        })),
                )
                .child(
                    row()
                        .child(field("地址", &f["dbhost"]))
                        .child(div().w(px(130.)).child(field("端口", &f["dbport"]))),
                )
                .child(
                    row()
                        .child(field("用户名", &f["dbuser"]))
                        .child(field("密码", &f["dbpass"])),
                )
                .child(
                    row()
                        .child(field("库名", &f["database"]))
                        .when(self.pg, |e| e.child(field("模式", &f["schema"])))
                        .child(field("业务表", &f["dbtable"])),
                )
                .child(sub(
                    "每次读取一张表，最多 20,000 行、16 MiB。查询后关闭连接。",
                ))
                .child(sub(
                    "忘记库口令时，请由数据库管理员重置或开通专用只读账号。",
                ))
                .child(
                    row()
                        .child(btn(c, "arrow-left", "取消", |a, w, c| {
                            if let Some(id) = a.active {
                                a.select(id, w, c)
                            } else {
                                a.open_screen(Screen::Home, w, c)
                            }
                        }))
                        .child(fill())
                        .child(main_btn(c, "arrow-right", "读取快照", Self::online)),
                ),
        )
    }
    pub fn excerpt(&mut self, index: usize) {
        let s = self.tab();
        let id = s.excerpt_key(index);
        if s.excerpts.remove(&id).is_some() {
            s.unsaved_excerpt = !s.excerpts.is_empty();
            return;
        }
        if s.excerpts.len() >= 200 {
            self.notice = "本次最多摘录 200 项，可直接导出整表。".into();
            return;
        }
        if index == 0 {
            if let Some(summary) = &s.accounts {
                s.excerpts.insert(
                    id,
                    Finding {
                        category: "数据库统计".into(),
                        label: format!("{} · {}", s.table, summary.kind.caption()),
                        value: summary.description(),
                        path: format!("{} · 快照 {}", s.db_path, s.db_time),
                    },
                );
                s.unsaved_excerpt = true;
            }
            return;
        }
        let Some(db) = s.db.as_ref() else {
            return;
        };
        let Ok(page) = db.page(&s.table, index, 1) else {
            return;
        };
        let Some(row) = page.rows.first() else {
            return;
        };
        let fields = page.columns.iter().zip(row).collect::<BTreeMap<_, _>>();
        let Ok(value) = serde_json::to_string(&fields) else {
            return;
        };
        if value.len() > 65536 {
            self.notice = "本行超过 64 KiB，请导出整表以保留全部内容。".into();
            return;
        }
        s.excerpts.insert(
            id,
            Finding {
                category: "数据库摘录".into(),
                label: format!("{} · 第 {index} 行", s.table),
                value,
                path: format!("{} · 快照 {}", s.db_path, s.db_time),
            },
        );
        s.unsaved_excerpt = true;
    }
    pub(super) fn choose_table(&mut self, name: String, marked: usize) {
        let s = self.tab();
        if s.table != name {
            s.accounts = s.db.as_ref().and_then(|db| db.account_summary(&name));
            s.show_accounts = false;
        }
        s.table = name;
        s.db_page = marked.saturating_sub(1) / PAGE + 1;
        s.hits = None;
        s.marked = marked;
        s.audited = false;
        s.audit.clear();
    }
    fn audit_table(&mut self) {
        let s = self.tab();
        if s.db_busy {
            return;
        }
        let Some(db) = s.db.clone() else { return };
        let id = s.id;
        let name = s.table.clone();
        s.db_busy = true;
        self.background(
            id,
            move || {
                let data = db.audit(&name);
                (name, data)
            },
            |s, (name, data), _, _| {
                s.db_busy = false;
                if s.table == name {
                    s.audited = true;
                    s.audit = data
                }
            },
        );
    }
    pub fn search_db(&mut self, c: &Cx) {
        let s = self.tab();
        if s.db_busy {
            return;
        }
        let Some(db) = s.db.clone() else { return };
        let id = s.id;
        let q = value(&s.f["q"], c);
        if q.is_empty() {
            s.hits = None;
            return;
        }
        let table = (!s.all).then(|| s.table.clone());
        let re = s.re;
        s.db_busy = true;
        self.background(
            id,
            move || {
                let result = db.search(table.as_deref(), &q, re, 500);
                (q, table, result)
            },
            move |s, (q, table, res), _, c| {
                s.db_busy = false;
                if value(&s.f["q"], c) != q
                    || s.re != re
                    || s.all != table.is_none()
                    || table.as_ref().is_some_and(|t| t != &s.table)
                {
                    return;
                }
                match res {
                    Ok(h) => {
                        s.hits = Some(h);
                        s.db_msg = "搜索已完成，最多展示 500 处匹配".into()
                    }
                    Err(e) => s.db_msg = e,
                }
            },
        )
    }
    fn export_db(&mut self, format: &'static str, c: &Cx) {
        let s = self.tab();
        if s.db_busy || s.table.is_empty() {
            return;
        }
        let Some(db) = s.db.clone() else { return };
        let q = if s.hits.is_some() && !s.all {
            value(&s.f["q"], c)
        } else {
            String::new()
        };
        let re = s.re;
        let table = s.table.clone();
        let id = s.id;
        let Some(p) = rfd::FileDialog::new()
            .set_file_name(format!("table.{format}"))
            .save_file()
        else {
            return;
        };
        s.db_busy = true;
        self.background(
            id,
            move || {
                let data = db.export(&table, format, &q, re)?;
                store::write(&p, &data).map_err(|e| e.to_string())?;
                Ok::<_, String>(format!("已导出　{}", p.display()))
            },
            |s, res, _, _| {
                s.db_busy = false;
                s.db_msg = res.unwrap_or_else(|v| v)
            },
        )
    }
    fn account_panel(&self, c: &Cx, summary: &xyz_database::AccountSummary) -> Div {
        let s = self.cur();
        let sample = if summary.checked < summary.total {
            "前"
        } else {
            "共"
        };
        let stats = format!(
            "去重 {} 项　{} {} 行",
            summary.count, sample, summary.checked
        );
        let header = row()
            .child(title(summary.kind.caption()))
            .child(sub(stats).truncate().flex_1())
            .child(toggle(
                c,
                s.excerpts.contains_key(&s.excerpt_key(0)),
                "摘录统计",
                |a, _, _| a.excerpt(0),
            ))
            .child(btn(
                c,
                if s.show_accounts {
                    "chevron-up"
                } else {
                    "chevron-down"
                },
                if s.show_accounts { "收起" } else { "详情" },
                |a, _, _| {
                    let s = a.tab();
                    s.show_accounts = !s.show_accounts;
                },
            ));
        let detail = "按快照顺序取前 5,000 行，去除首尾空白，区分大小写。统计不代表可登录人数。";
        col()
            .px_3()
            .py_1()
            .flex_shrink_0()
            .bg(rgb(PAPER))
            .border_b_1()
            .border_color(rgb(LINE))
            .child(header)
            .when(s.show_accounts, |e| {
                e.child(sub(summary.description()).py_1())
                    .child(sub(detail).pb_1())
            })
    }

    pub fn db_view(&self, c: &Cx) -> Div {
        let s = self.cur();
        if s.db_sources && s.kind != Kind::Data {
            return col()
                .flex_1()
                .child(
                    row()
                        .px_3()
                        .child(btn(c, "arrow-left", "返回数据表", |a, _, _| {
                            a.tab().db_sources = false
                        })),
                )
                .child(self.analysis_view(false, c));
        }
        let tools = bar()
            .child(title("数据库"))
            .when(s.kind != Kind::Data, |e| {
                e.child(btn(c, "inbox", "切换数据源", |a, _, _| {
                    a.tab().db_sources = true
                }))
            })
            .child(ell(s.db_path.clone()).flex_1().text_color(rgb(SUB)))
            .when(
                s.kind == Kind::Data && !s.profile.host.is_empty() && s.db.is_some(),
                |e| e.child(tag(format!("连接账号 {}", shorten(&s.profile.user, 24)))),
            )
            .child(btn(c, "folder-open", "本地文件", |a, w, c| {
                a.open_db_file(w, c)
            }))
            .child(main_btn(c, "network", "连接数据库", |a, w, c| {
                a.open_online(w, c)
            }));
        let mut main = col().flex_1().child(tools).child(
            sub(s.db_msg.clone())
                .px_4()
                .py_2()
                .bg(rgb(PAPER))
                .max_h(px(75.))
                .overflow_hidden(),
        );
        if !s.excerpts.is_empty() {
            main = main.child(
                row()
                    .flex_shrink_0()
                    .px_3()
                    .py_1()
                    .bg(rgb(PALE))
                    .child(tag(format!("已选 {} 项", s.excerpts.len())))
                    .child(
                        sub("报告附数据源、表名和快照时间，原始行附行号")
                            .truncate()
                            .flex_1(),
                    )
                    .child(btn(c, "arrow-down", "报告", |a, _, _| {
                        a.report(false, false)
                    }))
                    .child(btn(c, "arrow-down", "JSON", |a, _, _| {
                        a.report(false, true)
                    })),
            );
        }
        let Some(db) = s.db.as_ref() else { return main };
        let filter = value(&s.f["tables"], c);
        let mut list = scroll(format!("tables-{}", s.id)).gap_1();
        let tables = db.tables();
        let mut count = 0;
        for (i, t) in tables.iter().enumerate().filter(|(_, t)| {
            (!s.hide || t.rows != 0)
                && matches_all(&format!("{} {}", t.name, t.columns.join(" ")), &filter)
        }) {
            count += 1;
            let name = t.name.clone();
            list = list.child(
                row()
                    .id(("table", i))
                    .p_2()
                    .rounded_md()
                    .cursor_pointer()
                    .flex_shrink_0()
                    .hover(|e| e.bg(rgb(PAPER)))
                    .when(t.name == s.table, |e| e.bg(rgb(PALE)).text_color(rgb(ACC)))
                    .child(ell(t.name.clone()).flex_1())
                    .when_some(s.account_tables.get(&t.name), |e, kind| {
                        e.child(tag(match kind {
                            xyz_database::AccountKind::Website => "业务账号",
                            xyz_database::AccountKind::Database => "库角色",
                        }))
                    })
                    .child(sub(t.rows.to_string()))
                    .on_click(c.listener(move |a, _, _, c| {
                        a.choose_table(name.clone(), 0);
                        c.notify()
                    })),
            )
        }
        let side = col()
            .w(px(215.))
            .flex_shrink_0()
            .p_2()
            .gap_2()
            .border_r_1()
            .border_color(rgb(LINE))
            .child(Input::new(&s.f["tables"]))
            .child(
                row()
                    .child(toggle(c, s.hide, "隐藏空表", |a, _, _| {
                        a.tab().hide = !a.tab().hide
                    }))
                    .child(sub(format!("{count} 张"))),
            )
            .child(list);
        let filterbar = row()
            .px_3()
            .py_2()
            .child(inp(&s.f["q"]))
            .child(toggle(c, s.re, "正则", |a, _, _| {
                let s = a.tab();
                s.re = !s.re;
                s.hits = None
            }))
            .child(toggle(c, s.all, "全库", |a, _, _| {
                let s = a.tab();
                s.all = !s.all;
                s.hits = None
            }))
            .child(main_btn(
                c,
                "search",
                if s.db_busy { "处理中" } else { "搜索" },
                |a, _, c| a.search_db(c),
            ));
        let mut content = col().flex_1().child(filterbar);
        if let Some(summary) = &s.accounts {
            content = content.child(self.account_panel(c, summary));
        }
        if let Some(hits) = &s.hits {
            let mut list = scroll("matches");
            for (i, h) in hits.iter().enumerate() {
                let name = h.table.clone();
                let line = h.row;
                list = list.child(
                    row()
                        .id(("hit", i))
                        .flex_shrink_0()
                        .px_3()
                        .py_2()
                        .border_b_1()
                        .border_color(rgb(LINE))
                        .cursor_pointer()
                        .hover(|e| e.bg(rgb(PALE)))
                        .child(tag(shorten(&h.table, 22)))
                        .child(sub(format!("第 {line} 行　{}", h.column)))
                        .child(ell(shorten(&h.value, 200)).flex_1())
                        .on_click(c.listener(move |a, _, _, c| {
                            a.choose_table(name.clone(), line);
                            c.notify()
                        })),
                )
            }
            content = content
                .child(
                    row()
                        .px_3()
                        .child(btn(c, "arrow-left", "返回表格", |a, _, _| {
                            a.tab().hits = None
                        }))
                        .child(sub(format!("{} 处匹配", hits.len())))
                        .when(!s.all, |e| {
                            e.child(btn(c, "arrow-down", "导出所有匹配行", |a, _, c| {
                                a.export_db("csv", c)
                            }))
                        }),
                )
                .child(list)
        } else if let Ok(page) = db.page(&s.table, s.db_page, PAGE) {
            let max = page.total.div_ceil(PAGE).max(1);
            content = content.child(
                row()
                    .px_2()
                    .pb_2()
                    .child(
                        ell(s.table.clone())
                            .flex_1()
                            .font_weight(FontWeight::SEMIBOLD),
                    )
                    .child(btn(c, "chart-pie", "业务核对", |a, _, _| {
                        a.audit_table()
                    }))
                    .child(btn(c, "arrow-down", "整表 CSV", |a, _, c| {
                        a.export_db("csv", c)
                    }))
                    .child(btn(c, "arrow-down", "JSON", |a, _, c| {
                        a.export_db("json", c)
                    })),
            );
            if s.audited {
                content = content.child(
                    row()
                        .items_start()
                        .bg(rgb(PALE))
                        .p_2()
                        .child(
                            div()
                                .id("audit")
                                .flex_1()
                                .max_h(px(130.))
                                .overflow_y_scroll()
                                .child(if s.audit.is_empty() {
                                    "当前表没有可自动核对的提现或审核字段。".into()
                                } else {
                                    s.audit.join("\n")
                                }),
                        )
                        .child(btn(c, "close", "", |a, _, _| a.tab().audited = false)),
                )
            }
            let cells = |i: usize, values: &[String]| {
                let mut r = row()
                    .id(("dbr", i))
                    .gap_0()
                    .flex_shrink_0()
                    .h(px(34.))
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .when(i == 0, |e| {
                        e.bg(rgb(PAPER)).font_weight(FontWeight::SEMIBOLD)
                    })
                    .when(i != 0 && s.marked == i, |e| e.bg(rgb(PALE)))
                    .child(
                        row()
                            .w(px(95.))
                            .flex_shrink_0()
                            .when(i == 0, |e| e.child(sub("摘录 / 行").pl_2()))
                            .when(i != 0, |e| {
                                let selected = s.excerpts.contains_key(&s.excerpt_key(i));
                                e.child(
                                    button(
                                        c,
                                        if selected { "circle-check" } else { "square" },
                                        i.to_string(),
                                        if selected { ACC } else { SUB },
                                        move |a, _, _| a.excerpt(i),
                                    )
                                    .text_size(px(12.))
                                    .when(selected, |v| v.text_color(rgb(ACC))),
                                )
                            }),
                    );
                for (j, v) in values.iter().enumerate() {
                    let copy = v.clone();
                    r = r.child(
                        ell(shorten(v, 110))
                            .id(("cell", j))
                            .w(px(175.))
                            .px_2()
                            .border_l_1()
                            .border_color(rgb(LINE))
                            .flex_shrink_0()
                            .cursor_pointer()
                            .hover(|e| e.bg(rgb(PALE)))
                            .on_click(c.listener(move |a, _, _, cx| {
                                a.copy(copy.clone(), cx);
                                cx.notify()
                            })),
                    )
                }
                r
            };
            let mut grid = col()
                .id(SharedString::from(format!(
                    "grid-{}-{}-{}",
                    s.id, s.table, s.db_page
                )))
                .overflow_scroll()
                .flex_1()
                .child(cells(0, &page.columns).w(px(95. + page.columns.len() as f32 * 175.)));
            for (i, r) in page.rows.iter().enumerate() {
                grid = grid.child(
                    cells((s.db_page - 1) * PAGE + i + 1, r).w(px(95. + r.len() as f32 * 175.)),
                )
            }
            content = content.child(grid).child(
                row()
                    .px_3()
                    .py_1()
                    .border_t_1()
                    .border_color(rgb(LINE))
                    .child(sub(format!("{} 行　勾选摘录，单击内容复制", page.total)).truncate())
                    .child(fill())
                    .when(s.db_page > 1, |e| {
                        e.child(btn(c, "chevron-left", "上一页", |a, _, _| {
                            a.tab().db_page -= 1
                        }))
                    })
                    .child(tag(format!("{} / {max}", s.db_page)))
                    .when(s.db_page < max, |e| {
                        e.child(btn(c, "chevron-right", "下一页", |a, _, _| {
                            a.tab().db_page += 1
                        }))
                    }),
            )
        }
        main = main.child(
            row()
                .gap_0()
                .flex_1()
                .min_h_0()
                .items_stretch()
                .child(side)
                .child(content),
        );
        main
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn prefers_reviewed_business_tables_to_unverified_files() {
        let row = |category: &str, label: &str, path: &str| Finding {
            category: category.into(),
            label: label.into(),
            path: path.into(),
            value: String::new(),
        };
        let rows = vec![
            row("数据库", "数据文件候选", "/example.db"),
            row("数据库", "SQL 备份", "/data.sql"),
            row("数据库", "InnoDB 表空间", "/foo.ibd"),
            row("数据库", "InnoDB 表空间", "/foo.ibd"),
            row("基础信息", "业务核对", "/foo.ibd"),
            row("网站", "关联", "/ignore.sql"),
        ];
        assert_eq!(
            auto_candidates(&rows),
            ["/foo.ibd", "/data.sql", "/example.db"]
        );
    }
}
