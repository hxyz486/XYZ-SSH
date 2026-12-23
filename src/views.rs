use super::*;
pub const INK: u32 = 0x292927;
pub const SUB: u32 = 0x706e69;
pub const ACC: u32 = 0xa15030;
pub const PALE: u32 = 0xf3e7de;
pub const LINE: u32 = 0xe5e2dd;
pub const PAPER: u32 = 0xf8f7f4;
pub const WHITE: u32 = 0xffffff;
pub const GREEN: u32 = 0x338568;
pub const RED: u32 = 0xb5443c;
pub fn row() -> Div {
    div().flex().flex_row().items_center().gap_2().min_w_0()
}
pub fn col() -> Div {
    div().flex().flex_col().min_w_0().min_h_0()
}
pub fn fill() -> Div {
    div().flex_1().min_w_0().min_h_0()
}
pub fn card() -> Div {
    col()
        .bg(rgb(WHITE))
        .rounded_xl()
        .border_1()
        .border_color(rgb(LINE))
        .overflow_hidden()
}
pub fn title(v: impl Into<SharedString>) -> Div {
    div()
        .text_size(px(17.))
        .font_weight(FontWeight::SEMIBOLD)
        .child(v.into())
}
pub fn sub(v: impl Into<SharedString>) -> Div {
    div()
        .text_size(px(13.))
        .text_color(rgb(SUB))
        .child(v.into())
}
pub fn ell(v: impl Into<SharedString>) -> Div {
    div().min_w_0().truncate().child(v.into())
}
pub fn tag(v: impl Into<SharedString>) -> Div {
    ell(v)
        .text_size(px(12.))
        .px_2()
        .py_1()
        .text_color(rgb(ACC))
        .bg(rgb(PALE))
        .rounded_md()
        .flex_shrink_0()
}
pub fn scroll(key: impl Into<SharedString>) -> Stateful<Div> {
    col().flex_1().id(key.into()).overflow_y_scroll()
}
pub fn ico(name: &str) -> gpui::Svg {
    svg()
        .path(format!("icons/{name}.svg"))
        .size(px(16.))
        .text_color(rgb(SUB))
        .flex_shrink_0()
}
pub fn bar() -> Div {
    row()
        .flex_shrink_0()
        .px_4()
        .h(px(56.))
        .border_b_1()
        .border_color(rgb(LINE))
        .bg(rgb(WHITE))
}
pub fn inp(s: &Field) -> Div {
    fill().child(Input::new(s))
}
pub fn field(t: &'static str, s: &Field) -> Div {
    col().gap_1().flex_1().child(sub(t)).child(Input::new(s))
}
pub fn btn(
    cx: &Cx,
    ic: &'static str,
    v: impl Into<SharedString>,
    f: impl Fn(&mut Workspace, &mut Window, &mut Cx) + 'static,
) -> Stateful<Div> {
    button(cx, ic, v, SUB, f)
}
pub fn button(
    cx: &Cx,
    ic: &'static str,
    v: impl Into<SharedString>,
    tint: u32,
    f: impl Fn(&mut Workspace, &mut Window, &mut Cx) + 'static,
) -> Stateful<Div> {
    let name = v.into();
    let id = SharedString::from(format!("{ic}/{}", name));
    row()
        .id(id)
        .flex_shrink_0()
        .justify_center()
        .h(px(33.))
        .px_2()
        .rounded_md()
        .cursor_pointer()
        .text_size(px(14.))
        .hover(|el| el.bg(rgb(0xedeae6)).text_color(rgb(INK)))
        .when(!ic.is_empty(), |e| e.child(ico(ic).text_color(rgb(tint))))
        .when(!name.is_empty(), |e| e.child(name))
        .on_click(cx.listener(move |a, _, w, cx| {
            cx.stop_propagation();
            a.notice.clear();
            f(a, w, cx);
            cx.notify()
        }))
}
pub fn main_btn(
    cx: &Cx,
    ic: &'static str,
    v: impl Into<SharedString>,
    f: impl Fn(&mut Workspace, &mut Window, &mut Cx) + 'static,
) -> Stateful<Div> {
    button(cx, ic, v, WHITE, f)
        .bg(rgb(ACC))
        .text_color(rgb(WHITE))
        .px_3()
        .hover(|e| e.bg(rgb(0x874126)).text_color(rgb(WHITE)))
}
pub fn toggle(
    cx: &Cx,
    b: bool,
    t: &'static str,
    f: impl Fn(&mut Workspace, &mut Window, &mut Cx) + 'static,
) -> Stateful<Div> {
    button(
        cx,
        if b { "circle-check" } else { "square" },
        t,
        if b { ACC } else { SUB },
        f,
    )
    .when(b, |e| e.text_color(rgb(ACC)).bg(rgb(PALE)))
}
pub fn dot(on: bool) -> Div {
    div()
        .size(px(8.))
        .rounded_full()
        .flex_shrink_0()
        .bg(rgb(if on { GREEN } else { 0xc4bdb4 }))
}
pub const CATS: [(&str, &str); 9] = [
    ("基础信息", "layout-dashboard"),
    ("应用栈", "gallery-vertical-end"),
    ("网站", "globe"),
    ("数据库", "hard-drive"),
    ("算法", "frame"),
    ("容器", "inbox"),
    ("PVE", "cpu"),
    ("登录记录", "circle-user"),
    ("工作流", "replace"),
];
pub fn category(v: &str) -> &'static str {
    CATS.iter()
        .map(|c| c.0)
        .find(|&s| s == v)
        .unwrap_or("基础信息")
}
fn home_label(p: &Profile) -> String {
    format!("{} {} {} {}", p.name, p.dest(), p.group, p.user)
}
fn connect_new(a: &mut Workspace, w: &mut Window, c: &mut Cx) {
    a.queue.clear();
    a.edit(Profile::fresh(), w, c)
}
fn back(a: &mut Workspace, w: &mut Window, c: &mut Cx) {
    a.queue.clear();
    a.open_screen(Screen::Home, w, c)
}
fn local(a: &mut Workspace, w: &mut Window, c: &mut Cx) {
    a.local(false, w, c)
}
impl Workspace {
    fn comparison_sources(&self) -> impl Iterator<Item = &Session> {
        self.sessions
            .iter()
            .filter(|s| s.snapshot.is_some() || !s.excerpts.is_empty())
    }

