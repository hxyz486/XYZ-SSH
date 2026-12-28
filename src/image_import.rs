//! Desktop queue and progress reporting for offline images.
use super::*;
use xyz_analysis::image::{LIMIT, STOPPED, scan};

pub(super) struct Job {
    pub message: String,
    stop: Arc<AtomicBool>,
}

impl Job {
    pub fn cancel(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        self.message = "正在停止，已完成的结果保留在分析历史中。".into();
    }
}
impl Drop for Job {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

impl Workspace {
    pub(super) fn pick_images(&mut self) {
        if self.image_job.is_some() {
            self.notice = "已有镜像分析正在进行。".into();
            return;
        }
        if let Some(paths) = rfd::FileDialog::new()
            .set_title("只读分析 Linux 镜像 · 选择首段 E01，最多 8 份")
            .add_filter("E01 镜像", &["e01"])
            .pick_files()
        {
            self.import_images(paths);
        }
    }
    pub(super) fn import_images(&mut self, paths: Vec<PathBuf>) {
        if self.image_job.is_some() {
            return;
        }
        let count = paths.len();
        if !(1..=LIMIT).contains(&count) {
            self.notice = "请选择 1 至 8 份镜像的首段 E01。".into();
            return;
        }
        let stop = Arc::new(AtomicBool::new(false));
        self.image_job = Some(Job {
            message: "准备只读分析镜像…".into(),
            stop: stop.clone(),
        });
        let tx = self.sender.clone();
        thread::spawn(move || {
            let mut reports = Vec::new();
            let mut issues = Vec::new();
            let mut saved = 0;
            let archive_dir = store::archive_dir();
            for (index, path) in paths.into_iter().enumerate() {
                if stop.load(Ordering::Relaxed) {
                    break;
                }
                let name = path
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .into_owned();
                let message = format!(
                    "只读分析镜像　{} / {count}　{name}　已归档 {saved} 个系统",
                    index + 1
                );
                let _ = tx.try_send(Box::new(move |a, _, _| {
                    if let Some(job) = &mut a.image_job
                        && !job.stop.load(Ordering::Relaxed)
                    {
                        job.message = message;
                    }
                }));
                match scan(&path, &stop) {
                    Err(e) if e == STOPPED => break,
                    Err(e) => issues.push(format!("{name}　{e}")),
                    Ok(snaps) => {
                        for snap in snaps {
                            if stop.load(Ordering::Relaxed) {
                                break;
                            }
                            let result = archive::save(&archive_dir, &snap).and_then(|p| {
                                let verified = archive::load(&p)?;
                                if verified != snap {
                                    return Err("归档复核不一致。".into());
                                }
                                Ok((p, verified))
                            });
                            match result {
                                Ok(item) => {
                                    saved += 1;
                                    if reports.len() < LIMIT {
                                        reports.push(item);
                                    }
                                }
                                Err(e) => issues.push(format!("{name}　{e}")),
                            }
                        }
                    }
                }
            }
            let _ = tx.send_blocking(Box::new(move |a, w, cx| {
                let stopped = stop.load(Ordering::Relaxed);
                a.image_job = None;
                if a.screen == Screen::History {
                    a.archive_list = archive::list(&archive_dir);
                }
                let show = matches!(a.screen, Screen::Home | Screen::History) && !stopped;
                if show {
                    for (path, report) in reports {
                        a.show_archive(path, report, w, cx);
                    }
                    if saved > 1 {
                        a.page("多机对照", w, cx);
                    }
                }
                let prefix = if stopped {
                    "已停止"
                } else {
                    "镜像分析结束"
                };
                let mut text = format!("{prefix}　已归档 {saved} 个系统");
                if !show || saved > LIMIT {
                    text.push_str("，全部结果可在「分析历史」查看");
                }
                if let Some(first) = issues.first() {
                    text.push_str(&format!("　{} 项未完成　{first}", issues.len()));
                }
                a.notice = text;
            }));
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cancelling_or_dropping_stops_the_reader() {
        let stop = Arc::new(AtomicBool::new(false));
        let mut job = Job {
            stop: stop.clone(),
            message: String::new(),
        };
        job.cancel();
        assert!(stop.load(Ordering::Relaxed));
        stop.store(false, Ordering::Relaxed);
        drop(job);
        assert!(stop.load(Ordering::Relaxed));
    }
}
