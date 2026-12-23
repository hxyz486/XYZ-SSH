use super::*;
pub struct Source(pub Remote);
impl xyz_analysis::Source for Source {
    fn capacity(&self, path: &str) -> Result<u64, String> {
        self.0.capacity(path).map_err(|e| e.to_string())
    }
    fn list(&self, path: &str) -> Result<Vec<xyz_analysis::Entry>, String> {
        Ok(self
            .0
            .list(path)
            .map_err(|e| e.to_string())?
            .into_iter()
            .filter(|e| !e.is_symlink && (e.is_dir || e.mode & 0o170000 == 0o100000))
            .map(|e| xyz_analysis::Entry {
                name: e.name,
                dir: e.is_dir,
                size: e.size,
            })
            .collect())
    }
    fn read(&self, path: &str, limit: usize) -> Result<Vec<u8>, String> {
        self.0.read(path, limit).map_err(|e| e.to_string())
    }
}
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Ssh,
    Local,
    Archive,
    Data,
}
#[derive(Clone, Copy, PartialEq, Eq, Default)]
pub enum FileAction {
    #[default]
    None,
    Menu,
    Mkdir,
    Rename,
    Delete,
    Save,
    Discard,
}
pub struct Session {
    pub id: usize,
    pub profile: Profile,
    pub kind: Kind,
    pub page: &'static str,
    pub status: String,
    pub connected: bool,
    pub term: Option<Terminal>,
    pub remote: Option<Remote>,
    pub confirm_close: bool,
    pub trust: Option<String>,
    pub focus: FocusHandle,
    pub vt: vt100::Parser,
    pub monitor: Option<monitor::Monitor>,
    pub pending: Option<Zeroizing<String>>,
    pub f: Fields,
    pub snapshot: Option<Snapshot>,
    pub archive: Option<PathBuf>,
    pub scan: Option<Arc<AtomicBool>>,
    pub scan_msg: String,
    pub result_page: usize,
    pub compare_from: usize,
    pub expanded: Option<usize>,
    pub dir: String,
    pub listing: bool,
    pub entries: Vec<Entry>,
    pub selected: Option<Entry>,
    pub file_page: usize,
    pub editor: Entity<TextareaState>,
    pub original: Vec<u8>,
    pub baseline: String,
    pub edit_path: String,
    pub writable: bool,
    pub editing: bool,
    pub picture: Option<Arc<Image>>,
    pub action: FileAction,
    pub file_msg: String,
    pub writing: bool,
    pub by_content: bool,
    pub search_stop: Option<Arc<AtomicBool>>,
    pub found: Vec<Finding>,
    pub search_msg: String,
    pub db: Option<Arc<Database>>,
    pub account_tables: BTreeMap<String, xyz_database::AccountKind>,
    pub accounts: Option<xyz_database::AccountSummary>,
    pub show_accounts: bool,
    pub db_path: String,
    pub db_time: String,
    pub excerpts: BTreeMap<(String, String, String, usize), Finding>,
    pub unsaved_excerpt: bool,
    pub loading_db: bool,
    pub db_msg: String,
    pub table: String,
    pub db_page: usize,
    pub hide: bool,
    pub re: bool,
    pub all: bool,
    pub hits: Option<Vec<Hit>>,
    pub db_busy: bool,
    pub marked: usize,
    pub audit: Vec<String>,
    pub db_sources: bool,
    pub audited: bool,
    pub preview: Option<xyz_analysis::preview::Preview>,
}
impl Session {
    pub fn dirty(&self, cx: &App) -> bool {
        self.writable && self.editor.read(cx).value().as_ref() != self.baseline
    }
    // Row indices are one-based. Zero selects only the aggregate for this snapshot.
    pub fn excerpt_key(&self, index: usize) -> (String, String, String, usize) {
        (
            self.db_path.clone(),
            self.db_time.clone(),
            self.table.clone(),
            index,
        )
    }
    pub(super) fn for_report(&self) -> Option<Snapshot> {
        let mut report = if let Some(snapshot) = self.snapshot.as_ref() {
            snapshot.clone()
        } else if !self.excerpts.is_empty() {
            Snapshot {
                name: self.profile.label(),
                host: if self.profile.host.is_empty() {
                    format!("file:{}", self.profile.label())
                } else {
                    self.profile.host.clone()
                },
                port: if self.profile.host.is_empty() {
                    0
                } else {
                    self.profile.port
                },
                timestamp: self.db_time.clone(),
                root: self.db_path.clone(),
                deep: false,
                findings: Vec::new(),
            }
        } else {
            return None;
        };
        report.findings.extend(self.excerpts.values().cloned());
        Some(report)
    }
    pub fn overview(&self) -> &'static str {
        if self.kind == Kind::Data {
            return "数据库";
        }
        CATS.iter()
            .find(|(k, _)| self.findings().iter().any(|r| r.category == *k))
            .map(|v| v.0)
            .unwrap_or("基础信息")
    }
    pub fn findings(&self) -> &[Finding] {
        self.snapshot
            .as_ref()
            .map(|s| s.findings.as_slice())
            .unwrap_or_default()
    }
    pub fn new(id: usize, p: Profile, kind: Kind, w: &mut Window, cx: &mut Cx) -> Self {
        let f = fields(
            &[
                ("command", "输入命令，按 Enter 发送"),
                ("find", "搜索分析目录、字段和内容"),
                ("dir", "远程路径"),
                ("filter", "筛选当前目录"),
                ("filename", "文件或目录名称"),
                ("scope", "指定搜索目录"),
                ("search", "搜索关键词"),
                ("q", "搜索业务记录"),
                ("tables", "筛选表名或字段"),
                ("work", "分析路径"),
                ("filefind", "查找文本"),
            ],
            w,
            cx,
        );
        set(&f["work"], p.root.clone(), w, cx);
        set(&f["scope"], p.root.clone(), w, cx);
        Self {
            id,
            profile: p,
            kind,
            page: "终端",
            status: "正在连接…".into(),
            connected: false,
            term: None,
            remote: None,
            confirm_close: false,
            trust: None,
            focus: cx.focus_handle(),
            vt: vt100::Parser::new(30, 110, 2500),
            monitor: None,
            pending: None,
            f,
            snapshot: None,
            archive: None,
            scan: None,
            scan_msg: String::new(),
            result_page: 0,
            compare_from: 0,
            expanded: None,
            dir: String::new(),
            listing: false,
            entries: vec![],
            selected: None,
            file_page: 0,
            editor: cx.new(|cx| TextareaState::new(w, cx)),
            original: vec![],
            baseline: String::new(),
            edit_path: String::new(),
            writable: false,
            editing: false,
            picture: None,
            action: FileAction::None,
            file_msg: String::new(),
            writing: false,
            by_content: false,
            search_stop: None,
            found: vec![],
            search_msg: String::new(),
            db: None,
            account_tables: Default::default(),
            accounts: None,
            show_accounts: false,
            db_path: String::new(),
            db_time: String::new(),
            excerpts: BTreeMap::new(),
            unsaved_excerpt: false,
            loading_db: false,
            db_msg: String::new(),
            table: String::new(),
            db_page: 1,
            hide: false,
            re: false,
            all: false,
            hits: None,
            db_busy: false,
            marked: 0,
            audit: vec![],
            db_sources: false,
            audited: false,
            preview: None,
        }
    }
}
impl Drop for Session {
    fn drop(&mut self) {
        if let Some(t) = &self.term {
            t.close()
        }
        for stop in [&self.scan, &self.search_stop].into_iter().flatten() {
            stop.store(true, Ordering::Relaxed)
        }
    }
}
impl Workspace {
    pub fn background<T: Send + 'static>(
        &self,
        id: usize,
        work: impl FnOnce() -> T + Send + 'static,
        done: impl FnOnce(&mut Session, T, &mut Window, &mut Cx) + Send + 'static,
    ) {
        let tx = self.sender.clone();
        thread::spawn(move || {
            let result = work();
            let _ = tx.send_blocking(Box::new(move |a, w, cx| {
                if let Some(s) = a.sessions.iter_mut().find(|s| s.id == id) {
                    done(s, result, w, cx)
                }
            }));
        });
    }
    pub fn new_tab(&mut self, p: Profile, kind: Kind, w: &mut Window, cx: &mut Cx) -> usize {
        self.next += 1;
        let id = self.next;
        self.sessions.push(Session::new(id, p, kind, w, cx));
        self.select(id, w, cx);
        id
    }
    pub fn edit(&mut self, p: Profile, w: &mut Window, cx: &mut Cx) {
        self.open_screen(Screen::Connect, w, cx);
        for (k, v) in [
            ("name", &p.name),
            ("host", &p.host),
            ("user", &p.user),
            ("key", &p.key),
            ("group", &p.group),
            ("root", &p.root),
        ] {
            set(&self.form[k], v.clone(), w, cx)
        }
        set(&self.form["port"], p.port.to_string(), w, cx);
        set(&self.form["pass"], "", w, cx);
        let focus = if p.host.is_empty() { "host" } else { "pass" };
        self.editing = p;
        self.form[focus].update(cx, |f, cx| f.focus(w, cx));
    }
    pub fn save_form(&mut self, go: bool, w: &mut Window, cx: &mut Cx) {
        let get = |k: &str| value(&self.form[k], cx).trim().to_owned();
        let mut p = self.editing.clone();
        p.name = get("name");
        p.host = get("host");
        p.user = get("user");
        p.key = get("key");
        p.group = get("group");
        p.root = get("root");
        p.port = get("port").parse().unwrap_or(0);
        if let Err(e) = p.validate() {
            self.notice = e.to_string();
            return;
        }
        if !p.key.is_empty() {
            p.remember = false
        }
        if p.dest() != self.editing.dest() || !p.remember || p.key != self.editing.key {
            p.forget()
        }
        let pass = Zeroizing::new(value(&self.form["pass"], cx));
        if go && pass.is_empty() && !p.stored() && p.key.is_empty() {
            self.notice = "请输入登录密码或选择私钥文件".into();
            return;
        }
        self.config.upsert(p.clone());
        if !self.persist() {
            return;
        }
        if go {
            self.connect(p, pass, w, cx)
        } else {
            self.open_screen(Screen::Home, w, cx);
            self.notice = "连接已保存".into()
        }
    }
    pub fn proceed(&mut self, w: &mut Window, cx: &mut Cx) {
        if let Some(p) = self.queue.pop_front() {
            self.connect(p, Zeroizing::new(String::new()), w, cx)
        }
    }
    pub fn connect(
        &mut self,
        p: Profile,
        mut pass: Zeroizing<String>,
        w: &mut Window,
        cx: &mut Cx,
    ) {
        if let Err(e) = p.validate() {
            self.edit(p, w, cx);
            self.notice = e.to_string();
            return;
        }
        let mut pin = None;
        if pass.is_empty() && p.key.is_empty() {
            if !p.stored() {
                self.edit(p, w, cx);
                return;
            }
            match p.reuse() {
                Ok(v) => {
                    pass = Zeroizing::new(v);
                    pin = Some(p.pin.clone())
                }
                Err(e) => {
                    self.edit(p, w, cx);
                    self.notice = e.to_string();
                    return;
                }
            }
        }
        let opts = Connect {
            host: p.host.clone(),
            user: p.user.clone(),
            port: p.port,
            password: pass.to_string(),
            key: (!p.key.is_empty()).then(|| p.key.clone().into()),
            known_hosts: store::home().join("known_hosts"),
            cols: 110,
            rows: 30,
        };
        let keep = pin.is_none() && p.remember && p.key.is_empty();
        let id = self.new_tab(p, Kind::Ssh, w, cx);
        if keep {
            self.tab().pending = Some(pass)
        }
        self.attach(id, Terminal::ssh_pinned(opts, pin))
    }
    pub fn local(&mut self, cmd: bool, w: &mut Window, cx: &mut Cx) {
        let mut p = Profile::fresh();
        p.name = if cmd { "命令提示符" } else { "PowerShell" }.into();
        p.auto = false;
        let id = self.new_tab(p, Kind::Local, w, cx);
        self.attach(
            id,
            Terminal::local(if cmd { "cmd.exe" } else { "powershell.exe" }, 110, 30),
        );
    }
    fn attach(&mut self, id: usize, (term, rx): (Terminal, std::sync::mpsc::Receiver<Event>)) {
        self.tab().term = Some(term);
        let tx = self.sender.clone();
        thread::spawn(move || {
            for e in rx {
                if tx
                    .send_blocking(Box::new(move |app, w, cx| app.event(id, e, w, cx)))
                    .is_err()
                {
                    break;
                }
            }
        });
    }
    fn event(&mut self, id: usize, e: Event, w: &mut Window, cx: &mut Cx) {
        let Some(s) = self.sessions.iter_mut().find(|s| s.id == id) else {
            return;
        };
        match e {
            Event::Output(v) => s.receive(&v),
            Event::HostKey {
                fingerprint,
                algorithm,
            } => {
                s.trust = Some(format!("{algorithm}    {fingerprint}"));
                s.status = "等待核对主机指纹".into()
            }
            Event::Connected => {
                s.connected = true;
                s.status = if s.kind == Kind::Local {
                    "本地终端"
                } else {
                    "SSH 已连接"
                }
                .into();
                let mut save = false;
                if let (Some(secret), Some(pin)) = (
                    s.pending.take(),
                    s.term.as_ref().and_then(Terminal::fingerprint),
                ) && let Some(p) = self.config.profiles.iter_mut().find(|p| {
                    p.id == s.profile.id
                        && p.dest() == s.profile.dest()
                        && p.remember
                        && p.key.is_empty()
                }) {
                    match p.keep(&secret, pin) {
                        Ok(()) => {
                            s.profile = p.clone();
                            save = true
                        }
                        Err(e) => s.status = e.to_string(),
                    }
                }
                let next = s.kind == Kind::Ssh && !self.queue.is_empty();
                if save {
                    self.persist();
                }
                if next {
                    self.proceed(w, cx)
                }
            }
            Event::Remote(r) => {
                s.remote = Some(r);
                if s.profile.auto {
                    let (root, deep) = (s.profile.root.clone(), s.profile.deep);
                    if s.page == "终端" {
                        s.page = "基础信息"
                    }
                    self.analyze(id, root, deep);
                }
            }
            Event::Error(e) => {
                s.status = e.clone();
                s.receive(format!("\r\n{e}\r\n").as_bytes())
            }
            Event::Closed => {
                let failed = !s.connected;
                if s.connected || s.status == "正在连接…" {
                    s.status = "连接已关闭".into()
                }
                s.connected = false;
                s.term = None;
                s.remote = None;
                s.monitor = None;
                s.pending = None;
                s.trust = None;
                s.preview = None;
                if let Some(stop) = &s.scan {
                    stop.store(true, Ordering::Relaxed)
                }
                if failed && s.kind == Kind::Ssh && !self.queue.is_empty() {
                    self.proceed(w, cx)
                }
            }
        }
    }
    pub fn analyze(&mut self, id: usize, root: String, deep: bool) {
        let Some(s) = self.sessions.iter_mut().find(|s| s.id == id) else {
            return;
        };
        let Some(r) = s.remote.clone() else {
            self.notice = "SFTP 尚未连接".into();
            return;
        };
        if s.scan.is_some() {
            self.notice = "当前分析仍在运行".into();
            return;
        }
        if !root.starts_with('/') || root.split('/').any(|p| p == "..") {
            self.notice = "请填写绝对路径".into();
            return;
        }
        let stop = Arc::new(AtomicBool::new(false));
        s.scan = Some(stop.clone());
        s.scan_msg = format!("正在只读分析　{root}");
        let p = &s.profile;
        let mut snap = Snapshot {
            name: p.label(),
            host: p.host.clone(),
            port: p.port,
            timestamp: chrono::Local::now().to_rfc3339(),
            root,
            deep,
            findings: vec![],
        };
        let tx = self.sender.clone();
        thread::spawn(move || {
            let source = Source(r);
            let mut update = std::time::Instant::now();
            snap.findings = xyz_analysis::analyze_with_progress(
                &source,
                &snap.root,
                deep,
                &stop,
                |dirs, requests, count| {
                    if update.elapsed().as_millis() >= 450 {
                        update = std::time::Instant::now();
                        let _=tx.try_send(Box::new(move|a,_,_|{
                        if let Some(s)=a.sessions.iter_mut().find(|s|s.id==id){
                            s.scan_msg=format!("分析中　{dirs} 个目录 · {requests} 次请求 · 已识别 {count} 条记录");
                        }
                    }));
                    }
                },
            );
            if deep
                && !stop.load(Ordering::Relaxed)
                && snap.findings.iter().any(|f| f.label == "InnoDB 表空间")
            {
                let count = snap.findings.len();
                let _ = tx.send_blocking(Box::new(move |a, _, _| {
                    if let Some(s) = a.sessions.iter_mut().find(|s| s.id == id) {
                        s.scan_msg = format!("已读取 {count} 条记录，正在核对业务表结构和记录…");
                    }
                }));
                crate::review::add_business(&source, &mut snap.findings, &snap.root, &stop);
            }
            let stopped = stop.load(Ordering::Relaxed);
            let saved = if stopped {
                Err("已停止分析".into())
            } else {
                archive::save(&store::archive_dir(), &snap)
            };
            let _ = tx.send_blocking(Box::new(move |a, _, _| {
                let Some(s) = a.sessions.iter_mut().find(|s| s.id == id) else {
                    return;
                };
                s.scan = None;
                if stopped {
                    s.scan_msg = "已停止，保留上次结果".into();
                    return;
                }
                s.snapshot = Some(snap);
                s.expanded = None;
                s.result_page = 0;
                s.archive = saved.as_ref().ok().cloned();
                s.scan_msg = match saved {
                    Ok(_) => format!("已归档　{} 条记录", s.findings().len()),
                    Err(e) => e,
                };
                if s.db.is_none() {
                    a.auto_db_for(id)
                }
            }));
        });
    }
    pub fn load_archive(&mut self, path: PathBuf) {
        self.notice = "正在校验归档…".into();
        let sender = self.sender.clone();
        thread::spawn(move || {
            let result = archive::group(&path);
            let _ = sender.send_blocking(Box::new(move |a, w, cx| match result {
                Err(e) => a.notice = e,
                Ok((snaps, skipped)) => {
                    let group = snaps.len() > 1;
                    for (path, snap) in snaps {
                        if let Some(id) = a
                            .sessions
                            .iter()
                            .find(|s| {
                                s.kind == Kind::Archive
                                    && s.archive.as_ref() == Some(&path)
                                    && s.snapshot.as_ref() == Some(&snap)
                            })
                            .map(|s| s.id)
                        {
                            a.select(id, w, cx);
                        } else {
                            a.show_archive(path, snap, w, cx);
                        }
                    }
                    if group {
                        a.page("多机对照", w, cx)
                    }
                    if skipped != 0 {
                        a.notice = format!("{skipped} 份归档未通过校验或超出批量打开范围。")
                    }
                }
            }));
        });
    }
    pub(super) fn show_archive(
        &mut self,
        path: PathBuf,
        snap: Snapshot,
        w: &mut Window,
        cx: &mut Cx,
    ) {
        let mut p = Profile::fresh();
        p.host = snap.host.clone();
        p.name = snap.name.clone();
        p.port = snap.port;
        p.root = snap.root.clone();
        self.new_tab(p, Kind::Archive, w, cx);
        let s = self.tab();
        s.status = "离线归档".into();
        s.archive = Some(path);
        s.scan_msg = snap.timestamp.clone();
        s.snapshot = Some(snap);
        s.page = s.overview()
    }
    pub fn report(&mut self, all: bool, json: bool) {
        let Some(path) = rfd::FileDialog::new()
            .set_file_name(if json { "XYZ-SSH.json" } else { "XYZ-SSH.md" })
            .save_file()
        else {
            return;
        };
        let list: Vec<_> = self
            .sessions
            .iter()
            .filter(|s| all || Some(s.id) == self.active)
            .filter_map(Session::for_report)
            .collect();
        if list.is_empty() {
            self.notice = "请先完成分析或勾选需要引用的表格记录".into();
            return;
        }
        let bytes = if json {
            if all {
                serde_json::to_vec_pretty(&list)
            } else {
                serde_json::to_vec_pretty(&list[0])
            }
            .unwrap_or_default()
        } else {
            list.iter()
                .map(archive::markdown)
                .collect::<Vec<_>>()
                .join("\n\n---\n\n")
                .into_bytes()
        };
        self.notice = match store::write(&path, &bytes) {
            Ok(()) => {
                for s in &mut self.sessions {
                    if all || Some(s.id) == self.active {
                        s.unsaved_excerpt = false;
                    }
                }
                format!("已导出　{}", path.display())
            }
            Err(e) => e.to_string(),
        }
    }
}
