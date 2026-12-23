//! Per-user Windows setup. All file names are fixed by this binary; no path is
//! loaded from an uninstall manifest, a command-line parameter or the registry.
mod changes;
mod shell;

use anyhow::{Context, Result, ensure};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, OpenOptions},
    io::{ErrorKind, Read},
    os::windows::fs::MetadataExt,
    path::{Path, PathBuf},
};

use changes::Changes;
pub use shell::{ask, info, run};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
const OWNER: &str = "xyz-ssh-rust:per-user:1";
const APP: &str = "XYZ-SSH.exe";
const REMOVE: &str = "XYZ-SSH-Uninstall.exe";
const SHORTCUT: &str = "XYZ-SSH (Rust).lnk";
const MARKER: &str = ".xyz-ssh-rust-install";
const APP_FILES: [&str; 5] = [APP, REMOVE, "LICENSE", "THIRD_PARTY.txt", "XYZ.ico"];
const UNINSTALLER: usize = 1;
const REPARSE: u32 = 0x400;

pub struct Layout {
    pub root: PathBuf,
    pub settings: PathBuf,
    menu: PathBuf,
    desktop: PathBuf,
    temp: PathBuf,
}

fn plain(path: &Path, directory: bool) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e).with_context(|| path.display().to_string()),
        Ok(meta) => {
            ensure!(
                meta.file_attributes() & REPARSE == 0
                    && if directory {
                        meta.is_dir()
                    } else {
                        meta.is_file()
                    },
                "路径类型异常，已停止操作。\n{}",
                path.display()
            );
            Ok(true)
        }
    }
}

fn digest(path: &Path) -> Result<String> {
    let mut file = fs::File::open(path)?;
    let mut buf = [0; 64 * 1024];
    let mut sha = Sha256::new();
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        sha.update(&buf[..n]);
    }
    Ok(hex_digest(&sha.finalize()))
}

fn hex_digest(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut hex = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        write!(hex, "{b:02x}").unwrap();
    }
    hex
}

fn checksum(data: &[u8]) -> String {
    hex_digest(&Sha256::digest(data))
}

impl Layout {
    pub fn app(&self) -> PathBuf {
        self.root.join(APP)
    }

    fn files(&self) -> Vec<PathBuf> {
        APP_FILES
            .iter()
            .map(|n| self.root.join(n))
            .chain([self.menu.join(SHORTCUT), self.desktop.join(SHORTCUT)])
            .collect()
    }

    fn check_paths(&self) -> Result<()> {
        let programs = self.root.parent().context("无效的程序路径")?;
        plain(programs, true)?;
        plain(&self.root, true)?;
        plain(&self.menu, true)?;
        plain(&self.desktop, true)?;
        plain(&self.temp, true)?;
        Ok(())
    }

    fn previous(&self) -> Result<Option<Vec<String>>> {
        self.check_paths()?;
        let path = self.root.join(MARKER);
        if !plain(&path, false)? {
            return Ok(None);
        }
        ensure!(
            path.metadata()?.len() < 1024,
            "安装清单格式异常，已停止操作。"
        );
        let text = fs::read_to_string(path)?;
        let mut lines = text.lines();
        ensure!(lines.next() == Some(OWNER), "安装清单不属于 XYZ-SSH Rust。");
        let hashes: Vec<_> = lines.map(String::from).collect();
        ensure!(
            hashes.len() == self.files().len()
                && hashes
                    .iter()
                    .all(|s| s.len() == 64 && s.bytes().all(|n| n.is_ascii_hexdigit())),
            "无法验证安装清单，已停止操作。"
        );
        Ok(Some(hashes))
    }

    fn check_idle(&self) -> Result<()> {
        if plain(&self.app(), false)? {
            // No truncation or write. Windows denies write access to a mapped executable.
            OpenOptions::new()
                .write(true)
                .open(self.app())
                .context("请先关闭正在运行的 XYZ-SSH (Rust)，并检查当前账户是否具有写入权限。")?;
        }
        Ok(())
    }

