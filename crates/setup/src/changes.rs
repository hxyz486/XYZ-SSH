//! Undo file changes if any later file operation or registry transaction fails.
use crate::{checksum, digest};
use anyhow::{Context, Result};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};
use tempfile::{Builder, TempPath};

enum Undo {
    Restore(PathBuf, TempPath),
    Remove(PathBuf, String),
}

#[derive(Default)]
pub(super) struct Changes(Vec<Undo>);

impl Changes {
    pub fn take(&mut self, path: &Path, dir: &Path) -> Result<()> {
        let backup = Builder::new()
            .prefix("xyz-ssh-")
            .suffix(".tmp")
            .tempfile_in(dir)?
            .into_temp_path();
        fs::rename(path, &backup).with_context(|| format!("无法移动文件 {}", path.display()))?;
        self.0.push(Undo::Restore(path.to_owned(), backup));
        Ok(())
    }

    pub fn replace(&mut self, path: &Path, data: &[u8], owned: bool) -> Result<()> {
        let dir = path.parent().context("文件缺少父目录")?;
        let mut staging = Builder::new().prefix("xyz-ssh-").tempfile_in(dir)?;
        staging.write_all(data)?;
        staging.as_file().sync_all()?;
        if owned {
            self.take(path, dir)?;
        }
        staging
            .persist_noclobber(path)
            .with_context(|| format!("无法写入 {}", path.display()))?;
        self.0.push(Undo::Remove(path.to_owned(), checksum(data)));
        Ok(())
    }

    pub fn commit(mut self) {
        // Dropping the individual backup paths removes only the files we moved.
        self.0.clear();
    }
}

impl Drop for Changes {
    fn drop(&mut self) {
        for op in self.0.drain(..).rev() {
            match op {
                Undo::Remove(path, expected) => {
                    if digest(&path).ok() == Some(expected) {
                        let _ = fs::remove_file(path);
                    }
                }
                Undo::Restore(path, backup) => {
                    if let Err(err) = backup.persist_noclobber(path) {
                        // Never overwrite an intervening file or discard the backup.
                        let _ = err.path.keep();
                    }
                }
            }
        }
    }
}
