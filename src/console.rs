use super::*;
use vt100::Color;
fn color(c: Color, fallback: u32) -> u32 {
    match c {
        Color::Default => fallback,
        Color::Rgb(r, g, b) => u32::from_be_bytes([0, r, g, b]),
        Color::Idx(i) if i < 16 => [
            0x151d29, 0xf28482, 0x94d4ab, 0xf0ca86, 0x88afe5, 0xcaa1df, 0x82d2cc, 0xdee6ee,
            0x8596ae, 0xffa59a, 0xacf3c4, 0xffe4ab, 0xa4cbff, 0xe6b9ff, 0xa7f4f4, 0xffffff,
        ][i as usize],
        Color::Idx(i) if i >= 232 => 0x010101 * (8 + 10 * u32::from(i - 232)),
        Color::Idx(i) => {
            let i = i - 16;
            let f = |j: u8| [0, 95, 135, 175, 215, 255][j as usize];
            u32::from_be_bytes([0, f(i / 36), f(i / 6 % 6), f(i % 6)])
        }
    }
}
impl Workspace {
    pub fn send(&mut self, w: &mut Window, cx: &mut Cx) {
        let s = self.tab();
        let cmd = value(&s.f["command"], cx);
        if cmd.contains(['\r', '\n', '\0']) {
            self.notice = "请逐行发送命令".into();
            return;
        }
        if let Some(t) = s.term.as_ref().filter(|_| s.connected) {
            t.write(format!("{cmd}\r").as_bytes());
            s.vt.screen_mut().set_scrollback(0);
            set(&s.f["command"], "", w, cx);
            w.focus(&s.focus, cx)
        } else {
            self.notice = "终端已断开".into()
        }
    }
    pub fn console_view(&mut self, w: &mut Window, cx: &mut Cx) -> Div {
        let font = self.config.font as f32;
        let height = (font * 1.42).ceil();
        let width = font * 0.55;
        let bg = if self.config.dark { 0x101923 } else { 0x223146 };
        let area = w.viewport_size();
        let mut cols = ((f32::from(area.width) - if self.compact { 80. } else { 252. }) / width)
            .clamp(30., 320.) as u16;
        let allowance = if self.cur().monitor.is_some() {
            279.
        } else {
            247.
        };
        let rows = ((f32::from(area.height) - allowance) / height).clamp(6., 110.) as u16;
        let s = self.tab();
        let (old_rows, old_cols) = s.vt.screen().size();
        if area.width < px(400.) || area.height < px(290.) {
            return col().flex_1().bg(rgb(bg));
        }
        // Avoid truncating the second half of a full-width character on resize.
        while cols > 12
            && cols < old_cols
            && (0..old_rows).any(|r| s.vt.screen().cell(r, cols - 1).is_some_and(|v| v.is_wide()))
        {
            cols -= 1
        }
        if (old_rows, old_cols) != (rows, cols) {
            s.vt.screen_mut().set_size(rows, cols);
            if let Some(t) = &s.term {
                t.resize(cols, rows)
            }
        }
        let head = if s.kind == Kind::Local {
            s.profile.label()
        } else {
            s.profile.dest()
        };
        let ssh = s.kind == Kind::Ssh;
        let sc = s.vt.screen();
        let pos = sc.cursor_position();
        let toolbar = bar()
            .child(ico("square-terminal").text_color(rgb(GREEN)))
            .child(ell(head).font_family("Consolas").flex_1())
            .when(!s.connected && s.term.is_none(), |e| {
                e.child(btn(cx, "rotate-cw", "重新连接", |a, w, c| {
                    let p = a.cur().profile.clone();
                    if a.cur().kind == Kind::Ssh {
                        a.edit(p, w, c)
                    } else {
                        a.local(p.name == "命令提示符", w, c)
                    }
                }))
            })
            .when(ssh && s.remote.is_some(), |e| {
                e.child(btn(cx, "frame", "分析", |a, w, c| {
                    a.page("基础信息", w, c)
                }))
                .child(
                    btn(cx, "cpu", "监控", |a, _, _| a.toggle_monitor())
                        .when(s.monitor.is_some(), |e| {
                            e.bg(rgb(PALE)).text_color(rgb(ACC))
                        }),
                )
                .child(btn(cx, "folder", "文件", |a, w, c| {
                    a.page("远程文件", w, c)
                }))
            })
            .child(btn(cx, "copy", "复制屏幕", |a, _, c| {
                a.copy(a.cur().vt.screen().contents(), c)
            }))
            .child(btn(cx, "delete", "清屏", |a, _, _| {
                a.tab().vt.process(b"\x1b[2J\x1b[H")
            }));
        let mut screen = col()
            .id("vt")
            .flex_1()
            .overflow_hidden()
            .track_focus(&s.focus)
            .font_family("Consolas")
            .text_size(px(font))
            .line_height(px(height))
            .p_4()
            .cursor_text()
            .on_mouse_down(
                MouseButton::Left,
                cx.listener(|a, _, w, c| w.focus(&a.cur().focus, c)),
            )
            .on_scroll(cx.listener(|a, e: &gpui::ScrollEvent, _, c| {
                let sc = a.tab().vt.screen_mut();
                let n = sc.scrollback();
                sc.set_scrollback(if e.delta.pixel_delta(px(20.)).y > px(0.) {
                    n.saturating_add(3)
                } else {
                    n.saturating_sub(3)
                });
                c.notify()
            }))
            .on_key_down(cx.listener(|a, e: &KeyDownEvent, w, c| {
                let s = a.tab();
                if !s.connected || !s.focus.is_focused(w) {
                    return;
                }
                let k = &e.keystroke;
                let m = &k.modifiers;
                if m.control && k.key == "v" {
                    if let Some(v) = c.read_from_clipboard().and_then(|v| v.text()) {
                        set(&s.f["command"], v, w, c);
                        s.f["command"].update(c, |f, c| f.focus(w, c))
                    }
                } else if let Some(t) = &s.term {
                    let bytes = xyz_transport::key_bytes(
                        &k.key,
                        k.key_char.as_deref(),
                        m.control,
                        m.alt,
                        m.shift,
                        s.vt.screen().application_cursor(),
                    );
                    s.vt.screen_mut().set_scrollback(0);
                    t.write(&bytes)
                }
                c.stop_propagation();
                c.notify()
            }));
        for y in 0..rows {
            let mut line = row()
                .gap_0()
                .flex_shrink_0()
                .h(px(height))
                .whitespace_nowrap();
            let mut text = String::new();
            let mut style = (0u32, 0u32, false);
            let mut start = 0;
            for x in 0..=cols {
                let mut st = (0, 0, false);
                let mut ch = "";
                if let Some(cell) = sc.cell(y, x).filter(|_| x < cols) {
                    if cell.is_wide_continuation() {
                        continue;
                    }
                    st = (
                        color(cell.fgcolor(), 0xe6effb),
                        color(cell.bgcolor(), bg),
                        cell.bold(),
                    );
                    if cell.inverse() {
                        std::mem::swap(&mut st.0, &mut st.1)
                    }
                    if !sc.hide_cursor() && sc.scrollback() == 0 && pos == (y, x) {
                        st = (bg, 0x97e0c5, false)
                    }
                    ch = cell.contents()
                }
                if st != style || x == cols {
                    if !text.is_empty() && (!text.trim().is_empty() || style.1 != bg) {
                        line = line.child(
                            div()
                                .w(px((x - start) as f32 * width))
                                .flex_shrink_0()
                                .text_color(rgb(style.0))
                                .bg(rgb(style.1))
                                .when(style.2, |e| e.font_weight(FontWeight::BOLD))
                                .child(std::mem::take(&mut text)),
                        )
                    } else if x > start && x != cols {
                        line = line.child(div().flex_shrink_0().w(px((x - start) as f32 * width)))
                    }
                    text.clear();
                    style = st;
                    start = x;
                }
                text.push_str(if ch.is_empty() { " " } else { ch });
            }
            screen = screen.child(line);
        }
        col()
            .bg(rgb(bg))
            .flex_1()
            .child(toolbar)
            .when_some(s.monitor.as_ref(), |e, m| e.child(m.view()))
            .child(screen)
            .child(
                row()
                    .bg(rgb(0x172235))
                    .rounded_lg()
                    .mx_3()
                    .mb_3()
                    .p_2()
                    .child(ico("square-terminal").text_color(rgb(0x94d4ab)))
                    .child(inp(&s.f["command"]))
                    .child(
                        button(cx, "book-open", "快捷指令", 0xc4d1df, |a, w, c| {
                            a.open_screen(Screen::Snips, w, c)
                        })
                        .text_color(rgb(0xe6effb)),
                    )
                    .child(main_btn(cx, "arrow-right", "发送", Self::send))
                    .child(sub(format!("{cols} × {rows}")).text_color(rgb(0xb3bfd1))),
            )
    }
}

impl Session {
    pub fn receive(&mut self, data: &[u8]) {
        let (rows, cols) = self.vt.screen().size();
        if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| self.vt.process(data))).is_err()
        {
            self.vt = vt100::Parser::new(rows, cols, 2500);
            self.status = "终端显示已重置，会话仍保持连接".to_owned();
        }
    }
}
