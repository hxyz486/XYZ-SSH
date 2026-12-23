use super::runtime;
use anyhow::{Context, Result, bail, ensure};
use russh_sftp::{
    client::{SftpSession, error::Error as SftpError, fs::File},
    protocol::{FileAttributes, OpenFlags, StatusCode},
};
use sha1::Sha1;
use sha2::{Digest, Sha256};
use std::{
    fmt,
    future::Future,
    io::{SeekFrom, Write},
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::{
    io::{AsyncReadExt, AsyncSeekExt, AsyncWriteExt},
    time::timeout,
};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
    pub name: String,
    pub path: String,
    pub is_dir: bool,
    pub is_symlink: bool,
    pub size: u64,
    pub mtime: u64,
    pub mode: u32,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Digests {
    pub md5: String,
    pub sha1: String,
    pub sha256: String,
    pub size: u64,
}
#[derive(Clone)]
pub struct Remote(Arc<SftpSession>);
impl fmt::Debug for Remote {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Remote(SFTP)")
    }
}

const EDIT_MAX: usize = 1024 * 1024;
const HASH_MAX: u64 = 2 * 1024 * 1024 * 1024;
const READ_MAX: usize = 192 * 1024 * 1024;
const CREATE: OpenFlags = OpenFlags::WRITE
    .union(OpenFlags::EXCLUDE)
    .union(OpenFlags::CREATE);

fn valid(path: &str) -> Result<()> {
    ensure!(
        !path.is_empty() && path.len() <= 8192 && !path.contains('\0'),
        "文件路径无效"
    );
    Ok(())
}
fn entry(path: String, m: FileAttributes) -> Entry {
    let name = path
        .trim_end_matches('/')
        .rsplit('/')
        .next()
        .unwrap_or_default()
        .to_owned();
    Entry {
        name,
        path,
        is_dir: m.is_dir(),
        is_symlink: m.is_symlink(),
        size: m.size.unwrap_or(0),
        mtime: m.mtime.unwrap_or(0) as u64,
        mode: m.permissions.unwrap_or(0),
    }
}
fn mutable_path(path: &str) -> Result<()> {
    valid(path)?;
    ensure!(
        !matches!(path.rsplit('/').next(), None | Some("" | "." | "..")),
        "请选择有效的目标文件名"
    );
    Ok(())
}

fn staging_name(path: &str) -> String {
    let parent = path.rsplit_once('/').map_or(".", |(dir, _)| dir);
    format!("{parent}/.xyz-{:032x}.tmp", rand::random::<u128>())
}

fn same(a: &FileAttributes, b: &FileAttributes) -> bool {
    a.size == b.size
        && a.mtime == b.mtime
        && a.permissions == b.permissions
        && a.uid == b.uid
        && a.gid == b.gid
}

fn io<T>(seconds: u64, f: impl Future<Output = Result<T>>) -> Result<T> {
    ensure!(
        tokio::runtime::Handle::try_current().is_err(),
        "请在独立的后台线程中执行 SFTP 操作"
    );
    runtime()?.block_on(async {
        timeout(Duration::from_secs(seconds), f)
            .await
            .context("SFTP 操作超时")?
    })
}

