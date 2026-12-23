//! Optional Linux resource display for the active terminal. No shell commands.
use super::*;
use std::time::{Duration, Instant};

#[derive(Default)]
pub struct Monitor {
    last: Option<Sample>,
    text: String,
    pending: bool,
}
struct Sample {
    time: Instant,
    cpu: Option<(u64, u64)>,
    transfer: Option<(u64, u64)>,
}

fn percent(total: u64, free: u64) -> Option<String> {
    if total == 0 || free > total {
        return None;
    }
    Some(format!(
        "{:.1}%",
        100.0 * (total - free) as f64 / total as f64
    ))
}
fn cpu(text: &str) -> Option<(u64, u64)> {
    let mut words = text.lines().next()?.split_whitespace();
    if words.next()? != "cpu" {
        return None;
    }
    let parts = words
        .take(8)
        .map(str::parse::<u64>)
        .collect::<Result<Vec<_>, _>>()
        .ok()?;
    if parts.len() < 4 {
        return None;
    }
    let total = parts.iter().copied().try_fold(0u64, u64::checked_add)?;
    Some((total, parts[3].checked_add(*parts.get(4).unwrap_or(&0))?))
}
fn memory(text: &str) -> Option<String> {
    let parse = |key: &str| {
        text.lines()
            .find_map(|s| s.strip_prefix(key))?
            .split_whitespace()
            .next()?
            .parse::<u64>()
            .ok()
    };
    percent(parse("MemTotal:")?, parse("MemAvailable:")?)
}
fn traffic(text: &str) -> Option<(u64, u64)> {
    let mut net = None;
    for line in text.lines() {
        let Some((device, data)) = line.split_once(':') else {
            continue;
        };
        if device.trim() == "lo" {
            continue;
        }
        let mut fields = data.split_whitespace();
        let (rx, tx) = net.unwrap_or((0u64, 0u64));
        net = Some((
            rx.checked_add(fields.next()?.parse().ok()?)?,
            tx.checked_add(fields.nth(7)?.parse().ok()?)?,
        ));
    }
    net
}
fn uptime(text: &str) -> Option<String> {
    let secs = text
        .split_whitespace()
        .next()?
        .split('.')
        .next()?
        .parse::<u64>()
        .ok()?;
    Some(format!(
        "{} 天 {} 时 {} 分",
        secs / 86400,
        secs / 3600 % 24,
        secs / 60 % 60
    ))
}
fn display(n: Option<String>) -> String {
    n.unwrap_or_else(|| "—".into())
}
fn sample(r: &Remote, previous: Option<Sample>) -> (Sample, String) {
    let read = |p: &str| {
        r.read(p, 32768)
            .ok()
            .and_then(|v| String::from_utf8(v).ok())
            .unwrap_or_default()
    };
    let cpu = cpu(&read("/proc/stat"));
    let memory = memory(&read("/proc/meminfo"));
    let transfer = traffic(&read("/proc/net/dev"));
    let time = Instant::now();
    let up = uptime(&read("/proc/uptime"));
    let disk = r
        .disk_blocks("/")
        .ok()
        .and_then(|(blocks, free)| percent(blocks, free));
    let mut usage = None;
    let mut speed = None;
    if let Some(old) = previous {
        if let (Some((t, i)), Some((pt, pi))) = (cpu, old.cpu)
            && let (Some(total), Some(idle)) = (t.checked_sub(pt), i.checked_sub(pi))
        {
            usage = percent(total, idle)
        }
        let elapsed = time.duration_since(old.time).as_secs_f64();
        if let (Some((rx, tx)), Some((rx0, tx0))) = (transfer, old.transfer)
            && rx >= rx0
            && tx >= tx0
            && elapsed > 0.1
        {
            speed = Some(format!(
                "↓ {:.1}　↑ {:.1} KiB/s",
                (rx - rx0) as f64 / elapsed / 1024.,
                (tx - tx0) as f64 / elapsed / 1024.
            ))
        }
    }
    let text = format!(
        "CPU {}　　内存 {}　　磁盘 / {}　　{}　　运行 {}",
        display(usage),
        display(memory),
        display(disk),
        display(speed),
        display(up)
    );
    (
        Sample {
            time,
            cpu,
            transfer,
        },
        text,
    )
}
impl Workspace {
    pub fn poll_monitor(&mut self) {
        if self.screen != Screen::Session {
            return;
        }
        let Some(s) = self.current_mut().filter(|s| s.page == "终端") else {
            return;
        };
        let Some(m) = s.monitor.as_mut().filter(|m| !m.pending) else {
            return;
        };
        let Some(r) = s.remote.clone() else { return };
        let id = s.id;
        m.pending = true;
        let last = m.last.take();
        self.background(
            id,
            move || sample(&r, last),
            |s, (now, text), _, _| {
                if let Some(m) = &mut s.monitor {
                    m.pending = false;
                    m.text = text;
                    m.last = Some(now);
                }
            },
        );
    }
    pub fn toggle_monitor(&mut self) {
        let session = self.tab();
        if session.monitor.take().is_none() {
            session.monitor = Some(Monitor::default());
            self.poll_monitor()
        }
    }
}
impl Monitor {
    #[cfg(feature = "ui-smoke")]
    pub fn has_sample(&self) -> bool {
        self.last.is_some() && self.text.contains("25.0%")
    }
    pub fn view(&self) -> Div {
        row()
            .h(px(32.))
            .px_4()
            .flex_shrink_0()
            .bg(rgb(0x19283c))
            .child(dot(!self.text.is_empty()))
            .child(
                ell(if self.text.is_empty() {
                    "正在采样，CPU 和速率需要两次读数".into()
                } else {
                    self.text.clone()
                })
                .text_color(rgb(0xc9e7ee))
                .text_size(px(13.)),
            )
    }
}
pub async fn tick(cx: &mut gpui::AsyncWindowContext) {
    cx.background_executor().timer(Duration::from_secs(3)).await
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn counters() {
        assert_eq!(cpu("cpu 10 1 5 16 3 4 7 2 9 0\ncpu0 7 3"), Some((48, 19)));
        assert_eq!(cpu("cpu 2"), None);
        assert_eq!(
            memory("MemTotal: 200 kB\nMemAvailable: 150 kB").as_deref(),
            Some("25.0%")
        );
        assert_eq!(
            traffic("lo: 800 0 0 0 0 0 0 0 900\nnet0: 30 0 0 0 0 0 0 0 17"),
            Some((30, 17))
        );
        assert_eq!(uptime("90140.34 1800.0").as_deref(), Some("1 天 1 时 2 分"));
    }
}
