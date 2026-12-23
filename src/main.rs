#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod console;
mod files;
mod image_import;
mod monitor;
mod review;
mod session;
#[cfg(feature = "ui-smoke")]
mod smoke;
mod store;
mod tables;
mod views;
use gpui::{
    App, Bounds, ClipboardItem, Context, Div, Entity, FocusHandle, FontWeight, Image, ImageFormat,
    KeyDownEvent, MouseButton, SharedString, Stateful, TitlebarOptions, Window, WindowBounds,
    WindowOptions, div, img, prelude::*, px, rgb, size, svg,
};
use gpui_component::{
    Root, Theme, ThemeMode,
    input::{Input, InputEvent, InputState, Textarea, TextareaState},
};
use session::*;
use std::{
    collections::{BTreeMap, HashSet, VecDeque},
    path::{Path, PathBuf},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    thread,
};
use store::{Config, Profile, Snippet};
use views::*;
use xyz_analysis::{
    Finding,
    archive::{self, Snapshot},
};
use xyz_database::{Database, Hit};
use xyz_transport::{Connect, Entry, Event, Remote, Terminal};
use zeroize::Zeroizing;
type Cx<'a> = Context<'a, Workspace>;
type Field = Entity<InputState>;
type Fields = BTreeMap<&'static str, Field>;
type Reply = Box<dyn FnOnce(&mut Workspace, &mut Window, &mut Cx) + Send>;
const VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Clone, Copy, PartialEq, Eq)]
enum Screen {
    Home,
    Connect,
    History,
    Snips,
    Settings,
    Session,
    Online,
}
struct Workspace {
    config: Config,
    config_valid: bool,
    active: Option<usize>,
    next: usize,
    sessions: Vec<Session>,
    screen: Screen,
    title_state: Option<(&'static str, usize)>,
    form: Fields,
    editing: Profile,
    selected: HashSet<String>,
    queue: VecDeque<Profile>,
    confirm_delete: bool,
    archive_list: Vec<(String, PathBuf)>,
    image_job: Option<image_import::Job>,
    snip: Option<usize>,
    notice: String,
    sender: async_channel::Sender<Reply>,
    logo: Arc<Image>,
    focus: FocusHandle,
    compact: bool,
    pg: bool,
}
fn set(f: &Field, s: impl Into<String>, w: &mut Window, cx: &mut Cx) {
    f.update(cx, |i, cx| i.set_value(s.into(), w, cx));
}
fn value(f: &Field, cx: &App) -> String {
    f.read(cx).value().to_string()
}
fn fields(spec: &[(&'static str, &'static str)], w: &mut Window, cx: &mut Cx) -> Fields {
    spec.iter()
        .map(|&(k, h)| {
            let f = cx.new(|cx| {
                InputState::new(w, cx)
                    .placeholder(h)
                    .masked(k == "pass" || k == "dbpass")
            });
            cx.subscribe_in(&f, w, move |app, _, ev: &InputEvent, w, cx| {
                match ev {
                    InputEvent::PressEnter { .. } => app.enter(k, w, cx),
                    InputEvent::Change => {
                        if k == "saved" {
                            app.confirm_delete = false;
                            app.retain_visible(cx)
                        }
                        if let Some(s) = app.current_mut() {
                            match k {
                                "filter" => s.file_page = 0,
                                "find" => s.result_page = 0,
                                "q" => s.hits = None,
                                _ => (),
                            }
                        }
                    }
                    _ => (),
                }
                cx.notify();
            })
            .detach();
            (k, f)
        })
        .collect()
}
fn shorten(v: &str, n: usize) -> String {
    if let Some((off, _)) = v.char_indices().nth(n) {
        format!("{}…", &v[..off])
    } else {
        v.to_owned()
    }
}
fn matches_all(v: &str, q: &str) -> bool {
    let v = v.to_lowercase();
    q.to_lowercase().split_whitespace().all(|t| v.contains(t))
}
fn launch(program: &str, args: &[&str]) -> Result<(), String> {
    std::process::Command::new(program)
        .args(args)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}
impl Workspace {
    fn new(w: &mut Window, cx: &mut Cx) -> Self {
        let (sender, rx) = async_channel::bounded::<Reply>(192);
        cx.spawn_in(w, async move |this, cx| {
            while let Ok(msg) = rx.recv().await {
                if this
                    .update_in(cx, |app, w, cx| {
                        msg(app, w, cx);
                        for _ in 0..32 {
                            if let Ok(cb) = rx.try_recv() {
                                cb(app, w, cx)
                            } else {
                                break;
                            }
                        }
                        // GPUI may defer painting while the window is minimized.
                        // Keep the taskbar in sync when background work completes.
                        app.update_title(w);
                        cx.notify();
                    })
                    .is_err()
                {
                    break;
                }
            }
        })
        .detach();
        cx.spawn_in(w, async move |this, cx| {
            loop {
                monitor::tick(cx).await;
                if this.update_in(cx, |app, _, _| app.poll_monitor()).is_err() {
                    break;
                }
            }
        })
        .detach();
        let config = if cfg!(feature = "ui-smoke") {
            Ok(Config::default())
        } else {
            Config::load()
        };
        let notice = config
            .as_ref()
            .err()
            .map(|e| format!("配置读取失败，已暂停覆盖原文件。{e}"))
            .unwrap_or_default();
        let form = fields(
            &[
                ("saved", "搜索名称、地址、用户或分组"),
                ("host", "主机名或 IP 地址"),
                ("name", "连接名称"),
                ("port", "端口"),
                ("user", "用户名"),
                ("group", "未分组"),
                ("root", "/"),
                ("pass", "登录密码或私钥口令"),
                ("key", "选择私钥文件，使用密码时留空"),
                ("history", "搜索归档名称、主机或时间"),
                ("snips", "查找命令、说明或分类"),
                ("category", "分类"),
                ("title", "指令名称"),
                ("code", "输入单行命令"),
                ("dbhost", "数据库主机"),
                ("dbport", "端口"),
                ("dbuser", "用户名"),
                ("dbpass", "仅本次使用"),
                ("database", "数据库名"),
                ("schema", "public"),
                ("dbtable", "业务表名"),
            ],
            w,
            cx,
        );
        Self {
            config_valid: config.is_ok(),
            config: config.unwrap_or_default(),
            active: None,
            next: 0,
            sessions: vec![],
            screen: Screen::Home,
            title_state: None,
            form,
            editing: Profile::fresh(),
            selected: HashSet::new(),
            queue: VecDeque::new(),
            confirm_delete: false,
            archive_list: vec![],
            image_job: None,
            snip: None,
            notice,
            sender,
            logo: Arc::new(Image::from_bytes(
                ImageFormat::Png,
                include_bytes!("../assets/small.png").to_vec(),
            )),
            focus: cx.focus_handle(),
            compact: false,
            pg: true,
        }
    }
    fn current(&self) -> Option<&Session> {
        self.sessions.iter().find(|s| Some(s.id) == self.active)
    }
    fn current_mut(&mut self) -> Option<&mut Session> {
        let id = self.active;
        self.sessions.iter_mut().find(|s| Some(s.id) == id)
    }
    fn cur(&self) -> &Session {
        self.current().expect("active session")
    }
    fn tab(&mut self) -> &mut Session {
        self.current_mut().expect("active session")
    }
    fn persist(&mut self) -> bool {
        if !self.config_valid {
            self.notice = "原配置未能正常读取，未写入更改".into();
            return false;
        }
        match self.config.save() {
            Ok(()) => true,
            Err(e) => {
                self.notice = format!("保存失败　{e}");
                false
            }
        }
    }
    fn open_screen(&mut self, screen: Screen, w: &mut Window, cx: &mut Cx) {
        if self.screen == Screen::Online {
            set(&self.form["dbpass"], "", w, cx)
        }
        if self.screen == Screen::Connect {
            set(&self.form["pass"], "", w, cx)
        }
        self.notice.clear();
        self.screen = screen;
        self.confirm_delete = false;
        if screen == Screen::History {
            self.archive_list = archive::list(&store::archive_dir());
        }
        w.focus(&self.focus, cx);
    }
    fn select(&mut self, id: usize, w: &mut Window, cx: &mut Cx) {
        if self.sessions.iter().any(|s| s.id == id) {
            self.active = Some(id);
            self.open_screen(Screen::Session, w, cx);
            if self.cur().page == "终端" {
                w.focus(&self.cur().focus, cx)
            }
        }
    }
    fn close(&mut self, id: usize, w: &mut Window, cx: &mut Cx) {
        if self.sessions.iter().find(|s| s.id == id).is_some_and(|s| {
            s.dirty(cx) || s.connected || s.scan.is_some() || s.writing || s.unsaved_excerpt
        }) {
            self.select(id, w, cx);
            if !self.cur().confirm_close {
                self.tab().confirm_close = true;
                return;
            }
        }
        self.sessions.retain(|s| s.id != id);
        if self.active == Some(id) {
            self.active = self.sessions.last().map(|s| s.id);
            if let Some(n) = self.active {
                self.select(n, w, cx)
            } else {
                self.open_screen(Screen::Home, w, cx)
            }
        }
    }
    fn page(&mut self, page: &'static str, w: &mut Window, cx: &mut Cx) {
        let s = self.tab();
        s.page = page;
        s.result_page = 0;
        s.confirm_close = false;
        if page == "终端" {
            w.focus(&s.focus, cx)
        } else {
            w.focus(&self.focus, cx)
        }
        if page == "远程文件" && self.cur().dir.is_empty() && !self.cur().listing {
            self.list(String::new())
        }
        if page == "数据库" && self.cur().db.is_none() && !self.cur().loading_db {
            self.auto_db()
        }
    }
    fn copy(&mut self, v: String, cx: &mut Cx) {
        cx.write_to_clipboard(ClipboardItem::new_string(v));
        self.notice = "已复制到剪贴板".into()
    }
    fn enter(&mut self, k: &str, w: &mut Window, cx: &mut Cx) {
        match self.screen {
            Screen::Connect if matches!(k, "host" | "user" | "pass" | "key" | "port") => {
                self.save_form(true, w, cx)
            }
            Screen::Session => match k {
                "command" if self.cur().page == "终端" => self.send(w, cx),
                "dir" if self.cur().page == "远程文件" => {
                    self.list(value(&self.cur().f[k], cx))
                }
                "search" | "scope" if self.cur().page == "搜索服务器" => self.search_files(cx),
                "q" if self.cur().page == "数据库" => self.search_db(cx),
                _ => (),
            },
            _ => (),
        }
    }
    fn key(&mut self, e: &KeyDownEvent, w: &mut Window, cx: &mut Cx) {
        let k = &e.keystroke;
        if k.modifiers.control {
            match k.key.as_str() {
                "k" => {
                    self.open_screen(Screen::Home, w, cx);
                    self.form["saved"].update(cx, |f, cx| f.focus(w, cx));
                }
                "tab" if !self.sessions.is_empty() => {
                    let len = self.sessions.len();
                    let i = self
                        .sessions
                        .iter()
                        .position(|s| Some(s.id) == self.active)
                        .unwrap_or_default();
                    self.select(
                        self.sessions[(i + if k.modifiers.shift { len - 1 } else { 1 }) % len].id,
                        w,
                        cx,
                    )
                }
                "a" if k.modifiers.shift && self.screen == Screen::Session => {
                    self.cur().f["find"].update(cx, |f, cx| f.focus(w, cx))
                }
                "s" if self.screen == Screen::Session
                    && self.cur().page == "远程文件"
                    && self.cur().dirty(cx) =>
                {
                    self.tab().action = FileAction::Save
                }
                _ => return,
            }
            cx.stop_propagation();
            cx.notify();
        }
    }
}
fn main() {
    gpui_platform::application()
        .with_assets(gpui_kit_assets::Assets)
        .run(|cx: &mut App| {
            gpui_component::init(cx);
            Theme::change(ThemeMode::Light, None, cx);
            let bounds = Bounds::centered(None, size(px(1240.), px(796.)), cx);
            cx.open_window(
                WindowOptions {
                    window_bounds: Some(WindowBounds::Windowed(bounds)),
                    focus: !cfg!(feature = "ui-smoke"),
                    titlebar: Some(TitlebarOptions {
                        title: Some("XYZ-SSH  ·  Rust".into()),
                        ..Default::default()
                    }),
                    window_min_size: Some(size(px(980.), px(620.))),
                    ..Default::default()
                },
                |w, cx| {
                    let app = cx.new(|cx| Workspace::new(w, cx));
                    #[cfg(feature = "ui-smoke")]
                    smoke::start(app.clone(), w, cx);
                    #[cfg(not(feature = "ui-smoke"))]
                    {
                        let mut args = std::env::args_os().skip(1);
                        let mode=args.next();
                        if mode.as_deref() == Some(std::ffi::OsStr::new("--archives"))
                            && let Some(root) = args.next()
                        {
                            app.update(cx, |a, _| a.load_archive(PathBuf::from(root)));
                        } else if mode.as_deref() == Some(std::ffi::OsStr::new("--e01")) {
                            app.update(cx, |a, _| a.import_images(args.map(PathBuf::from).collect()));
                        }
                        let view = app.downgrade();
                        w.on_window_should_close(cx, move |_, cx| {
                            let Some(view) = view.upgrade() else { return true };
                            let sessions = &view.read(cx).sessions;
                            if !sessions.iter().any(|s| s.dirty(cx) || s.writing || s.unsaved_excerpt) {
                                return true;
                            }
                            rfd::MessageDialog::new()
                                .set_title("关闭 XYZ-SSH")
                                .set_description("还有未保存的文件、未导出的摘录或正在进行的文件操作。关闭后这些内容可能丢失。确定要退出吗？")
                                .set_level(rfd::MessageLevel::Warning)
                                .set_buttons(rfd::MessageButtons::YesNo)
                                .show() == rfd::MessageDialogResult::Yes
                        });
                    }
                    cx.new(|cx| Root::new(app, w, cx))
                },
            )
            .detach_and_log_err(cx);
            cx.on_window_closed(|cx, _| {
                if cx.windows().is_empty() {
                    cx.quit()
                }
            })
            .detach();
            cx.activate(true);
        });
}