    // Use the page and count only. Keep case identifiers out of taskbar titles.
    pub(super) fn update_title(&mut self, w: &mut Window) {
        let section = match self.screen {
            Screen::Home => "连接",
            Screen::Connect => "连接设置",
            Screen::History => "分析历史",
            Screen::Snips => "快捷指令",
            Screen::Settings => "设置",
            Screen::Online => "连接数据库",
            Screen::Session => self.cur().page,
        };
        let compare = section == "多机对照";
        let count = if compare {
            self.comparison_sources().count()
        } else {
            0
        };
        if self.title_state == Some((section, count)) {
            return;
        }
        self.title_state = Some((section, count));
        let title = if compare {
            format!("XYZ-SSH  ·  Rust  ·  {section}  ·  {count} 份")
        } else {
            format!("XYZ-SSH  ·  Rust  ·  {section}")
        };
        w.set_window_title(&title);
    }
}
impl Render for Workspace {
    fn render(&mut self, w: &mut Window, cx: &mut Cx) -> impl IntoElement {
        self.update_title(w);
        let mut top = row()
            .h(px(54.))
            .px_4()
            .bg(rgb(PAPER))
            .border_b_1()
            .border_color(rgb(LINE))
            .flex_shrink_0()
            .child(img(self.logo.clone()).size(px(29.)).rounded_md())
            .child(title("XYZ-SSH"))
            .child(sub("Rust").mr_3())
            .child(
                btn(cx, "layout-dashboard", "连接", back).when(self.screen == Screen::Home, |e| {
                    e.bg(rgb(PALE)).text_color(rgb(ACC))
                }),
            );
        let mut tabs = row().flex_1().id("tabs").overflow_x_scroll();
        let width = f32::from(w.viewport_size().width);
        let max_tabs = (((width - 742.) / 163.).floor() as usize).max(1);
        let index = self
            .sessions
            .iter()
            .position(|s| Some(s.id) == self.active)
            .unwrap_or(0);
        let start = index.saturating_sub(max_tabs - 1);
        if start > 0 {
            let prev = self.sessions[start - 1].id;
            tabs = tabs.child(btn(cx, "chevron-left", "", move |a, w, c| {
                a.select(prev, w, c)
            }));
        }
        for s in self.sessions.iter().skip(start).take(max_tabs) {
            let id = s.id;
            let selected = self.active == Some(id) && self.screen == Screen::Session;
            tabs = tabs.child(
                row()
                    .id(("tab", id))
                    .rounded_lg()
                    .flex_shrink_0()
                    .gap_0()
                    .when(selected, |e| {
                        e.bg(rgb(WHITE))
                            .border_1()
                            .border_color(rgb(LINE))
                            .shadow_sm()
                    })
                    .child(dot(s.connected).ml_2())
                    .child(btn(
                        cx,
                        "",
                        shorten(&s.profile.label(), 10),
                        move |a, w, c| a.select(id, w, c),
                    ))
                    .child(
                        btn(cx, "close", "", move |a, w, c| a.close(id, w, c)).text_color(rgb(SUB)),
                    ),
            )
        }
        if let Some(next) = self.sessions.get(start + max_tabs).map(|v| v.id) {
            tabs = tabs.child(btn(cx, "chevron-right", "", move |a, w, c| {
                a.select(next, w, c)
            }));
        }
        top = top
            .child(tabs)
            .child(btn(cx, "plus", "", connect_new))
            .child(btn(cx, "rotate-cw", "分析历史", |a, w, c| {
                a.open_screen(Screen::History, w, c)
            }))
            .child(btn(cx, "book-open", "快捷指令", |a, w, c| {
                a.open_screen(Screen::Snips, w, c)
            }))
            .child(btn(cx, "square-terminal", "本地终端", local))
            .child(btn(cx, "settings-2", "", |a, w, c| {
                a.open_screen(Screen::Settings, w, c)
            }));
        let body = match self.screen {
            Screen::Home => self.home_view(cx),
            Screen::Connect => self.connect_view(cx),
            Screen::History => self.history_view(cx),
            Screen::Snips => self.snips_view(cx),
            Screen::Settings => self.settings_view(cx),
            Screen::Online => self.online_view(cx),
            Screen::Session => self.workspace_view(w, cx),
        };
        col()
            .size_full()
            .bg(rgb(PAPER))
            .text_color(rgb(INK))
            .text_size(px(14.))
            .font_family("Microsoft YaHei UI")
            .track_focus(&self.focus)
            .capture_key_down(cx.listener(Self::key))
            .child(top)
            .when_some(self.image_job.as_ref(), |e, job| {
                e.child(
                    row()
                        .px_4()
                        .py_1()
                        .bg(rgb(PALE))
                        .flex_shrink_0()
                        .child(ico("folder-open").text_color(rgb(ACC)))
                        .child(ell(job.message.clone()).flex_1())
                        .child(btn(cx, "close", "停止读取", |a, _, _| {
                            if let Some(job) = &mut a.image_job {
                                job.cancel();
                            }
                        })),
                )
            })
            .when(!self.notice.is_empty(), |e| {
                e.child(
                    row()
                        .px_4()
                        .py_1()
                        .bg(rgb(0xffefd9))
                        .child(ico("info"))
                        .child(ell(self.notice.clone()).flex_1())
                        .child(btn(cx, "close", "", |_, _, _| {})),
                )
            })
            .child(body)
    }
}
impl Workspace {
    pub fn retain_visible(&mut self, cx: &App) {
        let q = value(&self.form["saved"], cx);
        self.selected.retain(|k| {
            self.config
                .profiles
                .iter()
                .any(|p| &p.id == k && matches_all(&home_label(p), &q))
        });
    }
    fn home_view(&self, cx: &Cx) -> Div {
        let query = value(&self.form["saved"], cx);
        let shown: Vec<_> = self
            .config
            .profiles
            .iter()
            .filter(|p| matches_all(&home_label(p), &query))
            .collect();
        let count = shown.len();
        let mut list = scroll("saved-list").p_2();
        if shown.is_empty() {
            let no = self.config.profiles.is_empty();
            list = list.child(
                col()
                    .size_full()
                    .justify_center()
                    .items_center()
                    .gap_3()
                    .child(
                        ico(if no { "network" } else { "search" })
                            .size(px(42.))
                            .text_color(rgb(0xb7ada3)),
                    )
                    .child(title(if no {
                        "还没有保存的连接"
                    } else {
                        "没有匹配的连接"
                    }))
                    .child(sub(if no {
                        "保存 SSH 连接后，可在这里快速打开或批量连接。"
                    } else {
                        "换个名称、地址或分组试试。"
                    }))
                    .when(no, |e| {
                        e.child(
                            btn(cx, "plus", "添加第一台服务器", connect_new).text_color(rgb(ACC)),
                        )
                    }),
            );
        }
        for (i, p) in shown.into_iter().enumerate() {
            let (id, p1, p2) = (p.id.clone(), p.clone(), p.clone());
            let checked = self.selected.contains(&id);
            list = list.child(
                row()
                    .id(("saved", i))
                    .px_2()
                    .h(px(68.))
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .flex_shrink_0()
                    .when(checked, |e| e.bg(rgb(PALE)))
                    .hover(|e| e.bg(rgb(PAPER)))
                    .child(
                        btn(
                            cx,
                            if checked { "circle-check" } else { "square" },
                            "",
                            move |a, _, _| {
                                a.confirm_delete = false;
                                if !a.selected.remove(&id) {
                                    a.selected.insert(id.clone());
                                }
                            },
                        )
                        .text_color(rgb(ACC)),
                    )
                    .child(
                        col()
                            .flex_1()
                            .child(ell(p.label()).font_weight(FontWeight::SEMIBOLD))
                            .child(sub(p.dest()).truncate()),
                    )
                    .child(tag(if p.group.is_empty() {
                        "未分组".to_string()
                    } else {
                        shorten(&p.group, 12)
                    }))
                    .child(btn(cx, "settings-2", "编辑", move |a, w, c| {
                        a.queue.clear();
                        a.edit(p1.clone(), w, c)
                    }))
                    .child(
                        btn(cx, "arrow-right", "连接", move |a, w, c| {
                            a.queue.clear();
                            a.connect(p2.clone(), Zeroizing::new(String::new()), w, c)
                        })
                        .text_color(rgb(ACC)),
                    ),
            )
        }
        let left = card()
            .w(px(294.))
            .flex_shrink_0()
            .id("home-actions")
            .overflow_y_scroll()
            .p_6()
            .gap_3()
            .child(
                col()
                    .flex_shrink_0()
                    .rounded_lg()
                    .p_4()
                    .bg(rgb(0x233449))
                    .gap_2()
                    .child(
                        ico("square-terminal")
                            .size(px(34.))
                            .text_color(rgb(0xa9ddce)),
                    )
                    .child(
                        div()
                            .text_color(rgb(WHITE))
                            .text_size(px(21.))
                            .font_weight(FontWeight::SEMIBOLD)
                            .child("连接服务器"),
                    )
                    .child(sub("SSH    /    SFTP    /    只读分析").text_color(rgb(0xc3d0dd))),
            )
            .child(main_btn(cx, "plus", "新建 SSH 连接", connect_new).h(px(41.)))
            .child(
                btn(cx, "folder", "只读分析 E01 镜像", |a, _, _| {
                    a.pick_images()
                })
                .justify_start(),
            )
            .child(
                btn(cx, "folder-open", "打开本地数据库", |a, w, c| {
                    a.open_db_file(w, c)
                })
                .justify_start(),
            )
            .child(
                btn(cx, "rotate-cw", "查看分析历史", |a, w, c| {
                    a.open_screen(Screen::History, w, c)
                })
                .justify_start(),
            )
            .child(btn(cx, "square-terminal", "Windows PowerShell", local).justify_start())
            .child(
                btn(cx, "square-terminal", "命令提示符", |a, w, c| {
                    a.local(true, w, c)
                })
                .justify_start(),
            )
            .child(
                btn(cx, "external-link", "远程桌面", |a, _, _| {
                    if let Err(e) = launch("mstsc.exe", &[]) {
                        a.notice = e
                    }
                })
                .justify_start(),
            )
            .child(fill())
            .child(sub(format!("v{VERSION}    ·    Windows x64")));
        let selected = self.selected.len();
        let right = card()
            .flex_1()
            .child(
                bar()
                    .child(title("已保存的连接"))
                    .child(tag(count.to_string()))
                    .child(inp(&self.form["saved"])),
            )
            .child(list)
            .child(
                row()
                    .border_t_1()
                    .border_color(rgb(LINE))
                    .px_3()
                    .h(px(54.))
                    .flex_shrink_0()
                    .child(btn(
                        cx,
                        "check",
                        if selected > 0 && selected == count {
                            "取消选择"
                        } else {
                            "全选结果"
                        },
                        move |a, _, cx| {
                            let q = value(&a.form["saved"], cx);
                            a.confirm_delete = false;
                            if a.selected.len() == count {
                                a.selected.clear()
                            } else {
                                a.selected = a
                                    .config
                                    .profiles
                                    .iter()
                                    .filter(|p| matches_all(&home_label(p), &q))
                                    .map(|p| p.id.clone())
                                    .collect()
                            }
                        },
                    ))
                    .child(fill())
                    .when(selected > 0, |e| {
                        e.child(
                            btn(
                                cx,
                                "delete",
                                if self.confirm_delete {
                                    "确认删除所选连接"
                                } else {
                                    "删除所选"
                                },
                                |a, _, _| {
                                    if a.confirm_delete {
                                        a.config.profiles.retain(|p| !a.selected.contains(&p.id));
                                        a.selected.clear();
                                        a.persist();
                                        a.confirm_delete = false
                                    } else {
                                        a.confirm_delete = true
                                    }
                                },
                            )
                            .text_color(rgb(RED)),
                        )
                        .child(main_btn(
                            cx,
                            "network",
                            format!("连接所选  {selected}"),
                            |a, w, c| {
                                a.queue = a
                                    .config
                                    .profiles
                                    .iter()
                                    .filter(|p| a.selected.contains(&p.id))
                                    .cloned()
                                    .collect();
                                a.proceed(w, c)
                            },
                        ))
                    }),
            );
        row()
            .flex_1()
            .min_h_0()
            .items_stretch()
            .p_5()
            .gap_5()
            .child(left)
            .child(right)
    }
    fn connect_view(&self, cx: &Cx) -> Div {
        let p = &self.editing;
        let f = &self.form;
        let mut actions = row()
            .child(btn(cx, "arrow-left", "返回", back))
            .child(fill());
        if !self.queue.is_empty() {
            actions = actions.child(btn(cx, "chevron-right", "跳过此台", |a, w, c| {
                a.proceed(w, c)
            }))
        }
        let forget = p.stored();
        col().flex_1().justify_center().items_center().p_4().child(
            card()
                .w(px(710.))
                .max_h_full()
                .child(
                    bar()
                        .child(ico("network").text_color(rgb(ACC)))
                        .child(title("SSH 连接"))
                        .child(fill())
                        .when(!self.queue.is_empty(), |e| {
                            e.child(tag(format!("剩余 {} 台", self.queue.len())))
                        }),
                )
                .child(
                    col()
                        .id("edit")
                        .overflow_y_scroll()
                        .gap_3()
                        .p_5()
                        .child(
                            row()
                                .child(field("名称", &f["name"]))
                                .child(field("分组", &f["group"])),
                        )
                        .child(
                            row()
                                .child(field("主机地址", &f["host"]))
                                .child(div().w(px(105.)).child(field("端口", &f["port"])))
                                .child(field("用户名", &f["user"])),
                        )
                        .child(
                            row()
                                .items_end()
                                .child(field(
                                    if forget {
                                        "密码已保存，留空即可复用"
                                    } else {
                                        "登录密码 / 私钥口令"
                                    },
                                    &f["pass"],
                                ))
                                .child(field("私钥", &f["key"]))
                                .child(btn(cx, "folder", "选择", |a, w, c| {
                                    if let Some(path) = rfd::FileDialog::new().pick_file() {
                                        set(&a.form["key"], path.to_string_lossy(), w, c)
                                    }
                                })),
                        )
                        .child(
                            row()
                                .child(toggle(cx, p.remember, "记住登录密码", |a, _, _| {
                                    a.editing.remember = !a.editing.remember
                                }))
                                .when(forget, |e| {
                                    e.child(btn(cx, "delete", "忘记密码", |a, _, _| {
                                        a.editing.forget();
                                        a.editing.remember = false;
                                        if let Some(p) = a
                                            .config
                                            .profiles
                                            .iter_mut()
                                            .find(|p| p.id == a.editing.id)
                                        {
                                            p.forget();
                                            p.remember = false;
                                        }
                                        a.persist();
                                    }))
                                })
                                .child(sub("仅在登录成功后由当前 Windows 账户加密保存")),
                        )
                        .child(div().h(px(1.)).bg(rgb(LINE)))
                        .child(field("分析范围", &f["root"]))
                        .child(
                            row()
                                .child(toggle(cx, p.auto, "连接后自动分析", |a, _, _| {
                                    a.editing.auto = !a.editing.auto
                                }))
                                .child(toggle(cx, p.deep, "深入分析", |a, _, _| {
                                    a.editing.deep = !a.editing.deep
                                }))
                                .child(sub("通过 SFTP 仅读取文件")),
                        ),
                )
                .child(
                    actions
                        .border_t_1()
                        .border_color(rgb(LINE))
                        .p_3()
                        .child(btn(cx, "check", "仅保存", |a, w, c| {
                            a.save_form(false, w, c)
                        }))
                        .child(main_btn(cx, "arrow-right", "保存并连接", |a, w, c| {
                            a.save_form(true, w, c)
                        })),
                ),
        )
    }
    fn history_view(&self, cx: &Cx) -> Div {
        let q = value(&self.form["history"], cx);
        let mut body = scroll("history").p_3().child(
            sub(
                "默认显示「分析数据-Rust」中的归档。手动选择目录后可打开每个来源最近的一份，最多 8 份。",
            )
            .px_2()
            .py_2()
            .flex_shrink_0(),
        );
        if self.archive_list.is_empty() {
            body = body.child(sub("当前目录没有归档。可选择旧版历史目录，离线查看报告。").p_5())
        }
        for (i, (name, path)) in self
            .archive_list
            .iter()
            .enumerate()
            .filter(|(_, v)| matches_all(&v.0, &q))
        {
            let path = path.clone();
            body = body.child(
                row()
                    .id(("history", i))
                    .flex_shrink_0()
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .py_3()
                    .child(ico("folder").text_color(rgb(ACC)))
                    .child(ell(name.clone()).flex_1())
                    .child(btn(cx, "arrow-right", "打开", move |a, _, _| {
                        a.load_archive(path.clone())
                    })),
            )
        }
        col().flex_1().p_5().child(
            card()
                .flex_1()
                .child(
                    bar()
                        .child(title("分析历史"))
                        .child(inp(&self.form["history"]))
                        .child(btn(cx, "folder", "分析 E01", |a, _, _| a.pick_images()))
                        .child(btn(cx, "folder-open", "选择历史目录", |a, _, _| {
                            if let Some(path) = rfd::FileDialog::new().pick_folder() {
                                a.load_archive(path)
                            }
                        })),
                )
                .child(body),
        )
    }
    fn settings_view(&self, cx: &Cx) -> Div {
        col().flex_1().items_center().pt_8().child(
            card()
                .w(px(690.))
                .p_6()
                .gap_4()
                .child(title("设置"))
                .child(
                    row()
                        .child(sub("终端字号"))
                        .child(fill())
                        .child(btn(cx, "minus", "", |a, _, _| {
                            a.config.font = (a.config.font - 1).max(12);
                            a.persist();
                        }))
                        .child(tag(self.config.font.to_string()))
                        .child(btn(cx, "plus", "", |a, _, _| {
                            a.config.font = (a.config.font + 1).min(24);
                            a.persist();
                        })),
                )
                .child(
                    row()
                        .child(sub("终端背景"))
                        .child(fill())
                        .child(toggle(cx, !self.config.dark, "雾蓝", |a, _, _| {
                            a.config.dark = false;
                            a.persist();
                        }))
                        .child(toggle(cx, self.config.dark, "深海", |a, _, _| {
                            a.config.dark = true;
                            a.persist();
                        })),
                )
                .child(sub(format!("连接及偏好　{}", store::home().display())))
                .child(sub(format!("分析归档　{}", store::archive_dir().display())))
                .child(
                    row()
                        .child(tag("AGPL-3.0-only"))
                        .child(sub(format!("XYZ-SSH  {VERSION}    Rust   /   GPUI")))
                        .child(fill())
                        .child(btn(cx, "arrow-left", "返回连接", back)),
                ),
        )
    }
    fn edit_snip(&mut self, i: Option<usize>, w: &mut Window, cx: &mut Cx) {
        self.snip = i;
        let s = i
            .and_then(|j| self.config.snippets.get(j))
            .cloned()
            .unwrap_or_default();
        for (k, v) in [
            ("category", s.category),
            ("title", s.title),
            ("code", s.command),
        ] {
            set(&self.form[k], v, w, cx)
        }
    }
    fn snips_view(&self, cx: &Cx) -> Div {
        let q = value(&self.form["snips"], cx);
        let mut body = scroll("cmds").p_3();
        for (i, s) in
            self.config.snippets.iter().enumerate().filter(|(_, s)| {
                matches_all(&format!("{} {} {}", s.title, s.category, s.command), &q)
            })
        {
            let text = s.command.clone();
            let copy = text.clone();
            body = body.child(
                row()
                    .id(("snip", i))
                    .flex_shrink_0()
                    .py_2()
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .child(tag(s.category.clone()))
                    .child(
                        col()
                            .flex_1()
                            .child(ell(s.title.clone()))
                            .child(sub(text.clone()).font_family("Consolas").truncate()),
                    )
                    .child(btn(cx, "copy", "", move |a, _, c| a.copy(copy.clone(), c)))
                    .child(btn(cx, "settings-2", "编辑", move |a, w, c| {
                        a.edit_snip(Some(i), w, c)
                    }))
                    .when(self.current().is_some_and(|s| s.term.is_some()), |e| {
                        e.child(
                            btn(cx, "arrow-right", "填入", move |a, w, c| {
                                let id = a.cur().id;
                                a.select(id, w, c);
                                a.page("终端", w, c);
                                let f = &a.cur().f["command"];
                                set(f, text.clone(), w, c);
                                f.update(c, |f, c| f.focus(w, c))
                            })
                            .text_color(rgb(ACC)),
                        )
                    }),
            )
        }
        col().flex_1().p_4().child(
            card()
                .flex_1()
                .child(
                    bar()
                        .child(title("快捷指令"))
                        .child(tag(self.config.snippets.len().to_string()))
                        .child(inp(&self.form["snips"]))
                        .child(btn(cx, "plus", "新建指令", |a, w, c| {
                            a.edit_snip(None, w, c)
                        })),
                )
                .child(body)
                .child(
                    col()
                        .p_4()
                        .gap_2()
                        .bg(rgb(PAPER))
                        .child(
                            row()
                                .child(field("分类", &self.form["category"]))
                                .child(field("名称", &self.form["title"])),
                        )
                        .child(
                            row()
                                .child(inp(&self.form["code"]))
                                .when_some(self.snip, |e, i| {
                                    e.child(btn(cx, "delete", "删除", move |a, w, c| {
                                        a.config.snippets.remove(i);
                                        a.edit_snip(None, w, c);
                                        a.persist();
                                    }))
                                })
                                .child(main_btn(cx, "check", "保存指令", |a, w, c| {
                                    let v = |k: &str| value(&a.form[k], c);
                                    let s = Snippet {
                                        title: v("title"),
                                        category: v("category"),
                                        command: v("code"),
                                    };
                                    if s.command.trim().is_empty() || s.title.trim().is_empty() {
                                        a.notice = "请填写指令名称和命令".into();
                                        return;
                                    }
                                    if let Some(i) = a.snip {
                                        a.config.snippets[i] = s
                                    } else {
                                        a.config.snippets.push(s)
                                    }
                                    a.persist();
                                    a.edit_snip(None, w, c)
                                })),
                        )
                        .child(sub(
                            "指令以明文保存在本机，请勿写入密码。填入终端后可手动发送。",
                        )),
                ),
        )
    }
}

