//! In-place upgrade of the published NSIS 1.0.0 build. Only the six named
//! program entries can move. No traversal of user archives or settings.
use super::{APP, Layout, MANUAL, MARKER, digest, plain};
use anyhow::{Context, Result, ensure};
use std::{
    fs,
    path::{Component, Path, PathBuf, Prefix},
};

const INI: &str = "XYZ-SSH.install.ini";
const PREVIOUS_BINARY: &str = "50faeaecfbc3a7cd61d03430b7a77a18e87fb51b909c420d3ed987a25739b4ec";
const ENTRIES: [(&str, bool); 6] = [
    (APP, false),
    ("Uninstall.exe", false),
    (INI, false),
    (MANUAL, false),
    ("XYZ-Core", true),
    ("licenses", true),
];

pub(super) fn validate_location(root: &Path) -> Result<()> {
    let mut parts = root.components();
    ensure!(
        root.is_absolute()
            && matches!(parts.next(), Some(Component::Prefix(prefix)) if matches!(prefix.kind(), Prefix::Disk(_)))
            && matches!(parts.next(), Some(Component::RootDir))
            && parts.all(|p| matches!(p, Component::Normal(_)))
            && root
                .file_name()
                .is_some_and(|v| v.eq_ignore_ascii_case("XYZ-SSH")),
        "原安装目录无效，已停止升级。"
    );
    for dir in root.ancestors() {
        plain(dir, true)?;
    }
    Ok(())
}

fn marker_matches(root: &Path) -> Result<bool> {
    let path = root.join(INI);
    if !plain(&path, false)? || fs::metadata(&path)?.len() > 8192 {
        return Ok(false);
    }
    let bytes = fs::read(path)?;
    let text = if bytes.starts_with(&[0xff, 0xfe]) && bytes.len().is_multiple_of(2) {
        String::from_utf16(
            &bytes[2..]
                .as_chunks::<2>()
                .0
                .iter()
                .copied()
                .map(u16::from_le_bytes)
                .collect::<Vec<_>>(),
        )?
    } else {
        String::from_utf8(bytes)?
    };
    let lines = text
        .trim_start_matches('\u{feff}')
        .lines()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>();
    Ok(lines.len() == 4
        && lines[0] == "[Install]"
        && lines.contains(&"Product=XYZ-SSH")
        && lines.contains(&"Version=1.0.0")
        && lines.iter().any(|line| {
            line.strip_prefix("Directory=")
                .is_some_and(|v| Path::new(v) == root)
        }))
}

pub(super) struct Backup {
    to: PathBuf,
    from: PathBuf,
    moved: Vec<&'static str>,
    confirmed: bool,
}

impl Backup {
    pub(super) fn begin(layout: &Layout) -> Result<Self> {
        Self::prepare(layout, PREVIOUS_BINARY)
    }

    fn prepare(layout: &Layout, expected: &str) -> Result<Self> {
        let root = &layout.root;
        validate_location(root)?;
        layout.check_idle()?;
        ensure!(
            !plain(&root.join(MARKER), false)?
                && marker_matches(root)?
                && plain(&root.join("Uninstall.exe"), false)?
                && digest(&layout.app())? == expected,
            "旧版文件与已发布的 XYZ-SSH 1.0.0 不符。未覆盖原安装。"
        );
        // Validate *all* sources before the first rename. Directory entries are
        // moved on the same volume and never recursively removed.
        let mut inputs = Vec::new();
        for (name, is_dir) in ENTRIES {
            if plain(&root.join(name), is_dir)? {
                inputs.push(name);
            }
        }
        let parent = root.parent().context("安装位置无效")?;
        let to = tempfile::Builder::new()
            .prefix("XYZ-SSH-旧版备份-")
            .tempdir_in(parent)
            .context("无法在安装目录旁创建旧版备份")?
            .keep();
        let mut dir = Self {
            from: root.clone(),
            to,
            moved: Vec::new(),
            confirmed: false,
        };
        for name in inputs {
            let target = dir.to.join(name);
            ensure!(!target.try_exists()?, "备份目录中已有同名项目");
            fs::rename(root.join(name), &target).with_context(|| {
                format!(
                    "无法备份 {name}。请关闭原版后再试。备份位置 {}",
                    dir.to.display()
                )
            })?;
            dir.moved.push(name);
        }
        Ok(dir)
    }

    pub(super) fn commit(mut self) -> PathBuf {
        self.confirmed = true;
        self.to.clone()
    }
}

impl Drop for Backup {
    fn drop(&mut self) {
        if self.confirmed {
            return;
        }
        for name in self.moved.iter().rev() {
            let dest = self.from.join(name);
            if fs::symlink_metadata(&dest).is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
            {
                let _ = fs::rename(self.to.join(name), dest);
            }
        }
        // A failed restore will leave the backup and its contents intact.
        let _ = fs::remove_dir(&self.to);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        checksum,
        tests::{ORIGINAL, fail, fixture, shortcut},
    };

    #[test]
    fn upgrade_rolls_back_then_keeps_a_standalone_backup() -> Result<()> {
        let (_sandbox, mut layout) = fixture()?;
        layout.root.set_file_name("XYZ-SSH");
        fs::create_dir_all(layout.root.join("XYZ-Core"))?;
        fs::write(layout.root.join("XYZ-Core").join("component"), b"old")?;
        fs::create_dir(layout.root.join("分析数据"))?;
        let evidence = layout.root.join("分析数据").join("untouched");
        fs::write(&evidence, b"same")?;
        fs::write(layout.app(), b"previous")?;
        fs::write(layout.root.join("Uninstall.exe"), b"uninstall")?;
        let ini = format!(
            "\u{feff}\r\n[Install]\r\nProduct=XYZ-SSH\r\nDirectory={}\r\nVersion=1.0.0\r\n",
            layout.root.display()
        );
        fs::write(
            layout.root.join(INI),
            ini.encode_utf16()
                .flat_map(u16::to_le_bytes)
                .collect::<Vec<_>>(),
        )?;
        assert!(Backup::begin(&layout).is_err());
        {
            let _rollback = Backup::prepare(&layout, &checksum(b"previous"))?;
            assert!(layout.install_with(ORIGINAL, shortcut, fail).is_err());
        }
        assert_eq!(fs::read(layout.app())?, b"previous");
        let previous = Backup::prepare(&layout, &checksum(b"previous"))?;
        layout.install_with(ORIGINAL, shortcut, || Ok(()))?;
        let saved = previous.commit();
        assert_eq!(fs::read(saved.join(APP))?, b"previous");
        assert_eq!(fs::read(saved.join("XYZ-Core/component"))?, b"old");
        assert_eq!(fs::read(&evidence)?, b"same");
        assert!(!saved.join("分析数据").exists());
        layout.uninstall_with(|| Ok(()))?;
        assert_eq!(fs::read(evidence)?, b"same");
        Ok(())
    }

    #[test]
    fn registry_paths_are_restricted_to_local_product_directories() {
        for s in [
            r"C:\",
            r"D:\other",
            r"\\server\share\XYZ-SSH",
            r"D:\tmp\..\XYZ-SSH",
            r"local\XYZ-SSH",
        ] {
            assert!(validate_location(Path::new(s)).is_err());
        }
    }
}
