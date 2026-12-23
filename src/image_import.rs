//! Optional local image reader. Decode only the in-memory files handed to
//! the ordinary analysis engine. No mounts or active SSH sessions.
use super::*;
use serde::Deserialize;
use std::{
    io::Read,
    os::windows::process::CommandExt,
    process::{Command, Stdio},
    time::{Duration, Instant},
};
use xyz_analysis::{Entry as File, Source as ReadOnly};

const READER: &str = include_str!("../assets/ewf_reader.py");
const BAD: &str = "镜像读取结果不完整或超出范围。";
const STOPPED: &str = "已停止镜像分析";
const NEED_READER: &str =
    "读取 E01 需要本机 Python 3 和 Dissect 的 evidence、volume、xfs、extfs、hypervisor 组件。";
const MAX_OUTPUT: u64 = 65 * 1024 * 1024;
const LIMIT: usize = 8;

#[derive(Deserialize)]
struct Manifest {
    segments: usize,
    logical: u64,
    skipped: usize,
    unrecognized: usize,
    bios: usize,
    efi: usize,
    roots: Vec<RootInfo>,
}

#[derive(Deserialize)]
struct RootInfo {
    volume: String,
    fs: String,
    size: u64,
    vm: String,
    disk: String,
    files: Vec<(String, u64, usize)>,
    skipped: usize,
}

impl RootInfo {
    fn valid(&self) -> bool {
        if self.files.is_empty()
            || self.files.len() > 64
            || !matches!(self.fs.as_str(), "ext2/3/4" | "XFS")
            || self.volume.trim().is_empty()
            || self.volume.len() > 512
            || self.volume.chars().any(char::is_control)
        {
            return false;
        }
        if self.vm.is_empty() {
            return self.disk.is_empty();
        }
        let vm = &self.vm;
        (3..=9).contains(&vm.len())
            && !vm.starts_with('0')
            && vm.bytes().all(|v| v.is_ascii_digit())
            && self
                .disk
                .strip_prefix(&format!("/var/lib/vz/images/{vm}/vm-{vm}-disk-"))
                .and_then(|v| v.strip_suffix(".qcow2"))
                .is_some_and(|n| !n.is_empty() && n.bytes().all(|v| v.is_ascii_digit()))
    }
}

struct Tree<'a>(BTreeMap<String, (u64, &'a [u8])>);
impl ReadOnly for Tree<'_> {
    fn list(&self, dir: &str) -> Result<Vec<File>, String> {
        let prefix = format!("{}/", dir.trim_end_matches('/'));
        let mut children = BTreeMap::new();
        for (path, (size, _)) in &self.0 {
            if let Some(rest) = path.strip_prefix(&prefix) {
                let name = rest.split('/').next().unwrap().to_owned();
                let dir = rest.contains('/');
                let size = if dir { 0 } else { *size };
                children.insert(name.clone(), File { name, dir, size });
            }
        }
        Ok(children.into_values().collect())
    }
    fn read(&self, path: &str, limit: usize) -> Result<Vec<u8>, String> {
        let (_, data) = self.0.get(path).ok_or(BAD)?;
        Ok(data[..limit.min(data.len())].to_vec())
    }
}

fn runtimes() -> Vec<PathBuf> {
    let mut homes = Vec::new();
    if let Some(profile) = std::env::var_os("USERPROFILE") {
        homes.push(PathBuf::from(profile).join("AppData/Local/Programs/Python"));
    }
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        homes.push(PathBuf::from(local).join("Programs/Python"));
    }
    if let Some(programs) = std::env::var_os("ProgramFiles") {
        homes.push(PathBuf::from(programs));
    }
    let mut result = Vec::new();
    for home in homes.into_iter().filter(|dir| dir.is_absolute()) {
        for minor in (10..=15).rev() {
            let file = home.join(format!("Python3{minor}/python.exe"));
            if file.is_file() && !result.contains(&file) {
                result.push(file);
            }
        }
    }
    result
}