impl Workspace {
    fn nav(&self, cx: &Cx, k: &'static str, icon: &'static str, n: usize) -> Stateful<Div> {
        let selected = self.cur().page == k;
        button(
            cx,
            icon,
            k,
            if selected { ACC } else { SUB },
            move |a, w, c| {
                if !value(&a.cur().f["find"], c).is_empty() {
                    set(&a.cur().f["find"], "", w, c)
                }
                a.page(k, w, c);
            },
        )
        .h(px(36.))
        .justify_start()
        .w_full()
        .gap_3()
        .when(n > 0, |e| e.child(fill()).child(sub(n.to_string())))
        .when(selected, |e| {
            e.bg(rgb(PALE))
                .text_color(rgb(ACC))
                .font_weight(FontWeight::SEMIBOLD)
        })
    }
    fn workspace_view(&mut self, w: &mut Window, cx: &mut Cx) -> Div {
        let s = self.cur();
        let local = s.kind == Kind::Local;
        let ssh = s.kind == Kind::Ssh;
        let mut side = col()
            .w(px(213.))
            .border_r_1()
            .border_color(rgb(LINE))
            .flex_shrink_0()
            .p_3()
            .gap_2()
            .child(
                row()
                    .h(px(34.))
                    .child(title(if local {
                        "本地会话"
                    } else {
                        "分析项目"
                    }))
                    .child(fill())
                    .child(btn(cx, "panel-left-close", "", |a, _, _| a.compact = true)),
            );
        if local {
            side = side
                .child(self.nav(cx, "终端", "square-terminal", 0))
                .child(fill())
        } else {
            let mut menu = scroll(format!("nav-{}", s.id)).gap_1();
            if s.kind == Kind::Data {
                menu = menu.child(self.nav(cx, "数据库", "hard-drive", 0))
            } else {
                side = side.child(Input::new(&s.f["find"]));
                for (k, icon) in CATS {
                    menu = menu.child(self.nav(
                        cx,
                        k,
                        icon,
                        s.findings().iter().filter(|v| v.category == k).count(),
                    ))
                }
                menu = menu.child(self.nav(cx, "多机对照", "panel-left", 0));
            }
            side = side.child(menu);
            if ssh {
                side = side
                    .child(div().h(px(1.)).bg(rgb(LINE)))
                    .child(self.nav(cx, "搜索服务器", "search", s.found.len()))
                    .child(self.nav(cx, "终端", "square-terminal", 0))
                    .child(self.nav(cx, "远程文件", "folder", 0));
            }
            if let Some(path) = s.archive.clone() {
                side = side.child(
                    btn(cx, "folder-open", "打开本次归档", move |a, _, _| {
                        if let Err(e) = launch("explorer.exe", &[&path.to_string_lossy()]) {
                            a.notice = e
                        }
                    })
                    .justify_start()
                    .text_color(rgb(SUB)),
                );
            }
        }
        let id = s.id;
        let mut content = col().flex_1().bg(rgb(WHITE));
        if s.confirm_close {
            content = content.child(
                bar()
                    .bg(rgb(0xffefdf))
                    .child(ell(
                        "关闭会结束本次会话，未保存的草稿和未导出的摘录会丢失。",
                    ))
                    .child(fill())
                    .child(btn(cx, "", "取消", |a, _, _| {
                        a.tab().confirm_close = false
                    }))
                    .child(main_btn(cx, "close", "确认关闭", move |a, w, c| {
                        a.close(id, w, c)
                    })),
            )
        }
        if let Some(fp) = &s.trust {
            content = content.child(
                col()
                    .p_5()
                    .bg(rgb(0xfff4df))
                    .gap_2()
                    .child(title("请核对 SSH 主机指纹"))
                    .child(s.profile.dest())
                    .child(fp.clone())
                    .child(
                        row()
                            .child(btn(cx, "close", "拒绝", |a, _, _| {
                                if let Some(t) = &a.cur().term {
                                    t.confirm(false)
                                }
                                a.tab().trust = None
                            }))
                            .child(main_btn(
                                cx,
                                "check",
                                "指纹一致，继续连接",
                                |a, _, _| {
                                    if let Some(t) = &a.cur().term {
                                        t.confirm(true)
                                    }
                                    a.tab().trust = None
                                },
                            )),
                    ),
            )
        }
        let status = row()
            .flex_shrink_0()
            .px_3()
            .h(px(32.))
            .border_t_1()
            .border_color(rgb(LINE))
            .bg(rgb(PAPER))
            .child(dot(s.connected || s.snapshot.is_some()))
            .child(sub(s.status.clone()).truncate())
            .child(fill())
            .child(sub(s.scan_msg.clone()).truncate())
            .child(tag(if s.kind == Kind::Archive {
                "离线"
            } else if s.kind == Kind::Data {
                "数据快照"
            } else {
                "UTF-8"
            }));
        let query = s.kind != Kind::Data && !local && !value(&s.f["find"], cx).trim().is_empty();
        let main = if query {
            self.analysis_view(true, cx)
        } else {
            match s.page {
                "终端" => self.console_view(w, cx),
                "搜索服务器" => self.search_view(cx),
                "远程文件" => self.files_view(w, cx),
                "多机对照" => self.compare_view(w, cx),
                "数据库" if s.db.is_some() || s.kind == Kind::Data => self.db_view(cx),
                _ => self.analysis_view(false, cx),
            }
        };
        row()
            .items_stretch()
            .flex_1()
            .min_h_0()
            .gap_0()
            .child(if !self.compact {
                side
            } else {
                col()
                    .p_1()
                    .child(btn(cx, "panel-left-open", "", |a, _, _| a.compact = false))
            })
            .child(content.child(main).child(status))
    }
    fn compare_view(&self, w: &Window, cx: &Cx) -> Div {
        let sessions = self.comparison_sources().collect::<Vec<_>>();
        let n = sessions.len();
        let visible = (((f32::from(w.viewport_size().width)
            - if self.compact { 75. } else { 245. })
            / 300.) as usize)
            .clamp(2, 6);
        let first = self.cur().compare_from.min(n.saturating_sub(visible));
        let mut grid = row()
            .id("comparison")
            .overflow_hidden()
            .items_stretch()
            .flex_1()
            .min_h_0()
            .p_3();
        for s in sessions.into_iter().skip(first).take(visible) {
            let id = s.id;
            let mut side = card().id(("cmp", id)).flex_1().child(
                bar().child(ell(s.profile.label()).flex_1()).child(btn(
                    cx,
                    "arrow-right",
                    "查看",
                    move |a, w, c| {
                        a.select(id, w, c);
                        let page = a.cur().overview();
                        set(&a.cur().f["find"], "", w, c);
                        a.page(page, w, c)
                    },
                )),
            );
            let mut body = scroll(format!("compare-{id}")).gap_2().p_3().child(
                sub(if s.profile.host.is_empty() {
                    s.db_path.clone()
                } else {
                    archive::origin(&s.profile.host, s.profile.port)
                })
                .flex_shrink_0(),
            );
            if !s.excerpts.is_empty() {
                body = body.child(tag(format!("已选摘录　{} 项", s.excerpts.len())));
            }
            for (name, _) in CATS {
                let mut rows: Vec<_> = s.findings().iter().filter(|v| v.category == name).collect();
                if rows.is_empty() {
                    continue;
                }
                rows.sort_by_key(|r| crate::review::rank(&r.label));
                body = body.child(tag(format!("{name}　{}", rows.len())));
                for r in rows.into_iter().take(8) {
                    body = body.child(
                        sub(format!("{}　{}", r.label, shorten(&r.value, 100))).flex_shrink_0(),
                    )
                }
            }
            side = side.child(body);
            grid = grid.child(side)
        }
        col()
            .flex_1()
            .child(
                bar()
                    .child(title("多机对照"))
                    .child(sub(format!("共 {n} 份 · 每类前 8 项")).truncate())
                    .when(first > 0, |e| {
                        e.child(btn(cx, "chevron-left", "前一台", move |a, _, _| {
                            a.tab().compare_from = first - 1
                        }))
                    })
                    .when(n > first + visible, |e| {
                        e.child(btn(cx, "chevron-right", "后一台", move |a, _, _| {
                            a.tab().compare_from = first + 1
                        }))
                    })
                    .child(fill())
                    .child(btn(cx, "plus", "添加服务器", back))
                    .child(btn(cx, "arrow-down", "全部 JSON", |a, _, _| {
                        a.report(true, true)
                    }))
                    .child(main_btn(cx, "arrow-down", "合并报告", |a, _, _| {
                        a.report(true, false)
                    })),
            )
            .when(n < 2, |e| {
                e.child(sub("可再连接一台服务器，或打开已有归档进行对照。").p_4())
            })
            .child(grid)
    }
    pub fn analysis_view(&self, search: bool, cx: &Cx) -> Div {
        let s = self.cur();
        let q = value(&s.f["find"], cx);
        let id = s.id;
        let mut tools = bar()
            .child(title(if search { "分析搜索" } else { s.page }))
            .child(fill());
        if s.remote.is_some() {
            if let Some(stop) = s.scan.clone() {
                tools = tools.child(btn(cx, "pause", "停止分析", move |_, _, _| {
                    stop.store(true, Ordering::Relaxed)
                }))
            } else {
                tools = tools
                    .child(inp(&s.f["work"]))
                    .child(btn(cx, "rotate-cw", "快速分析", move |a, _, c| {
                        a.analyze(id, value(&a.cur().f["work"], c), false)
                    }))
                    .child(main_btn(cx, "frame", "深入分析", move |a, _, c| {
                        a.analyze(id, value(&a.cur().f["work"], c), true)
                    }))
            }
        }
        if s.snapshot.is_some() {
            tools = tools
                .child(btn(cx, "arrow-down", "报告", |a, _, _| {
                    a.report(false, false)
                }))
                .child(btn(cx, "", "JSON", |a, _, _| a.report(false, true)))
        }
        let mut main = col().flex_1().child(tools);
        if s.page == "网站" && !search {
            let business = s
                .account_tables
                .values()
                .filter(|&&kind| kind == xyz_database::AccountKind::Website)
                .count();
            let roles = s.account_tables.len() - business;
            let note = if s.loading_db {
                "正在读取快照，完成后会自动统计账号字段。".into()
            } else if s.db.is_none() {
                "尚未加载业务快照。可在数据库页打开授权的数据副本。".into()
            } else if s.account_tables.is_empty() {
                "当前快照未识别到业务账号表或数据库角色表。".into()
            } else {
                format!("当前快照　业务账号表 {business} 张　数据库角色表 {roles} 张")
            };
            main = main.child(
                row()
                    .px_4()
                    .py_2()
                    .bg(rgb(PAPER))
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .child(col().flex_1().gap_1().child(ell(note)).child(sub(
                        "表结构仅作分类依据。登录问题请通过网站找回或联系管理员重置。",
                    )))
                    .child(btn(cx, "database", "查看数据库", |a, w, c| {
                        let s = a.tab();
                        s.db_sources = false;
                        if let Some(summary) = &s.accounts {
                            s.show_accounts = summary.kind == xyz_database::AccountKind::Website;
                        }
                        a.page("数据库", w, c);
                    })),
            );
        }
        if s.page == "数据库" && !search {
            main = main.child(
                bar()
                    .child(
                        sub(if s.db_msg.is_empty() {
                            "选择数据文件或指定在线业务表".to_owned()
                        } else {
                            s.db_msg.clone()
                        })
                        .truncate()
                        .flex_1(),
                    )
                    .child(btn(cx, "folder-open", "本地文件", |a, w, c| {
                        a.open_db_file(w, c)
                    }))
                    .child(btn(cx, "network", "连接数据库", |a, w, c| {
                        a.open_online(w, c)
                    })),
            )
        }
        if s.preview.is_some() {
            main = main.child(
                row()
                    .px_4()
                    .py_1()
                    .child(sub("本机静态预览仅显示经过滤的页面结构与文本"))
                    .child(fill())
                    .child(btn(cx, "external-link", "打开预览", |a, _, c| {
                        if let Some(p) = &a.cur().preview {
                            c.open_url(&p.url())
                        }
                    }))
                    .child(btn(cx, "close", "停止预览", |a, _, _| {
                        a.tab().preview = None
                    })),
            )
        }
        let mut found: Vec<_> = s
            .findings()
            .iter()
            .enumerate()
            .filter(|(_, r)| {
                if search {
                    matches_all(
                        &format!("{} {} {} {}", r.category, r.label, r.value, r.path),
                        &q,
                    )
                } else {
                    r.category == s.page
                }
            })
            .collect();
        found.sort_by_key(|(_, r)| crate::review::rank(&r.label));
        let n = found.len();
        let host = s.findings().iter().any(|r| {
            r.category == "PVE"
                && matches!(
                    r.label.as_str(),
                    "现存 QEMU 虚拟机" | "pve-manager 版本" | "PVE 管理端口"
                )
        });
        if host && !search && matches!(s.page, "PVE" | "网站" | "数据库" | "基础信息") {
            main = main.child(row().bg(rgb(0xf0f5fa)).px_4().py_2()
                .child(ico("cpu").text_color(rgb(0x416586)))
                .child(div().flex_1().text_color(rgb(0x375a78)).text_size(px(13.))
                    .child("这是 PVE 宿主机。要查看虚拟机内的网站、数据库或日志，请分别连接对应来宾，再用「多机对照」汇总。"))
                .child(btn(cx,"plus","添加连接",back)));
        }
        if let Some(trace) = s
            .findings()
            .iter()
            .find(|v| v.label == "已达到分析上限" || v.label == "分析范围无效")
        {
            main = main.child(
                row()
                    .px_4()
                    .py_2()
                    .bg(rgb(0xfff2e3))
                    .child(ico("triangle-alert").text_color(rgb(ACC)))
                    .child(
                        div()
                            .text_size(px(13.))
                            .text_color(rgb(ACC))
                            .child(format!("{}　{}", trace.label, trace.value)),
                    ),
            );
        }
        let mut body = scroll(format!("{}-{}-{}-{}", id, s.page, search, s.result_page))
            .px_4()
            .py_2();
        if n == 0 {
            let hint = if s.scan.is_some() {
                "正在读取服务器文件，完成后将自动显示结果"
            } else if search {
                "没有匹配的分析项目"
            } else if s.snapshot.is_some() {
                "当前范围没有匹配记录。可在基础信息中核对读取失败次数和采集范围。"
            } else {
                "分析完成后，结果会显示在这里"
            };
            body = body.child(
                col()
                    .pt_12()
                    .gap_3()
                    .items_center()
                    .child(ico("inbox").size(px(36.)).text_color(rgb(SUB)))
                    .child(sub(hint)),
            )
        }
        for (i, r) in found.into_iter().skip(s.result_page * 70).take(70) {
            let detail = s.expanded == Some(i);
            let c = category(&r.category);
            let path = r.path.clone();
            let db = path.clone();
            let text = r.value.clone();
            let mut title = row()
                .child(
                    div()
                        .w(px(210.))
                        .flex_shrink_0()
                        .child(ell(r.label.clone()).font_weight(FontWeight::SEMIBOLD)),
                )
                .child(ell(shorten(&r.value, 300)).flex_1())
                .when(search, |e| {
                    e.child(
                        btn(cx, "", c, move |a, w, cx| {
                            set(&a.cur().f["find"], "", w, cx);
                            a.page(c, w, cx)
                        })
                        .text_color(rgb(ACC)),
                    )
                });
            if s.remote.is_some() {
                if tables::db_path(&path) {
                    title = title.child(
                        btn(cx, "hard-drive", "预览表", move |a, w, c| {
                            set(&a.cur().f["find"], "", w, c);
                            a.tab().page = "数据库";
                            a.load_db(db.clone())
                        })
                        .text_color(rgb(ACC)),
                    )
                }
                if path.to_lowercase().ends_with(".html") || path.to_lowercase().ends_with(".htm") {
                    let html = path.clone();
                    title = title.child(btn(cx, "globe", "静态预览", move |a, _, _| {
                        a.preview_html(html.clone())
                    }))
                }
                if path.starts_with('/') {
                    title = title.child(btn(cx, "folder", "", move |a, w, c| a.locate(&path, w, c)))
                }
            }
            body = body.child(
                col()
                    .id(("result", i))
                    .flex_shrink_0()
                    .border_b_1()
                    .border_color(rgb(LINE))
                    .py_2()
                    .px_2()
                    .cursor_pointer()
                    .gap_1()
                    .hover(|e| e.bg(rgb(PAPER)))
                    .child(
                        title
                            .child(btn(cx, "copy", "", move |a, _, c| a.copy(text.clone(), c)))
                            .child(ico(if detail { "chevron-up" } else { "chevron-down" })),
                    )
                    .when(detail, |e| {
                        e.child(
                            col()
                                .p_2()
                                .gap_1()
                                .bg(rgb(PAPER))
                                .child(
                                    div()
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .child(r.label.clone()),
                                )
                                .child(div().child(shorten(&r.value, 8192)))
                                .child(sub(r.path.clone())),
                        )
                    })
                    .when(!detail, |e| {
                        e.child(sub(r.path.clone()).truncate().flex_shrink_0())
                    })
                    .on_click(cx.listener(move |a, _, _, c| {
                        a.tab().expanded = if detail { None } else { Some(i) };
                        c.notify()
                    })),
            )
        }
        main.child(body).child(
            row()
                .px_4()
                .py_1()
                .border_t_1()
                .border_color(rgb(LINE))
                .child(sub(format!("{n} 条记录")))
                .child(fill())
                .when(s.result_page > 0, |e| {
                    e.child(btn(cx, "chevron-left", "上一页", |a, _, _| {
                        a.tab().result_page -= 1
                    }))
                })
                .when(n > 70, |e| {
                    e.child(sub(format!("{} / {}", s.result_page + 1, n.div_ceil(70))))
                })
                .when(n > (s.result_page + 1) * 70, |e| {
                    e.child(btn(cx, "chevron-right", "下一页", |a, _, _| {
                        a.tab().result_page += 1
                    }))
                }),
        )
    }
}