    pub fn install(&self, files: [&[u8]; 5]) -> Result<usize> {
        ensure!(
            files[0].starts_with(b"MZ")
                && files[1].starts_with(b"MZ")
                && files.iter().all(|f| !f.is_empty()),
            "安装包缺少有效的程序文件。"
        );
        let size = files.iter().map(|f| f.len()).sum::<usize>().div_ceil(1024) as u32;
        self.install_with(
            files,
            || shell::make_link(self),
            || shell::register(self, size),
        )
    }

    fn install_with(
        &self,
        data: [&[u8]; 5],
        shortcut: impl FnOnce() -> Result<Vec<u8>>,
        register: impl FnOnce() -> Result<()>,
    ) -> Result<usize> {
        let old = self.previous()?;
        let files = self.files();
        let mut replaced = Vec::new();
        for (i, path) in files.iter().enumerate() {
            let exists = plain(path, false)?;
            let owned = exists
                && old
                    .as_ref()
                    .is_some_and(|v| digest(path).as_ref().ok() == Some(&v[i]));
            ensure!(
                !exists || owned || i >= data.len(),
                "发现同名或已修改的文件，未覆盖。\n{}",
                path.display()
            );
            replaced.push((exists, owned));
        }
        self.check_idle()?;
        fs::create_dir_all(&self.root)?;
        self.check_paths()?;
        let mut changes = Changes::default();
        let mut marker = format!("{OWNER}\n");
        for (i, bytes) in data.iter().enumerate() {
            changes.replace(&files[i], bytes, replaced[i].1)?;
            marker.push_str(&format!("{}\n", checksum(bytes)));
        }
        let link = shortcut()?;
        let mut preserved = 0;
        for (i, path) in files.iter().enumerate().skip(data.len()) {
            let (exists, owned) = replaced[i];
            if exists && !owned {
                // A pre-existing or user-edited shortcut is never claimed.
                preserved += 1;
                marker.push_str(&"0".repeat(64));
            } else {
                changes.replace(path, &link, owned)?;
                marker.push_str(&checksum(&link));
            }
            marker.push('\n');
        }
        changes.replace(&self.root.join(MARKER), marker.as_bytes(), old.is_some())?;
        register()?;
        changes.commit();
        Ok(preserved)
    }

    pub fn uninstall(&self) -> Result<usize> {
        self.check_paths()?;
        ensure!(
            fs::canonicalize(std::env::current_exe()?)?
                == fs::canonicalize(self.root.join(REMOVE))?,
            "请从已安装的程序目录运行卸载程序。"
        );
        // Explorer can start us in the install directory, which would keep it open.
        std::env::set_current_dir(&self.temp)?;
        self.uninstall_with(|| shell::unregister(self))
    }

    fn uninstall_with(&self, unregister: impl FnOnce() -> Result<()>) -> Result<usize> {
        let old = self.previous()?.context("未找到属于本程序的安装清单。")?;
        let files = self.files();
        let mut managed = Vec::new();
        let mut preserved = 0;
        for (i, path) in files.iter().enumerate() {
            if !plain(path, false)? {
                continue;
            }
            if digest(path)? == old[i] {
                managed.push(i);
            } else {
                preserved += 1;
            }
        }
        ensure!(
            managed.contains(&UNINSTALLER),
            "卸载程序与安装清单不一致，已停止操作。"
        );
        self.check_idle()?;
        let mut changes = Changes::default();
        for i in managed {
            let path = &files[i];
            // A running Windows executable may be renamed, but its image can stay
            // locked until process exit. Let Windows clean up the per-user temp copy.
            let dir = if i == UNINSTALLER {
                &self.temp
            } else {
                path.parent().unwrap()
            };
            changes.take(path, dir)?;
        }
        changes.take(&self.root.join(MARKER), &self.root)?;
        unregister()?;
        changes.commit();
        // Never recurse. A data directory, including an empty one, must survive.
        let _ = fs::remove_dir(&self.root);
        Ok(preserved)
    }
}

#[cfg(test)]
mod tests;