fn extract(path: &Path, stop: &AtomicBool) -> Result<Vec<u8>, String> {
    if stop.load(Ordering::Relaxed) {
        return Err(STOPPED.into());
    }
    if !path.is_absolute()
        || !matches!(
            path.components().next(),
            Some(std::path::Component::Prefix(p)) if matches!(
                p.kind(), std::path::Prefix::Disk(_) | std::path::Prefix::VerbatimDisk(_)
            )
        )
        || !path
            .extension()
            .is_some_and(|x| x.eq_ignore_ascii_case("e01"))
    {
        return Err("请选择本地镜像的首段 .E01。".into());
    }
    for python in runtimes() {
        if stop.load(Ordering::Relaxed) {
            return Err(STOPPED.into());
        }
        // Use a known absolute interpreter, isolated imports, a fixed script
        // and a separate path argument. No shell or image-side code is run.
        let mut child = Command::new(&python)
            .current_dir(python.parent().ok_or(NEED_READER)?)
            .args(["-I", "-B", "-X", "utf8", "-c", READER])
            .arg(path)
            .creation_flags(0x0800_0000)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("无法启动镜像读取组件，{e}"))?;
        let pipe = child.stdout.take().ok_or(BAD)?;
        let start = Instant::now();
        let reader = thread::spawn(move || {
            let mut bytes = Vec::new();
            pipe.take(MAX_OUTPUT + 1)
                .read_to_end(&mut bytes)
                .map(|_| bytes)
        });
        let result = loop {
            if stop.load(Ordering::Relaxed) {
                break Err(STOPPED);
            }
            if start.elapsed() > Duration::from_secs(120) {
                break Err("单份镜像读取超过 120 秒。");
            }
            match child.try_wait() {
                Ok(Some(status)) => break Ok(status.code()),
                Ok(None) => thread::sleep(Duration::from_millis(70)),
                Err(_) => break Err("无法获知镜像读取状态。"),
            }
        };
        if result.is_err() {
            let _ = child.kill();
            let _ = child.wait();
        }
        let bytes = reader.join().map_err(|_| BAD)?.map_err(|_| BAD)?;
        if bytes.len() as u64 > MAX_OUTPUT {
            return Err(BAD.into());
        }
        match result? {
            Some(0) => return Ok(bytes),
            Some(11) => continue,
            Some(12) => {
                return Err("请选首段 E01，核对同目录分段编号、尾段和数据块是否完整。".into());
            }
            Some(13) => return Err("未找到支持的 Linux 系统卷。可读取 ext2/3/4 和 XFS。".into()),
            Some(14) => return Err("读取期间镜像发生变化，本次结果已放弃。".into()),
            _ => return Err("无法读取镜像，请检查格式、分段、权限及完整性。".into()),
        }
    }
    Err(NEED_READER.into())
}