impl Remote {
    pub(super) fn new(s: SftpSession) -> Self {
        Self(Arc::new(s))
    }
    pub fn home(&self) -> Result<String> {
        io(25, async { Ok(self.0.canonicalize(".").await?) })
    }
    pub fn stat(&self, path: &str) -> Result<Entry> {
        valid(path)?;
        io(25, async {
            Ok(entry(path.into(), self.0.symlink_metadata(path).await?))
        })
    }
    /// Total bytes on the filesystem containing this path, as reported by statvfs v2.
    pub fn capacity(&self, path: &str) -> Result<u64> {
        valid(path)?;
        io(25, async {
            let fs = self
                .0
                .fs_info(path)
                .await
                .context("读取远端文件系统容量失败")?
                .context("SFTP 服务端不支持 statvfs@openssh.com v2，无法获取文件系统容量")?;
            fs.blocks
                .checked_mul(fs.fragment_size)
                .filter(|bytes| *bytes != 0)
                .context("远端文件系统容量无效或超出范围")
        })
    }
    /// Total and free blocks in the same unit for the resource monitor.
    pub fn disk_blocks(&self, path: &str) -> Result<(u64, u64)> {
        valid(path)?;
        io(25, async {
            let fs = self
                .0
                .fs_info(path)
                .await?
                .context("SFTP 未提供文件系统用量")?;
            Ok((fs.blocks, fs.blocks_free))
        })
    }
    pub fn list(&self, path: &str) -> Result<Vec<Entry>> {
        valid(path)?;
        io(60, async {
            let mut entries = Vec::new();
            for item in self.0.read_dir(path).await? {
                let name = item.file_name();
                if matches!(name.as_str(), "" | "." | "..") || name.contains(['/', '\0']) {
                    continue;
                }
                entries.push(entry(item.path(), item.metadata()));
            }
            entries.sort_unstable_by(|a, b| b.is_dir.cmp(&a.is_dir).then(a.name.cmp(&b.name)));
            Ok(entries)
        })
    }
    async fn ordinary(&self, path: &str) -> Result<FileAttributes> {
        valid(path)?;
        let meta = self.0.symlink_metadata(path).await?;
        ensure!(
            meta.is_regular(),
            "仅可读取普通文件，已跳过符号链接、设备或目录"
        );
        Ok(meta)
    }
    async fn prefix(&self, path: &str, offset: u64, limit: usize) -> Result<Vec<u8>> {
        ensure!(
            limit <= READ_MAX && offset.checked_add(limit as u64).is_some(),
            "单次读取范围过大"
        );
        self.ordinary(path).await?;
        if limit == 0 {
            return Ok(Vec::new());
        }
        let mut file = self.0.open(path).await?;
        if offset != 0 {
            file.seek(SeekFrom::Start(offset)).await?;
        }
        let mut buf = Vec::with_capacity(limit.min(65536));
        (&mut file).take(limit as u64).read_to_end(&mut buf).await?;
        file.close().await?;
        Ok(buf)
    }
    /// Size is a limit, not a requirement. Procfs can report zero while returning data.
    pub fn read(&self, path: &str, max_bytes: usize) -> Result<Vec<u8>> {
        self.read_at(path, 0, max_bytes)
    }
    pub fn read_at(&self, path: &str, offset: u64, max_bytes: usize) -> Result<Vec<u8>> {
        io(120, self.prefix(path, offset, max_bytes))
    }
    pub fn mkdir(&self, path: &str) -> Result<()> {
        mutable_path(path)?;
        io(30, async {
            self.0.create_dir(path).await?;
            Ok(())
        })
    }
    pub fn rename(&self, from: &str, to: &str) -> Result<()> {
        mutable_path(from)?;
        mutable_path(to)?;
        io(30, async {
            self.require_absent(to).await?;
            self.0.rename(from, to).await?;
            Ok(())
        })
    }
    // lstat keeps a dangling symlink from being mistaken for a vacant slot.
    async fn require_absent(&self, path: &str) -> Result<()> {
        match self.0.symlink_metadata(path).await {
            Ok(_) => bail!("目标已存在"),
            Err(SftpError::Status(s)) if s.status_code == StatusCode::NoSuchFile => Ok(()),
            Err(e) => Err(e.into()),
        }
    }
    /// Deletes only one explicitly selected file, link or empty directory.
    pub fn delete(&self, path: &str) -> Result<()> {
        mutable_path(path)?;
        io(30, async {
            let stat = self.0.symlink_metadata(path).await?;
            if stat.is_dir() {
                self.0.remove_dir(path).await?
            } else {
                self.0.remove_file(path).await?
            }
            Ok(())
        })
    }
    async fn stream(
        &self,
        path: &str,
        max: u64,
        mut consume: impl FnMut(&[u8]) -> Result<()>,
    ) -> Result<u64> {
        let seen = self.ordinary(path).await?;
        ensure!(seen.size.unwrap_or(0) <= max, "文件超过操作上限");
        let mut file = self.0.open(path).await?;
        let mut buf = vec![0; 128 * 1024];
        let mut size = 0;
        loop {
            let n = file.read(&mut buf).await?;
            if n == 0 {
                break;
            }
            size += n as u64;
            ensure!(size <= max, "文件超过操作上限");
            consume(&buf[..n])?;
        }
        file.close().await?;
        let after = self.ordinary(path).await?;
        ensure!(
            same(&seen, &after)
                && seen
                    .size
                    .is_none_or(|n| n == size || n == 0 && path.starts_with("/proc/")),
            "读取时文件已变化或不完整，请重试"
        );
        Ok(size)
    }
    pub fn download(&self, path: &str, dest: &Path) -> Result<()> {
        ensure!(!dest.try_exists()?, "本机文件已存在，请选择新文件名");
        let dir = dest
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or_else(|| Path::new("."));
        let mut tmp = tempfile::NamedTempFile::new_in(dir)?;
        io(
            1800,
            self.stream(path, u64::MAX, |buf| {
                tmp.write_all(buf)?;
                Ok(())
            }),
        )?;
        tmp.as_file().sync_all()?;
        tmp.persist_noclobber(dest)
            .context("无法保存，请检查文件名和访问权限")?;
        Ok(())
    }
    pub fn hash(&self, path: &str) -> Result<Digests> {
        let mut md5 = md5::Context::new();
        let mut sha1 = Sha1::new();
        let mut sha256 = Sha256::new();
        let size = io(
            300,
            self.stream(path, HASH_MAX, |data| {
                md5.consume(data);
                sha1.update(data);
                sha256.update(data);
                Ok(())
            }),
        )?;
        Ok(Digests {
            md5: format!("{:x}", md5.finalize()),
            sha1: sha1.finalize().iter().map(|b| format!("{b:02x}")).collect(),
            sha256: sha256
                .finalize()
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect(),
            size,
        })
    }
    async fn create_new(&self, path: &str) -> Result<File> {
        self.0
            .open_with_flags_and_attributes(
                path,
                CREATE,
                FileAttributes {
                    permissions: Some(0o600),
                    ..FileAttributes::empty()
                },
            )
            .await
            .context("无法新建文件，请检查同名文件或写入权限")
    }
    pub fn upload(&self, src: &Path, path: &str) -> Result<()> {
        mutable_path(path)?;
        ensure!(src.symlink_metadata()?.is_file(), "仅支持上传本机普通文件");
        io(1880, async {
            let mut input = tokio::fs::File::open(src).await?;
            let before = input.metadata().await?;
            self.require_absent(path).await?;
            let tmp = staging_name(path);
            let mut f = self.create_new(&tmp).await?;
            let result = timeout(Duration::from_secs(1800), async {
                let count = tokio::io::copy(&mut input, &mut f).await?;
                f.flush().await?;
                f.sync_all().await?;
                f.close().await?;
                let after = input.metadata().await?;
                ensure!(
                    count == before.len()
                        && count == after.len()
                        && before.modified()? == after.modified()?,
                    "本地文件已变化，请重试"
                );
                ensure!(self.ordinary(&tmp).await?.size == Some(count), "上传不完整");
                self.require_absent(path).await?;
                // Standard SFTP v3 rename fails if a peer created the target.
                self.0.rename(&tmp, path).await?;
                Ok::<(), anyhow::Error>(())
            })
            .await
            .context("上传超时")
            .and_then(|r| r);
            if result.is_err() {
                let _ = self.0.remove_file(&tmp).await;
            }
            result
        })
    }
    /// Compare the original bytes and metadata before atomically replacing a regular file.
    /// Only OpenSSH's posix-rename extension is allowed, never an unlink-and-write fallback.
    pub fn save(&self, path: &str, original: &[u8], new_data: &[u8]) -> Result<()> {
        mutable_path(path)?;
        ensure!(
            original.len() <= EDIT_MAX && new_data.len() <= EDIT_MAX,
            "文本编辑上限为 1 MiB"
        );
        io(110, async {
            let before = self.ordinary(path).await?;
            let mode = before.permissions.context("缺少文件权限信息")?;
            ensure!(
                mode & 0o7000 == 0
                    && mode & 0o222 != 0
                    && before.uid.is_some()
                    && before.gid.is_some(),
                "不支持修改只读、特殊权限或属主未知的文件"
            );
            ensure!(
                before.size == Some(original.len() as u64)
                    && self.prefix(path, 0, EDIT_MAX + 1).await? == original,
                "文件内容已变化，请先重新预览"
            );
            if original == new_data {
                return Ok(());
            }
            let tmp = staging_name(path);
            let mut f = self.create_new(&tmp).await?;
            let result = timeout(Duration::from_secs(60), async {
                f.write_all(new_data).await?;
                f.flush().await?;
                let owner = f.metadata().await?;
                if before.uid != owner.uid || before.gid != owner.gid {
                    f.set_metadata(FileAttributes {
                        uid: before.uid,
                        gid: before.gid,
                        ..FileAttributes::empty()
                    })
                    .await?;
                }
                f.set_metadata(FileAttributes {
                    permissions: Some(mode & 0o777),
                    ..FileAttributes::empty()
                })
                .await?;
                f.sync_all().await?;
                f.close().await?;
                let ready = self.ordinary(&tmp).await?;
                ensure!(
                    ready.uid == before.uid
                        && ready.gid == before.gid
                        && ready.permissions == Some(mode)
                        && ready.size == Some(new_data.len() as u64),
                    "无法保留原始权限和属主"
                );
                ensure!(
                    same(&before, &self.ordinary(path).await?)
                        && self.prefix(path, 0, EDIT_MAX + 1).await? == original,
                    "保存前文件已变化"
                );
                if !self.0.posix_rename(&tmp, path).await? {
                    bail!("服务器不支持原子替换，原文件未改动")
                }
                Ok::<(), anyhow::Error>(())
            })
            .await
            .context("保存超时，请核对远程文件状态")
            .and_then(|r| r);
            if result.is_err() {
                let _ = self.0.remove_file(&tmp).await;
            }
            result
        })
    }
}