fn analysis(path: &Path, bytes: &[u8], stop: &AtomicBool) -> Result<Vec<Snapshot>, String> {
    if stop.load(Ordering::Relaxed) {
        return Err(STOPPED.into());
    }
    let (header, mut content) = bytes.split_first_chunk::<4>().ok_or(BAD)?;
    let length = u32::from_le_bytes(*header) as usize;
    if length > 1024 * 1024 || length > content.len() {
        return Err(BAD.into());
    }
    let info: Manifest = serde_json::from_slice(&content[..length]).map_err(|_| BAD)?;
    content = &content[length..];
    if !(1..=LIMIT).contains(&info.roots.len())
        || !(1..=99).contains(&info.segments)
        || info.logical == 0
        || content.len() > 64 * 1024 * 1024
        || !info.roots.iter().all(RootInfo::valid)
    {
        return Err(BAD.into());
    }
    let image = path.file_name().ok_or(BAD)?.to_string_lossy();
    let base = path.file_stem().ok_or(BAD)?.to_string_lossy();
    let mut reports = Vec::new();
    let mut ids = HashSet::new();
    let guests = info
        .roots
        .iter()
        .filter(|r| !r.vm.is_empty())
        .map(|r| r.vm.as_str())
        .collect::<std::collections::BTreeSet<_>>()
        .into_iter()
        .collect::<Vec<_>>()
        .join("、");
    for (index, root) in info.roots.into_iter().enumerate() {
        if stop.load(Ordering::Relaxed) {
            return Err(STOPPED.into());
        }
        let mut tree = Tree(BTreeMap::new());
        let mut left = 16 * 1024 * 1024;
        for (file, size, n) in root.files {
            if n > 4 * 1024 * 1024
                || n > left
                || (n == 0 && size > 0)
                || n as u64 > size
                || n > content.len()
                || file.len() > 1024
                || !file.starts_with('/')
                || file.contains('\\')
                || file.chars().any(char::is_control)
                || file[1..].split('/').any(|p| matches!(p, "" | "." | ".."))
            {
                return Err(BAD.into());
            }
            if tree.0.insert(file, (size, &content[..n])).is_some() {
                return Err(BAD.into());
            }
            content = &content[n..];
            left -= n;
        }
        let mut findings = xyz_analysis::analyze(&tree, "/", true, stop);
        if stop.load(Ordering::Relaxed) {
            return Err(STOPPED.into());
        }
        let mut name = if root.vm.is_empty() {
            base.to_string()
        } else {
            format!("{base} · VM{}", root.vm)
        };
        if !ids.insert(name.clone()) {
            name.push_str(&format!(" · 卷 {}", index + 1));
        }
        let source = if root.disk.is_empty() {
            path.display().to_string()
        } else {
            format!("{} → {}", path.display(), root.disk)
        };
        let mut note = |label: &str, value: String, origin: &str| {
            findings.push(Finding {
                category: "基础信息".into(),
                label: label.into(),
                value,
                path: origin.into(),
            });
        };
        note(
            "镜像来源",
            format!(
                "{image} · {} 段 · 逻辑磁盘 {} 字节",
                info.segments, info.logical
            ),
            &source,
        );
        note(
            "系统卷",
            format!("{} · {} · {} 字节", root.volume, root.fs, root.size),
            &source,
        );
        if root.vm.is_empty() && !guests.is_empty() && index == 0 {
            note(
                "已解析 QCOW2 来宾",
                format!("VMID {guests} · 仅统计读到系统卷的虚拟磁盘"),
                "/var/lib/vz/images",
            );
        }
        if index == 0 && (info.bios != 0 || info.efi != 0) {
            note(
                "引导分区",
                format!(
                    "按 GPT 类型统计（含已检查的来宾） · BIOS 引导 {} 个 · EFI 系统 {} 个 · 未解析引导分区内容",
                    info.bios, info.efi
                ),
                &path.display().to_string(),
            );
        }
        if !tree
            .0
            .keys()
            .any(|p| p.starts_with("/var/log/auth.log") || p.starts_with("/var/log/secure"))
        {
            note(
                "认证日志范围",
                "未读到 auth.log 或 secure 系列文件，无法据此判断是否有登录。".into(),
                "/var/log",
            );
        }
        note(
            "镜像读取范围",
            format!(
                "只读 · 系统信息、登录日志和 PVE 任务 · {} 个文件 · 本卷跳过 {} 项 · 整份镜像未识别 {} 个分区或卷，另跳过 {} 项",
                tree.0.len(),
                root.skipped,
                info.unrecognized,
                info.skipped
            ),
            &source,
        );
        findings.sort_by_key(|f| review::rank(&f.label));
        // The archive identity includes the full path even for like-named images.
        let host = if source.len() <= 490 {
            format!("file:{source}")
        } else {
            format!("file:{} · {}", shorten(&image, 64), uuid::Uuid::new_v4())
        };
        reports.push(Snapshot {
            name,
            host,
            port: 0,
            timestamp: chrono::Local::now().to_rfc3339(),
            root: "/".into(),
            deep: true,
            findings,
        });
    }
    if !content.is_empty() {
        return Err(BAD.into());
    }
    Ok(reports)
}

pub(super) fn scan(path: &Path, stop: &AtomicBool) -> Result<Vec<Snapshot>, String> {
    analysis(path, &extract(path, stop)?, stop)
}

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
    use serde_json::{Value, json};

    const IMAGE: &str = r"C:\fixtures\演示.E01";
    const OS: &[u8] = b"PRETTY_NAME='Example OS 12'\n";

    fn fixture() -> Value {
        json!({
            "segments": 1, "logical": 65536, "skipped": 0, "unrecognized": 0,
            "bios": 1, "efi": 0,
            "roots": [{
                "volume": "分区 2", "fs": "ext2/3/4", "size": 32768, "vm": "",
                "disk": "", "skipped": 0, "files": [["/etc/os-release", OS.len(), OS.len()]]
            }]
        })
    }

    fn encode(meta: Value, data: &[u8]) -> Vec<u8> {
        let json = serde_json::to_vec(&meta).unwrap();
        let mut bytes = (json.len() as u32).to_le_bytes().to_vec();
        bytes.extend(json);
        bytes.extend(data);
        bytes
    }

    fn decode(bytes: &[u8]) -> Result<Vec<Snapshot>, String> {
        analysis(Path::new(IMAGE), bytes, &AtomicBool::new(false))
    }

    #[test]
    fn offline_guests_keep_their_own_source_and_roundtrip() {
        let mut meta = fixture();
        let mut guest = meta["roots"][0].clone();
        guest["vm"] = json!("102");
        guest["disk"] = json!("/var/lib/vz/images/102/vm-102-disk-0.qcow2");
        meta["roots"].as_array_mut().unwrap().push(guest);
        let reports = decode(&encode(meta, &OS.repeat(2))).unwrap();
        assert_eq!(reports.len(), 2);
        assert_eq!(reports[0].name, "演示");
        assert_eq!(reports[1].name, "演示 · VM102");
        assert!(
            reports[0]
                .findings
                .iter()
                .any(|r| r.label == "引导分区" && r.value.contains("BIOS 引导 1 个"))
        );
        assert!(reports[1].host.ends_with("vm-102-disk-0.qcow2"));
        let base = tempfile::tempdir().unwrap();
        for snap in reports {
            assert_eq!(snap.port, 0);
            assert!(snap.host.starts_with("file:"));
            assert!(
                snap.findings
                    .iter()
                    .any(|r| r.label == "操作系统" && r.value == "Example OS 12")
            );
            assert!(snap.findings.iter().any(|r| r.label == "认证日志范围"));
            let dir = archive::save(base.path(), &snap).unwrap();
            assert_eq!(archive::load(&dir).unwrap(), snap);
        }
        let (items, skipped) = archive::group(base.path()).unwrap();
        assert_eq!((items.len(), skipped), (2, 0));
    }

    #[test]
    fn truncated_and_trailing_bytes_never_publish_partial_reports() {
        let mut bytes = encode(fixture(), OS);
        for n in [0, 1, 3, 4, bytes.len() - OS.len() - 1, bytes.len() - 1] {
            assert_eq!(decode(&bytes[..n]).unwrap_err(), BAD);
        }
        bytes.push(0);
        assert_eq!(decode(&bytes).unwrap_err(), BAD);
        assert_eq!(decode(&u32::MAX.to_le_bytes()).unwrap_err(), BAD);
        assert_eq!(decode(&[1, 0, 0, 0, b'{']).unwrap_err(), BAD);
    }

    #[test]
    fn malformed_manifest_and_duplicate_entries_are_rejected() {
        for (field, value) in [
            ("/segments", json!(100)),
            ("/logical", json!(0)),
            ("/roots", json!([])),
            ("/roots/0/files", json!([])),
            ("/roots/0/volume", json!("bad\nlabel")),
            ("/roots/0/fs", json!("unknown")),
            ("/roots/0/vm", json!("123")),
            ("/roots/0/disk", json!("../../guest")),
            ("/roots/0/files/0/1", json!(1)),
            ("/roots/0/files/0/2", json!(0)),
        ] {
            let mut meta = fixture();
            *meta.pointer_mut(field).unwrap() = value;
            assert_eq!(decode(&encode(meta, OS)).unwrap_err(), BAD, "{field}");
        }
        let mut meta = fixture();
        let files = meta["roots"][0]["files"].as_array_mut().unwrap();
        files.push(files[0].clone());
        assert_eq!(decode(&encode(meta, &OS.repeat(2))).unwrap_err(), BAD);
    }

    #[test]
    fn invalid_local_and_embedded_paths_are_rejected() {
        for path in [
            "sample.e01",
            r"C:\evidence.E02",
            r"\\example.invalid\share\disk.e01",
        ] {
            assert!(
                extract(Path::new(path), &AtomicBool::new(false))
                    .unwrap_err()
                    .contains("首段")
            );
        }
        for p in [
            "/",
            "etc/hostname",
            "/etc/../hostname",
            "/./etc/hostname",
            "/etc//hostname",
            "/etc/a\\b",
            "/etc/a\0b",
        ] {
            let mut meta = fixture();
            meta["roots"][0]["files"][0][0] = json!(p);
            assert_eq!(decode(&encode(meta, OS)).unwrap_err(), BAD, "{p}");
        }
    }

    #[test]
    fn cancellation_before_read_or_during_import_returns_no_results() {
        let stop = Arc::new(AtomicBool::new(false));
        let mut job = Job {
            stop: stop.clone(),
            message: String::new(),
        };
        job.cancel();
        assert_eq!(scan(Path::new(IMAGE), &stop).unwrap_err(), STOPPED);
        assert_eq!(
            analysis(Path::new(IMAGE), &encode(fixture(), OS), &stop).unwrap_err(),
            STOPPED
        );
        stop.store(false, Ordering::Relaxed);
        drop(job);
        assert!(stop.load(Ordering::Relaxed));
    }
}
